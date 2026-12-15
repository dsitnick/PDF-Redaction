"""Writes redactions into PDFs and checks the result (FR-03, FR-05, FR-06).

- annotate(): a reviewable copy with standard /Redact annotations; content untouched.
- apply(): a final copy where approved content is removed, not just covered.
- verify(): re-opens the final copy and checks that nothing approved can still be read.

None of these log document text (NFR-04).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import pymupdf

Rect = tuple[float, float, float, float]


class RedactionLike(Protocol):
    page: int  # 1-based
    rects: list[Rect]
    text: str


Progress = Callable[[str, int, int], None]


def _no_progress(step: str, done: int, total: int) -> None:
    pass


def _by_page(redactions: Iterable[RedactionLike]) -> dict[int, list[RedactionLike]]:
    pages: dict[int, list[RedactionLike]] = {}
    for r in redactions:
        pages.setdefault(r.page, []).append(r)
    return pages


def annotate(original: Path, output: Path, redactions: Iterable[RedactionLike]) -> None:
    """Saves a copy of the original with one /Redact annotation per rect.
    Opening it in Acrobat or similar shows the proposed redactions; nothing is removed.

    The marks are red outlines with no fill colour: some viewers (macOS Preview) paint a
    fill straight away, which would make this copy look redacted when it is not."""
    with pymupdf.open(original) as doc:
        for page_number, items in _by_page(redactions).items():
            page = doc[page_number - 1]
            for r in items:
                for rect in r.rects:
                    annot = page.add_redact_annot(pymupdf.Rect(rect), fill=None)
                    annot.set_colors(stroke=(1, 0, 0))
                    annot.update()
        doc.save(output, garbage=1, deflate=True)


def apply(original: Path, output: Path, approved: Iterable[RedactionLike], progress: Progress = _no_progress) -> None:
    """Saves a copy of the original with the approved content permanently removed.

    Text under each box is deleted from the page content, image pixels under it are
    blanked and line art fully covered by it is removed. Form fields, links and other
    annotations touching a box are deleted too, since they can carry their own text.
    Document metadata, attachments, JavaScript and hidden text are stripped, and the file
    is rewritten without unused objects so no old copy of the content survives.
    """
    pages = _by_page(approved)
    with pymupdf.open(original) as doc:
        for done, (page_number, items) in enumerate(sorted(pages.items())):
            progress("Removing approved content", done, len(pages))
            page = doc[page_number - 1]
            boxes = [pymupdf.Rect(rect) for r in items for rect in r.rects]

            for widget in list(page.widgets()):
                if any(widget.rect.intersects(b) for b in boxes):
                    page.delete_widget(widget)
            for link in page.get_links():
                if any(pymupdf.Rect(link["from"]).intersects(b) for b in boxes):
                    page.delete_link(link)
            for annot in list(page.annots()):
                if annot.type[0] != pymupdf.PDF_ANNOT_REDACT and any(annot.rect.intersects(b) for b in boxes):
                    page.delete_annot(annot)

            for b in boxes:
                page.add_redact_annot(b, fill=(0, 0, 0))
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )

        progress("Cleaning the file", len(pages), len(pages))
        doc.scrub(
            attached_files=True,
            embedded_files=True,
            hidden_text=True,
            javascript=True,
            metadata=True,
            xml_metadata=True,
            thumbnails=True,
            redactions=False,  # already applied above, page by page
            remove_links=False,  # links touching a box were removed above; keep the rest
            reset_fields=False,
            reset_responses=False,
        )
        # garbage=4 drops unused objects (such as the old page content) and merges duplicates.
        doc.save(output, garbage=4, deflate=True, clean=True)


@dataclass
class Verification:
    passed: bool
    checked: int  # number of approved boxes checked
    failures: list[dict] = field(default_factory=list)  # {page, text, problem}, plus the redaction id when tied to a box
    warnings: list[dict] = field(default_factory=list)  # {page, text, problem}


def _compact(s: str) -> str:
    return "".join(s.split())


def _chars_inside(page: pymupdf.Page, boxes: list[pymupdf.Rect]) -> str:
    """Non-space characters whose centre lies inside any of the boxes. Neighbouring
    characters that only touch a box edge (a full stop after a phone number) don't count."""
    found = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for ch in span["chars"]:
                    x0, y0, x1, y1 = ch["bbox"]
                    centre = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
                    if not ch["c"].isspace() and any(centre in b for b in boxes):
                        found.append(ch["c"])
    return "".join(found)


def verify(final: Path, approved: list[RedactionLike], progress: Progress = _no_progress) -> Verification:
    """Re-opens the final PDF and checks every approved box.

    Fails when:
    - any text can still be extracted from inside an approved box,
    - an approved text still appears overlapping its box (checked with a separate search),
    - a /Redact annotation is left unapplied,
    - an approved text appears in the metadata or the bookmarks.

    Warns (without failing) when an approved text still appears elsewhere in the document,
    because the same words can be legitimately kept elsewhere (for example a staff member
    who is also a customer).
    """
    result = Verification(passed=True, checked=0)
    texts = {_compact(r.text) for r in approved if _compact(r.text)}

    with pymupdf.open(final) as doc:
        pages = _by_page(approved)
        for done, (page_number, items) in enumerate(sorted(pages.items())):
            progress("Verifying", done, len(pages))
            page = doc[page_number - 1]
            if any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for a in page.annots()):
                result.failures.append({"page": page_number, "text": "", "problem": "An unapplied redaction mark is left on the page."})
            page_text = _compact(page.get_text())
            for r in items:
                result.checked += 1
                boxes = [pymupdf.Rect(rect) for rect in r.rects]
                leftover = _chars_inside(page, boxes)
                if leftover:
                    result.failures.append({"id": getattr(r, "id", ""), "page": page_number, "text": r.text, "problem": "Text can still be extracted from inside the box."})
                    continue
                target = _compact(r.text)
                if target and target in page_text:
                    hits = page.search_for(r.text)
                    if any(h.intersects(b) for h in hits for b in boxes):
                        result.failures.append({"id": getattr(r, "id", ""), "page": page_number, "text": r.text, "problem": "The text is still readable where it was redacted."})

        # Text that is still present elsewhere, metadata and bookmarks.
        whole = _compact("".join(p.get_text() for p in doc))
        metadata = _compact(" ".join(str(v) for v in (doc.metadata or {}).values() if v))
        toc = _compact(" ".join(entry[1] for entry in doc.get_toc()))
        for t in sorted(texts):
            if t in metadata or t in toc:
                result.failures.append({"page": 0, "text": t, "problem": "Appears in the document metadata or bookmarks."})
            elif t in whole:
                result.warnings.append({"page": 0, "text": t, "problem": "Still appears elsewhere in the document, outside the approved boxes."})

    result.passed = not result.failures
    return result
