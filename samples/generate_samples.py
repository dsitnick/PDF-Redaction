#!/usr/bin/env python3
"""Generate synthetic test PDFs and their expected-redaction JSON files.

Every person, organisation, address and identifier in these documents is
fictional. Contact details and identifiers are deliberately unusable:

* SSNs use area 000 or 666, or group 00, none of which the SSA ever issues.
* Phone numbers use the 555-0100 to 555-0199 range reserved for fiction.
* Email addresses use example.com/.net/.org or the reserved .example,
  .test and .invalid top-level domains.
* ZIP codes start with 000, which is unassigned.

The script depends only on PyMuPDF and the Python standard library, and it
does not import anything from the application. Each PDF is written next to a
JSON file of the same name that holds the natural-language redaction policy
for that document and, for every sensitive or deliberately retained string,
its exact text, category, page and bounding rectangles.

Usage:
    python generate_samples.py                    # all documents, into this folder
    python generate_samples.py --pages 250        # large_document.pdf with 250 pages
    python generate_samples.py --only basic legal_context --out /tmp/samples
    python generate_samples.py --check            # re-open the PDFs and verify the JSON

Requires PyMuPDF (``pip install pymupdf``).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import pymupdf
except ImportError:  # pragma: no cover - depends on the environment
    sys.exit("PyMuPDF is required to run this script: pip install pymupdf")

PAGE_W, PAGE_H = 612, 792  # US Letter, in PDF points
MARGIN = 54
BLACK = (0, 0, 0)
GREY = (0.45, 0.45, 0.45)
LIGHT = (0.88, 0.88, 0.88)
NOTICE = "SYNTHETIC TEST DATA - all names, addresses and identifiers are fictional."

# --------------------------------------------------------------------------
# Marked text
# --------------------------------------------------------------------------


@dataclass(eq=False)
class Mark:
    """A span of text whose expected treatment is recorded in the JSON."""

    text: str
    action: str  # "redact" or "retain"
    category: str
    reason: str
    contrast: str | None = None
    font: str | None = None
    locations: list = field(default_factory=list)  # (page_index, Rect)


def R(text, category, reason, contrast=None, font=None) -> Mark:
    """Text that the policy says must be redacted."""
    return Mark(text, "redact", category, reason, contrast, font)


def K(text, category, reason, contrast=None, font=None) -> Mark:
    """Text that looks sensitive but that the policy says must be kept."""
    return Mark(text, "retain", category, reason, contrast, font)


# --------------------------------------------------------------------------
# Text layout
# --------------------------------------------------------------------------

_FONTS: dict[str, pymupdf.Font] = {}


def font(name: str) -> pymupdf.Font:
    if name not in _FONTS:
        _FONTS[name] = pymupdf.Font(name)
    return _FONTS[name]


def width(text: str, fontname: str, size: float) -> float:
    return font(fontname).text_length(text, fontsize=size)


def to_words(parts, base_font):
    """Split parts into words. A word is a list of (text, font, mark) segments.

    ``parts`` holds plain strings, ``(text, fontname)`` tuples and Marks.
    A newline in a plain string forces a line break (returned as None).
    """
    chars = []
    for part in parts:
        if isinstance(part, Mark):
            chars += [(c, part.font or base_font, part) for c in part.text]
        elif isinstance(part, tuple):
            chars += [(c, part[1], None) for c in part[0]]
        else:
            chars += [(c, base_font, None) for c in part]
    words, current = [], []

    def flush():
        if current:
            segs = []
            for c, f, m in current:
                if segs and segs[-1][1] == f and segs[-1][2] is m:
                    segs[-1][0] += c
                else:
                    segs.append([c, f, m])
            words.append([tuple(s) for s in segs])
            current.clear()

    prev = None
    for c, f, m in chars:
        if c == " " and prev == " ":
            current.append((c, f, m))  # keep runs of spaces: one separator plus the extras
        elif c == " ":
            flush()
        elif c == "\n":
            flush()
            words.append(None)
        else:
            current.append((c, f, m))
        prev = c
    flush()
    return words


def word_width(word, size):
    return sum(width(t, f, size) for t, f, _ in word)


def split_long_word(word, size, max_w):
    """Break a word that is wider than the line at character boundaries."""
    pieces, cur, cur_w = [], [], 0.0
    for text, f, m in word:
        for c in text:
            cw = width(c, f, size)
            if cur and cur_w + cw > max_w:
                pieces.append(cur)
                cur, cur_w = [], 0.0
            if cur and cur[-1][1] == f and cur[-1][2] is m:
                cur[-1] = (cur[-1][0] + c, f, m)
            else:
                cur.append((c, f, m))
            cur_w += cw
    if cur:
        pieces.append(cur)
    return pieces


def layout(parts, max_w, base_font, size):
    """Greedy word wrap. Returns lines; each line is a list of words."""
    lines, line, line_w = [], [], 0.0
    for word in to_words(parts, base_font):
        if word is None:
            lines.append(line)
            line, line_w = [], 0.0
            continue
        ww = word_width(word, size)
        pieces = split_long_word(word, size, max_w) if ww > max_w else [word]
        for i, piece in enumerate(pieces):
            pw = word_width(piece, size)
            gap = width(" ", line[-1][-1][1], size) if line and i == 0 else 0.0
            if line and line_w + gap + pw > max_w:
                lines.append(line)
                line, line_w, gap = [], 0.0, 0.0
            if i > 0 and line:  # continuation of a broken word: new line
                lines.append(line)
                line, line_w, gap = [], 0.0, 0.0
            line.append(piece)
            line_w += gap + pw
    if line or not lines:
        lines.append(line)
    return lines


def line_width(line, size):
    total = 0.0
    for i, word in enumerate(line):
        if i:
            total += width(" ", line[i - 1][-1][1], size)
        total += word_width(word, size)
    return total


def draw_line(page, line, x, baseline, size, color=BLACK):
    """Draw one laid-out line and record the rectangles of marked text."""
    runs = []  # [font, text, start_x]
    cx = x
    for i, word in enumerate(line):
        if i:
            prev_font = line[i - 1][-1][1]
            if runs and runs[-1][0] == prev_font and word[0][1] == prev_font:
                runs[-1][1] += " "
            cx += width(" ", prev_font, size)
        for j, (text, f, mark) in enumerate(word):
            w = width(text, f, size)
            joinable = runs and runs[-1][0] == f and (j > 0 or (i > 0 and runs[-1][1].endswith(" ")))
            if joinable:
                runs[-1][1] += text
            else:
                runs.append([f, text, cx])
            if mark is not None:
                fo = font(f)
                rect = pymupdf.Rect(cx, baseline - fo.ascender * size, cx + w, baseline - fo.descender * size)
                mark.locations.append((page.number, rect))
            cx += w
    for f, text, sx in runs:
        page.insert_text((sx, baseline), text, fontname=f, fontsize=size, color=color)


def draw_rotated(page, point, parts, fontname, size, rotate, color=BLACK):
    """Draw a single line rotated by 90 or 270 degrees around ``point``."""
    words = to_words(parts, fontname)
    line = [w for w in words if w is not None]
    text_parts, offsets, dx = [], [], 0.0
    for i, word in enumerate(line):
        if i:
            text_parts.append(" ")
            dx += width(" ", fontname, size)
        for text, f, mark in word:
            w = width(text, fontname, size)
            if mark is not None:
                offsets.append((mark, dx, w))
            text_parts.append(text)
            dx += w
    page.insert_text(point, "".join(text_parts), fontname=fontname, fontsize=size, rotate=rotate, color=color)
    fo = font(fontname)
    asc, desc = fo.ascender * size, fo.descender * size
    px, py = point
    for mark, off, w in offsets:
        if rotate == 90:  # text runs up the page, glyph tops face left
            rect = pymupdf.Rect(px - asc, py - off - w, px - desc, py - off)
        elif rotate == 270:  # text runs down the page, glyph tops face right
            rect = pymupdf.Rect(px + desc, py + off, px + asc, py + off + w)
        else:
            raise ValueError("rotate must be 90 or 270")
        mark.locations.append((page.number, rect))


# --------------------------------------------------------------------------
# Document builder
# --------------------------------------------------------------------------


class Builder:
    """Wraps a PyMuPDF document plus the marks placed in it."""

    def __init__(self, name: str, title: str, policy: str, description: str):
        self.name = name
        self.title = title
        self.policy = policy
        self.description = description
        self.doc = pymupdf.open()
        self.marks: list[Mark] = []
        self.contrasts: dict[str, dict] = {}
        self.footer_text = title

    def contrast(self, key, identical_text, note):
        self.contrasts[key] = {"text": identical_text, "note": note}

    def new_page(self):
        page = self.doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((MARGIN, 30), NOTICE, fontname="heit", fontsize=7, color=GREY)
        return page

    def track(self, parts):
        for p in parts:
            if isinstance(p, Mark) and p not in self.marks:
                self.marks.append(p)

    def text(self, page, x, y_top, parts, fontname="helv", size=10, color=BLACK, max_w=None, leading=1.3):
        """Place a paragraph at a fixed position; returns the y below it."""
        self.track(parts)
        lines = layout(parts, max_w or (PAGE_W - MARGIN - x), fontname, size)
        asc = font(fontname).ascender * size
        y = y_top
        for line in lines:
            draw_line(page, line, x, y + asc, size, color)
            y += size * leading
        return y

    def centered(self, page, y_top, parts, fontname, size, color=BLACK):
        self.track(parts)
        line = layout(parts, PAGE_W, fontname, size)[0]
        x = (PAGE_W - line_width(line, size)) / 2
        draw_line(page, line, x, y_top + font(fontname).ascender * size, size, color)
        return y_top + size * 1.35

    def rotated(self, page, point, parts, fontname="helv", size=8, rotate=90, color=BLACK):
        self.track(parts)
        draw_rotated(page, point, parts, fontname, size, rotate, color)

    def footers(self):
        n = len(self.doc)
        for page in self.doc:
            label = f"{self.footer_text}  |  Page {page.number + 1} of {n}"
            page.insert_text((MARGIN, PAGE_H - 28), label, fontname="helv", fontsize=7.5, color=GREY)

    # -- output ------------------------------------------------------------

    def save(self, out_dir: Path):
        self.footers()
        self.doc.set_metadata({
            "title": self.title,
            "author": "Synthetic sample generator",
            "subject": "Synthetic redaction test document (fictional data)",
            "creator": "generate_samples.py",
            "producer": "PyMuPDF",
            "creationDate": "D:20260101000000Z",
            "modDate": "D:20260101000000Z",
        })
        pdf_path = out_dir / f"{self.name}.pdf"
        self.doc.save(pdf_path, garbage=4, deflate=True, clean=True)
        page_count = len(self.doc)
        self.doc.close()
        data = self.expectations(page_count)
        (out_dir / f"{self.name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return pdf_path, data

    def expectations(self, page_count):
        def first_loc(m):
            p, r = m.locations[0]
            return (p, round(r.y0, 1), r.x0)

        placed = [m for m in self.marks if m.locations]
        missing = [m.text for m in self.marks if not m.locations]
        if missing:
            raise RuntimeError(f"{self.name}: marks never drawn: {missing}")
        placed.sort(key=first_loc)
        redactions, retained, ids = [], [], {}
        for m in placed:
            bucket = redactions if m.action == "redact" else retained
            mid = f"{'R' if m.action == 'redact' else 'K'}{len(bucket) + 1:03d}"
            ids[m] = mid
            entry = {
                "id": mid,
                "text": m.text,
                "category": m.category,
                "pages": sorted({p + 1 for p, _ in m.locations}),
                "locations": [
                    {"page": p + 1, "rect": [round(v, 2) for v in r]} for p, r in merge_rects(m.locations)
                ],
                "reason": m.reason,
            }
            if m.contrast:
                entry["contrast_group"] = m.contrast
            bucket.append(entry)

        contrast_cases = []
        for key, info in self.contrasts.items():
            members = [m for m in placed if m.contrast == key]
            contrast_cases.append({
                "group": key,
                "identical_text": info["text"],
                "redact_ids": [ids[m] for m in members if m.action == "redact"],
                "retain_ids": [ids[m] for m in members if m.action == "retain"],
                "note": info["note"],
            })
            for m in members:
                if m.text != info["text"]:
                    raise RuntimeError(f"{self.name}: contrast '{key}' text mismatch: {m.text!r}")

        return {
            "document": f"{self.name}.pdf",
            "title": self.title,
            "description": self.description,
            "page_count": page_count,
            "coordinates": "PDF points, PyMuPDF page space: origin at the top-left, y grows downward. "
                           "Page size 612 x 792 (US Letter). Pages are numbered from 1.",
            "matching_notes": "Each location is the bounding box of the expected text on one line, computed "
                              "from font metrics (ascender to descender). Text that wraps or crosses a page "
                              "has several locations. Compare with an overlap or tolerance, not exact equality.",
            "policy": self.policy,
            "summary": {
                "redactions": len(redactions),
                "retained": len(retained),
                "contrast_cases": len(contrast_cases),
            },
            "redactions": redactions,
            "retained": retained,
            "contrast_cases": contrast_cases,
        }


def merge_rects(locations):
    """Merge per-segment rectangles that sit side by side on the same line."""
    merged = []
    for page, rect in locations:
        if merged:
            p, last = merged[-1]
            same_line = p == page and abs(last.y0 - rect.y0) < 0.5 and abs(last.y1 - rect.y1) < 0.5
            if same_line and -0.5 <= rect.x0 - last.x1 < 6:
                merged[-1] = (p, last | rect)
                continue
            same_col = p == page and abs(last.x0 - rect.x0) < 0.5 and abs(last.x1 - rect.x1) < 0.5
            if same_col and -0.5 <= rect.y0 - last.y1 < 6:  # rotated text
                merged[-1] = (p, last | rect)
                continue
        merged.append((page, pymupdf.Rect(rect)))
    return merged


class Flow:
    """Flows paragraphs down one or more columns, adding pages as needed."""

    def __init__(self, b: Builder, columns=None, top=MARGIN, bottom=PAGE_H - MARGIN,
                 fontname="tiro", size=10.5, leading=1.4, page=None):
        self.b = b
        self.columns = columns or [(MARGIN, PAGE_W - MARGIN)]
        self.col = 0
        self.top, self.bottom = top, bottom
        self.fontname, self.size, self.leading = fontname, size, leading
        self.page = page or b.new_page()
        self.y = top

    @property
    def x0(self):
        return self.columns[self.col][0]

    @property
    def col_w(self):
        x0, x1 = self.columns[self.col]
        return x1 - x0

    def advance(self):
        if self.col + 1 < len(self.columns):
            self.col += 1
        else:
            self.page_break()
            return
        self.y = self.top

    def page_break(self):
        self.page = self.b.new_page()
        self.col = 0
        self.top = MARGIN
        self.y = self.top

    def ensure(self, h):
        if self.y + h > self.bottom:
            self.advance()

    def para(self, parts, fontname=None, size=None, leading=None, after=6, indent=0, color=BLACK, keep=0):
        fontname = fontname or self.fontname
        size = size or self.size
        leading = leading or self.leading
        self.b.track(parts)
        lines = layout(parts, self.col_w - indent, fontname, size)
        lh = size * leading
        if keep:
            self.ensure(lh * min(keep, len(lines)))
        asc = font(fontname).ascender * size
        for line in lines:
            self.ensure(lh)
            draw_line(self.page, line, self.x0 + indent, self.y + asc, size, color)
            self.y += lh
        self.y += after

    def heading(self, text, size=12, fontname="hebo", after=4):
        self.para([text], fontname=fontname, size=size, leading=1.3, after=after, keep=3)

    def rule(self, after=8):
        self.ensure(4)
        x0, x1 = self.columns[self.col]
        self.page.draw_line((x0, self.y), (x1, self.y), color=GREY, width=0.5)
        self.y += after

    def space(self, h):
        self.y += h

    def table(self, widths, rows, fontname="helv", size=8, header_font="hebo", pad=3, leading=1.25,
              header_fill=LIGHT, after=10):
        """Draw a bordered table. ``rows[0]`` is the header, repeated after page breaks."""
        def measure(row, fn):
            cells = []
            for w, parts in zip(widths, row):
                parts = parts if isinstance(parts, list) else [parts]
                self.b.track(parts)
                cells.append(layout(parts, w - 2 * pad, fn, size))
            h = max(len(c) for c in cells) * size * leading + 2 * pad
            return cells, h

        def draw(cells, h, fn, fill=None):
            x = self.x0
            asc = font(fn).ascender * size
            for w, lines in zip(widths, cells):
                rect = pymupdf.Rect(x, self.y, x + w, self.y + h)
                self.page.draw_rect(rect, color=GREY, fill=fill, width=0.5)
                y = self.y + pad
                for line in lines:
                    draw_line(self.page, line, x + pad, y + asc, size)
                    y += size * leading
                x += w
            self.y += h

        header = measure(rows[0], header_font)
        self.ensure(header[1] + 20)
        draw(*header, header_font, header_fill)
        for row in rows[1:]:
            cells, h = measure(row, fontname)
            if self.y + h > self.bottom:
                self.advance()
                draw(*header, header_font, header_fill)
            draw(cells, h, fontname)
        self.y += after


# --------------------------------------------------------------------------
# Documents
# --------------------------------------------------------------------------


def build_basic() -> Builder:
    policy = (
        "Redact personal information about policyholders and their dependents: full names, home and "
        "mailing addresses, Social Security numbers, personal email addresses and personal phone numbers. "
        "Do not redact Larkspur Mutual's own business details (its office address, customer-service phone "
        "number and support email) or the names of Larkspur staff when they appear in their official "
        "capacity, for example as the intake agent. If a staff member is also a policyholder, redact their "
        "name where it identifies them as a policyholder and keep it where it identifies them as staff. "
        "Do not redact the blank format examples on the form."
    )
    b = Builder("basic", "Larkspur Mutual - New Policyholder Intake Summary", policy,
                "One-page intake summary with the five core categories: names, addresses, SSNs, emails and "
                "phone numbers, plus business contact details that must be kept.")
    b.contrast("morgan-hale", "Morgan Hale",
               "Morgan Hale is a Larkspur employee who is also a policyholder. The name is redacted in the "
               "policyholder record and kept where it names the intake agent.")
    co = "Larkspur Mutual business contact details are kept."
    staff = "Larkspur staff acting in an official capacity are kept."

    f = Flow(b, fontname="helv", size=10, leading=1.45)
    f.para(["Larkspur Mutual Insurance Company"], fontname="tibo", size=18, after=2)
    f.para(["New Policyholder Intake Summary"], fontname="helv", size=12, color=GREY, after=4)
    f.para([K("1200 Example Plaza, Suite 400, Brightwater, CA 00090", "address", co), "  |  Customer service ",
            K("(800) 555-0100", "phone", co), "  |  ", K("support@larkspur.example", "email", co)],
           size=8.5, color=GREY, after=10)
    f.rule()

    f.heading("Policyholder 1")
    for label, value in [
        ("Full name: ", R("Quentin R. Abernathy-Vale", "name", "Policyholder name.")),
        ("Social Security number: ", R("000-14-2287", "ssn", "Policyholder SSN.")),
        ("Home address: ", R("4417 Quillfeather Lane, Apt 3B, Marrowfield, OR 00041", "address",
                             "Policyholder home address.")),
        ("Mailing address: ", R("P.O. Box 0921, Marrowfield, OR 00041", "address",
                                "Policyholder mailing address.")),
        ("Email: ", R("q.abernathyvale@example.com", "email", "Policyholder personal email.")),
        ("Home phone: ", R("(503) 555-0142", "phone", "Policyholder personal phone.")),
        ("Mobile: ", R("503-555-0187", "phone", "Policyholder personal phone, different format.")),
    ]:
        f.para([(label, "hebo"), value], after=1)
    f.space(8)

    f.heading("Dependent")
    f.para([("Name: ", "hebo"), R("Ines Abernathy-Vale", "name", "Dependent name."),
            "    ", ("Relationship: ", "hebo"), "Daughter    ", ("SSN: ", "hebo"),
            R("666-71-4409", "ssn", "Dependent SSN.")], after=12)

    f.heading("Policyholder 2")
    for label, value in [
        ("Full name: ", R("Morgan Hale", "name", "Policyholder name (also a Larkspur employee).",
                          contrast="morgan-hale")),
        ("Social Security number: ", R("123-00-4567", "ssn", "Policyholder SSN (group 00, never issued).")),
        ("Home address: ", R("88 Tinderbox Road, Hollowmere, VT 00052", "address",
                             "Policyholder home address.")),
        ("Email: ", R("morgan.hale.home@example.net", "email", "Policyholder personal email.")),
        ("Phone: ", R("802.555.0119", "phone", "Policyholder personal phone, dotted format.")),
    ]:
        f.para([(label, "hebo"), value], after=1)
    f.space(8)

    f.heading("Call notes")
    f.para([
        "During the enrollment call, Mr. ", R("Abernathy-Vale", "name", "Policyholder surname in narrative."),
        " asked that renewal notices be emailed to his daughter at ",
        R("ines.av@example.org", "email", "Dependent personal email."),
        " instead of his own address. He can also be reached at work on ",
        R("+1 503 555 0163", "phone", "Policyholder personal work line, international format."),
        ". For questions about this record, contact Larkspur customer service at ",
        K("(800) 555-0100", "phone", co), " or ", K("support@larkspur.example", "email", co), ".",
    ], after=10)

    f.heading("Blank form fields (format examples)")
    f.para(["SSN format: ", K("XXX-XX-XXXX", "placeholder", "Format example, not an identifier."),
            "    Phone format: ", K("(XXX) XXX-XXXX", "placeholder", "Format example, not an identifier.")],
           fontname="cour", size=9, after=14)

    f.rule()
    f.para([("Intake agent: ", "hebo"), K("Morgan Hale", "name", staff, contrast="morgan-hale"),
            ", Policy Services, Larkspur Mutual. Agent direct line ",
            K("(800) 555-0100", "phone", co), " ext. 214."], size=9, after=2)
    return b


def build_legal() -> Builder:
    policy = (
        "This pretrial statement is being prepared for public filing. Redact the names of all third-party "
        "(non-party) witnesses, including expert witnesses, wherever they appear, whether as a full name, a "
        "surname with an honorific, or a first name alone. Redact every witness's address, phone number and "
        "email address. Keep the names of the plaintiffs, the defendants and the attorneys of record, and "
        "keep the attorneys' business contact details (firm address, office phone and firm email). Redact "
        "the home addresses, personal phone numbers, personal email addresses and Social Security numbers of "
        "every natural person, including the parties. Keep the names of the court, the judge and companies. "
        "Note that one witness shares a surname with a plaintiff: redact the surname only where it refers "
        "to the witness."
    )
    b = Builder("legal_context", "Whitcombe v. Harrowgate Logistics - Joint Pretrial Statement", policy,
                "Court filing with plaintiffs, defendants, attorneys and third-party witnesses. Roles must be "
                "inferred from context; a witness shares the plaintiff's surname.")
    b.contrast("whitcombe", "Whitcombe",
               "Plaintiff Rosalind Whitcombe and non-party witness Elliot Whitcombe (her brother) share a "
               "surname. 'Whitcombe' is kept where it refers to the plaintiff and redacted where it refers to "
               "the witness.")
    party = "Party name: kept under the policy."
    atty = "Attorney of record: kept under the policy."
    firm = "Attorney business contact details are kept."
    wit = "Third-party witness identifier."
    pii = "Personal identifier of a natural person."

    f = Flow(b, fontname="tiro", size=10.5, leading=1.5)
    # Caption block: counsel
    for parts in [
        [K("Beatrix L. Fairweather", "name", atty), " (Bar No. 000000)"],
        [K("Fairweather & Quan LLP", "organization", "Law firm name is kept.")],
        [K("500 Elliot Avenue, Suite 1200, Westmarch, CO 00080", "address", firm)],
        ["Telephone: ", K("(555) 555-0163", "phone", firm)],
        ["Email: ", K("bfairweather@fqlaw.example", "email", firm)],
        ["Attorneys for Plaintiffs ", K("Rosalind Whitcombe", "name", party), " and ",
         K("Desmond Okafor-Lindqvist", "name", party)],
    ]:
        f.para(parts, fontname="tiro", size=9.5, leading=1.3, after=0)
    f.space(14)
    f.para(["SUPERIOR COURT OF THE STATE OF COLUMBIA"], fontname="tibo", size=12, after=0)
    f.para(["FOR THE COUNTY OF WESTMARCH"], fontname="tibo", size=12, after=12)

    # Caption table
    f.table([300, 204], [
        [["Parties"], ["Case information"]],
        [["ROSALIND WHITCOMBE and DESMOND OKAFOR-LINDQVIST, Plaintiffs,\nv.\nHARROWGATE LOGISTICS, INC., "
          "and CALVIN MEREWEATHER, Defendants."],
         ["Case No. 00-CV-0000-TEST\n\nJOINT PRETRIAL STATEMENT\n\nJudge: Hon. ",
          K("Marguerite Tallis-Oyelaran", "name", "Judge's name is kept."),
          "\nTrial date: March 2, 2027"]],
    ], fontname="tiro", size=9.5, header_font="tibo", after=14)

    f.heading("I. PARTIES", fontname="tibo", size=11)
    f.para([
        "1. Plaintiff ", K("Rosalind Whitcombe", "name", party, contrast=None),
        " (\"Ms. ", K("Whitcombe", "name", "Refers to the plaintiff.", contrast="whitcombe"),
        "\") is an individual residing at ",
        R("2216 Marigold Terrace, Westmarch, CO 00081", "address", "Plaintiff home address. " + pii),
        ". At all relevant times Ms. ", K("Whitcombe", "name", "Refers to the plaintiff.", contrast="whitcombe"),
        " was employed by Defendant ", K("Harrowgate Logistics, Inc.", "organization", "Company name is kept."),
        " as a shift supervisor.",
    ])
    f.para([
        "2. Plaintiff ", K("Desmond Okafor-Lindqvist", "name", party),
        " is an individual residing at ",
        R("48 Cobble Mill Road, Apt 2, Fenwick Hollow, CO 00083", "address", "Plaintiff home address. " + pii),
        ". He may be contacted only through counsel; his personal number, ",
        R("(555) 555-0128", "phone", "Plaintiff personal phone. " + pii),
        ", appears in the employment records at issue.",
    ])
    f.para([
        "3. Defendant ", K("Harrowgate Logistics, Inc.", "organization", "Company name is kept."),
        " is a Columbia corporation with its principal place of business at ",
        K("9000 Freight Example Way, Westmarch, CO 00080", "address", "Corporate business address is kept."),
        ". Defendant ", K("Calvin Mereweather", "name", party),
        " is a forklift operator employed by Harrowgate and resides at ",
        R("715 Ashgrove Lane, Westmarch, CO 00082", "address", "Defendant home address. " + pii), ".",
    ])

    f.heading("II. COUNSEL OF RECORD", fontname="tibo", size=11)
    f.para([
        "Plaintiffs are represented by ", K("Beatrix L. Fairweather", "name", atty), " of Fairweather & Quan "
        "LLP. Defendants are represented by ", K("Tobias Renwick", "name", atty), " of ",
        K("Renwick Strand LLP", "organization", "Law firm name is kept."), ", ",
        K("77 Placeholder Street, 9th Floor, Westmarch, CO 00080", "address", firm), "; telephone ",
        K("(555) 555-0178", "phone", firm), "; email ", K("trenwick@renwickstrand.example", "email", firm), ".",
    ])

    f.heading("III. STATEMENT OF FACTS", fontname="tibo", size=11)
    f.para([
        "4. On June 9, 2026, a pallet stack collapsed in Bay 14 of the Harrowgate warehouse while Defendant ",
        K("Mereweather", "name", party), " was operating a forklift nearby. Ms. ",
        K("Whitcombe", "name", "Refers to the plaintiff.", contrast="whitcombe"), " and Mr. ",
        K("Okafor-Lindqvist", "name", party), " were injured.",
    ])
    f.para([
        "5. The incident was observed by ", R("Elliot Whitcombe", "name", wit + " Full name of the witness."),
        ", Plaintiff ", K("Whitcombe", "name", "'Plaintiff Whitcombe' refers to the plaintiff.",
                         contrast="whitcombe"),
        "'s brother, who was delivering lunch to her at the loading dock. Mr. ",
        R("Whitcombe", "name", wit + " 'Mr. Whitcombe' refers to the witness.", contrast="whitcombe"),
        " is not a party to this action and is not employed by any party.",
    ])
    f.para([
        "6. Warehouse associate ", R("Priyanka Dellacourt-Nwosu", "name", wit),
        ", a non-party, told the Harrowgate safety manager that the pallets had been stacked above the "
        "posted height limit for several days. Defendants dispute that Ms. ",
        R("Dellacourt-Nwosu", "name", wit + " Surname with honorific."),
        " had a clear view of Bay 14.",
    ])
    f.para([
        "7. Plaintiffs' lost wages are documented in Social Security earnings statements for Ms. ",
        K("Whitcombe", "name", "Refers to the plaintiff.", contrast="whitcombe"), " (SSN ",
        R("666-48-0193", "ssn", "Plaintiff SSN. " + pii), ") and Mr. ", K("Okafor-Lindqvist", "name", party),
        " (SSN ", R("000-52-7730", "ssn", "Plaintiff SSN. " + pii), ").",
    ])

    f.heading("IV. WITNESS LIST", fontname="tibo", size=11)
    f.para(["The parties expect to call the following non-party witnesses:"])
    f.table([150, 214, 140], [
        [["Witness"], ["Address"], ["Contact"]],
        [[R("Elliot Whitcombe", "name", wit)],
         [R("31 Nettlebed Court, Westmarch, CO 00081", "address", wit)],
         [R("(555) 555-0131", "phone", wit), "\n", R("elliot.w@example.org", "email", wit)]],
        [[R("Priyanka Dellacourt-Nwosu", "name", wit)],
         [R("2209 Gristmill Road, Apt 7, Fenwick Hollow, CO 00083", "address", wit)],
         [R("(555) 555-0152", "phone", wit), "\n", R("pdnwosu@mail.test", "email", wit)]],
        [[R("Dr. Harriet Osterhaus", "name", wit + " Expert witnesses are non-parties."), "\n(expert, biomechanics)"],
         [R("16 Larkhill Close, Ostervale, CO 00084", "address", wit)],
         [R("(555) 555-0175", "phone", wit), "\n", R("h.osterhaus@consult.invalid", "email", wit)]],
    ], fontname="tiro", size=9, header_font="tibo")
    f.para([
        "8. Dr. ", R("Osterhaus", "name", wit + " Expert surname with title."),
        " will testify regarding the forces involved in the collapse. ", R("Elliot", "name",
        wit + " First name alone, referring to the witness."),
        " will testify that he saw Defendant ", K("Mereweather", "name", party),
        " reverse into the stack. Plaintiffs' counsel's office on ",
        K("Elliot Avenue", "address", "Street of the attorneys' business address, not the witness "
          "named Elliot: kept."),
        " will make all witnesses available for deposition.",
    ])

    f.heading("V. ATTESTATION", fontname="tibo", size=11)
    f.para(["Dated: December 1, 2026"], after=16)
    f.table([252, 252], [
        [["For Plaintiffs"], ["For Defendants"]],
        [["/s/ ", K("Beatrix L. Fairweather", "name", atty), "\nFairweather & Quan LLP\n",
          K("(555) 555-0163", "phone", firm)],
         ["/s/ ", K("Tobias Renwick", "name", atty), "\nRenwick Strand LLP\n",
          K("(555) 555-0178", "phone", firm)]],
    ], fontname="tiro", size=9.5, header_font="tibo")
    return b


def build_multipage() -> Builder:
    policy = (
        "This investigation report will be shared with the respondent and the respondent's union "
        "representative. Redact the names of the complainant and of every witness wherever they appear, "
        "including surnames with honorifics and first names used alone, together with their employee IDs, "
        "phone numbers, email addresses and home addresses. Keep the name of the respondent and the name "
        "and business contact details of the investigator. Redact every Social Security number and every "
        "home address, whoever they belong to. Keep the company's name, its headquarters address, and its HR hotline and intake "
        "email. Role labels such as 'the Complainant' and pronouns are not identifiers and are kept. The "
        "complainant and the investigator share the first name Taylor: redact it only where it refers to "
        "the complainant."
    )
    b = Builder("multipage", "Quillon Ridge Manufacturing - Workplace Investigation Report", policy,
                "Five-page HR investigation report. Entities recur across pages under full names, surnames, "
                "first names and role labels, and one SSN and one phone number repeat on different pages.")
    b.contrast("taylor", "Taylor",
               "The complainant (Taylor Brennagh) and the investigator (Taylor Osei) share a first name. "
               "'Taylor' alone is redacted when it refers to the complainant and kept when it refers to the "
               "investigator.")

    comp = "Complainant identifier."
    wit = "Witness identifier."
    resp = "Respondent: kept under the policy."
    inv = "Investigator: kept under the policy."
    co = "Company details are kept."

    f = Flow(b, fontname="tiro", size=10.5, leading=1.5)
    f.para(["Quillon Ridge Manufacturing, Inc."], fontname="tibo", size=16, after=0)
    f.para(["Human Resources - Confidential Workplace Investigation Report"], fontname="helv", size=11,
           color=GREY, after=2)
    f.para([K("4100 Placeholder Parkway, Quillon Ridge, ME 00030", "address", co), "  |  HR hotline ",
            K("(555) 555-0100", "phone", co), "  |  ", K("hr-intake@quillonridge.example", "email", co)],
           fontname="helv", size=8.5, color=GREY, after=10)
    f.rule()

    f.heading("1. Summary of parties")
    f.table([120, 190, 194], [
        [["Role"], ["Name / ID"], ["Contact"]],
        [["Complainant"], [R("Taylor Brennagh", "name", comp), ", ID ", R("QR-40417", "employee_id", comp)],
         [R("(555) 555-0124", "phone", comp), "\n", R("taylor.brennagh@example.com", "email", comp)]],
        [["Respondent"], [K("Gideon Farraday-Pike", "name", resp), ", ID QR-30022"],
         ["Via union representative"]],
        [["Witness A"], [R("Lucinda Marchetti-Ross", "name", wit), ", ID ", R("QR-41189", "employee_id", wit)],
         [R("lmross@example.net", "email", wit)]],
        [["Witness B"], [R("Ambrose Kettleby", "name", wit), ", ID ", R("QR-38851", "employee_id", wit)],
         [R("(555) 555-0166", "phone", wit)]],
        [["Investigator"], [K("Taylor Osei", "name", inv), ", Senior HR Investigator"],
         [K("(555) 555-0190", "phone", inv), "\n", K("t.osei@quillonridge.example", "email", inv)]],
    ], fontname="helv", size=9)

    f.heading("2. Background")
    f.para([
        "On September 22, 2026, ", R("Taylor Brennagh", "name", comp), " (\"the Complainant\"), a quality "
        "inspector on the second shift, filed a complaint alleging that her line lead, ",
        K("Gideon Farraday-Pike", "name", resp), " (\"the Respondent\"), repeatedly made demeaning comments "
        "about her work in front of other employees and reassigned her to undesirable stations after she "
        "raised a safety concern. The complaint was received through the HR intake mailbox, ",
        K("hr-intake@quillonridge.example", "email", co), ", and assigned to investigator ",
        K("Taylor Osei", "name", inv), ".",
    ])
    f.para([
        "To avoid confusion, this report refers to the investigator as \"the Investigator\" and to the "
        "Complainant by surname. The Investigator is also called ",
        K("Taylor", "name", "Refers to the investigator.", contrast="taylor"),
        " in quoted emails, because staff address her by first name.",
    ])
    f.para([
        "Ms. ", R("Brennagh", "name", comp + " Surname with honorific."),
        " has worked at the plant since 2019 and lives at ",
        R("19 Saltmarsh Row, Eddington Vale, ME 00031", "address", comp + " Home address."),
        ". She asked to be contacted on her personal number, ",
        R("(555) 555-0124", "phone", comp + " Repeats the number from section 1."),
        ", rather than at work.",
    ])
    f.para([
        "The Respondent has supervised the Line 3 inspection team since 2021. Payroll records list his SSN "
        "as ", R("666-29-8841", "ssn", "Respondent SSN: all SSNs are redacted, whoever they belong to."),
        "; it is reproduced here only because the original personnel file was attached in error and is "
        "repeated in Appendix A.",
    ])

    f.page_break()
    f.heading("3. Investigation steps")
    for text in [
        "The Investigator reviewed the Complainant's written statement, the Line 3 shift schedules for July "
        "through September 2026, station assignment logs, and two emails the Complainant forwarded. The "
        "Investigator interviewed the Complainant, the Respondent and two witnesses who work on Line 3.",
        "All interviews took place in the second-floor conference room at the headquarters address listed "
        "above. Each interviewee was told that retaliation is prohibited and that the report would be shared "
        "with the Respondent's union representative with identifying details removed.",
    ]:
        f.para([text])
    f.heading("4. Interview with the Complainant")
    f.para([
        "Ms. ", R("Brennagh", "name", comp), " stated that on at least four occasions between July 14 and "
        "September 18, 2026, the Respondent called her work \"sloppy\" in the shift huddle. She stated that "
        "after she reported a guard missing from the Line 3 press on August 2, she was moved to the cold "
        "storage inspection station for eleven of the following fifteen shifts.",
    ])
    f.para([
        "She provided an email from ", R("Ambrose Kettleby", "name", wit),
        " dated August 5 that reads, in part: \"", R("Taylor", "name",
        comp + " First name alone; the email is addressed to the complainant.", contrast="taylor"),
        ", I'm sorry about the huddle today. You didn't deserve that.\" She also named ",
        R("Lucinda Marchetti-Ross", "name", wit), " as someone who saw the reassignments.",
    ])
    f.heading("5. Interview with the Respondent")
    f.para([
        K("Gideon Farraday-Pike", "name", resp), " denied calling the Complainant's work sloppy and said he "
        "gave the same feedback to all inspectors. He stated that station assignments rotate according to a "
        "posted schedule and that cold storage was short-staffed in August. He acknowledged receiving the "
        "Complainant's safety report and said he forwarded it to maintenance the same day.",
    ])
    f.para([
        "Mr. ", K("Farraday-Pike", "name", resp), " provided a copy of the posted rotation schedule. The "
        "Investigator compared it with the assignment log and found that the posted rotation would have "
        "placed the Complainant in cold storage on four of those fifteen shifts, not eleven.",
    ])

    f.page_break()
    f.heading("6. Witness interviews")
    f.para([
        "Witness A, ", R("Lucinda Marchetti-Ross", "name", wit), " (", R("QR-41189", "employee_id", wit),
        "), has worked beside the Complainant for three years. Ms. ",
        R("Marchetti-Ross", "name", wit + " Surname with honorific."),
        " stated: \"I saw ", R("Taylor", "name", comp + " First name alone, referring to the complainant.",
                                contrast="taylor"),
        " leave the August 2 huddle in tears. After that she was always in cold storage.\" She said she "
        "could be reached at ", R("lmross@example.net", "email", wit + " Repeats from section 1."),
        " if needed.",
    ])
    f.para([
        "Witness B, ", R("Ambrose Kettleby", "name", wit), ", confirmed that he wrote the August 5 email. Mr. ",
        R("Kettleby", "name", wit + " Surname with honorific."), " said the Respondent's comments were "
        "\"harsher with her than with anyone else\" but that he did not hear the word \"sloppy\" himself.",
    ])
    f.para([
        "On October 3, Mr. ", R("Kettleby", "name", wit), " phoned the Investigator to amend his statement. "
        "The Investigator's notes of that call read: \"Ambrose called ",
        K("Taylor", "name", "Refers to the investigator: the notes are written by and to the investigator.",
          contrast="taylor"),
        " at 2:40 pm from ", R("(555) 555-0166", "phone", wit + " Repeats from section 1."),
        " to add that he did hear the word sloppy once, in late August.\"",
    ])
    f.para([
        "Note: the first name \"", R("Ambrose", "name", wit + " First name alone, in quoted notes."),
        "\" above refers to Witness B.",
    ])
    f.heading("7. Findings")
    f.para([
        "Based on the assignment logs, the two witness accounts and the Respondent's own statement, the "
        "Investigator finds it more likely than not that the Complainant was assigned to cold storage more "
        "often than the posted rotation required after she raised a safety concern. The allegation of "
        "demeaning comments is substantiated in part.",
    ])

    f.page_break()
    f.heading("8. Recommendations")
    for text in [
        "a) The Respondent should complete supervisor training on feedback and non-retaliation within 30 days.",
        "b) Line 3 station assignments should be generated from the posted rotation and audited monthly by HR.",
        "c) The Complainant should be offered a meeting with HR to discuss any adjustment to her schedule.",
    ]:
        f.para([text], indent=12)
    f.para([
        "Questions about this report may be directed to the Investigator, ", K("Taylor Osei", "name", inv),
        ", at ", K("(555) 555-0190", "phone", inv), " or ", K("t.osei@quillonridge.example", "email", inv),
        ", or to the HR hotline at ", K("(555) 555-0100", "phone", co), ".",
    ])
    f.space(10)
    f.para(["Signed: ", K("Taylor Osei", "name", inv), ", Senior HR Investigator, November 14, 2026"])

    f.page_break()
    f.heading("Appendix A - Personnel data attached in error")
    f.para(["The following fields were copied from the personnel system and must not be released:"],
           after=8)
    f.table([170, 110, 224], [
        [["Employee"], ["SSN"], ["Home address"]],
        [[R("Taylor Brennagh", "name", comp)], [R("000-37-5108", "ssn", comp + " SSN.")],
         [R("19 Saltmarsh Row, Eddington Vale, ME 00031", "address", comp + " Repeats from section 2.")]],
        [[K("Gideon Farraday-Pike", "name", resp)],
         [R("666-29-8841", "ssn", "Respondent SSN; repeats from section 2.")],
         [R("5 Windlass Court, Quillon Ridge, ME 00030", "address", "Home address of a natural person.")]],
        [[R("Lucinda Marchetti-Ross", "name", wit)], [R("000-90-2266", "ssn", wit + " SSN.")],
         [R("880 Bramblewood Drive, Unit 12, Eddington Vale, ME 00031", "address", wit + " Home address.")]],
    ], fontname="helv", size=9)
    return b


def build_complex() -> Builder:
    policy = (
        "This staff bulletin will be posted on the internal intranet. Keep staff names and job titles in the "
        "directory's Name and Role columns, and keep the cooperative's own address, main phone line and "
        "general email. Redact staff home addresses, personal phone numbers, personal email addresses and "
        "Social Security numbers. Redact the names and contact details of emergency contacts and of "
        "cooperative members (patients) and of any other private individuals who are not staff, wherever "
        "they appear, even when an emergency contact is also a "
        "staff member listed elsewhere in the directory. In the rotated margin note, keep the records "
        "custodian's name but redact her home phone and home address. Form codes, member numbers, the "
        "watermark and headings are not sensitive."
    )
    b = Builder("complex_layout", "Westmarch Health Cooperative - Staff Bulletin & Directory", policy,
                "Two-column bulletin with mixed fonts, a bordered table whose cells wrap sensitive data over "
                "several lines, text rotated 90 and 270 degrees, a diagonal watermark and a form page with "
                "multiline address blocks.")
    b.contrast("priya", "Priya Vandermolen",
               "Priya Vandermolen is a staff member (kept in the directory's Name column) and also the "
               "emergency contact for another staff member (redacted in the Emergency contact column).")
    b.contrast("custodian", "Odalys Freemantle",
               "The records custodian's name is kept in the rotated margin note, but the same name is "
               "redacted on page 2 where she is listed as a cooperative member (patient).")
    co = "Cooperative business contact details are kept."
    staff_keep = "Staff name in the directory: kept."
    role = "Job title: kept."
    member = "Cooperative member (patient) identifier."
    ec = "Emergency contact identifier."
    staff_pii = "Staff personal identifier."

    page = b.new_page()
    # Banner
    page.draw_rect(pymupdf.Rect(MARGIN, 40, PAGE_W - MARGIN, 104), color=None, fill=(0.93, 0.95, 0.98))
    b.text(page, MARGIN + 10, 46, ["Westmarch Health Cooperative"], fontname="tibo", size=22)
    b.text(page, MARGIN + 10, 74, ["Staff Bulletin - Winter 2026  ", ("FORM WHC-STF-07 rev.C", "cour")],
           fontname="heit", size=10, color=GREY)
    b.text(page, MARGIN + 10, 88, [K("1 Cooperative Square, Westmarch, CO 00080", "address", co), "  |  Main line ",
                                   K("(555) 555-0100", "phone", co), "  |  ",
                                   K("info@westmarchhealth.example", "email", co)],
           fontname="helv", size=8, color=GREY)

    # Rotated margin note (90 degrees, left margin)
    b.rotated(page, (30, 700), [
        "Records custodian: ", K("Odalys Freemantle", "name", "Custodian name is kept.", contrast="custodian"),
        "  -  home ", R("(555) 555-0109", "phone", "Custodian home phone."), "  -  ",
        R("62 Wickerbasket Lane, Ostervale, CO 00084", "address", "Custodian home address."),
    ], fontname="helv", size=7.5, rotate=90, color=GREY)
    # Rotated stamp (270 degrees, right margin)
    b.rotated(page, (PAGE_W - 30, 130), [
        "RECEIVED  12/01/2026  by ", R("Wendell Achterberg", "name", "Name of a private individual who "
                                       "delivered the form (treated as a member)."),
    ], fontname="cobo", size=8, rotate=270, color=(0.6, 0.1, 0.1))

    # Two columns of prose
    cols = [(MARGIN, 300), (318, PAGE_W - MARGIN)]
    f = Flow(b, columns=cols, top=118, bottom=330, fontname="tiro", size=9.5, leading=1.4, page=page)
    f.heading("From the Director", fontname="tibo", size=12)
    f.para([
        "Our clinic welcomed three new staff members this quarter. Please greet ",
        K("Rafferty Oyelowo-Banks", "name", "Staff name: kept."), ", our new pharmacist, and ",
        K("Priya Vandermolen", "name", "Staff name in narrative: kept.", contrast="priya"),
        ", who joins Member Services. The directory below lists everyone's role and the contact details HR "
        "holds on file; please check your own row.",
    ])
    f.para([("\"Good care starts with good records.\"", "tiit"), " - ",
            K("Imogen Saltonstall", "name", "Director (staff): kept."), ", Director"], after=8)
    f.advance()  # start the second column
    f.heading("Member Spotlight", fontname="tibo", size=12)
    f.para([
        "With his permission we are celebrating long-time member ",
        R("Bertrand Quisling-Ames", "name", member), ", age 91, who has volunteered at the front desk every "
        "Tuesday since 2009. Cards can be sent to him at ",
        R("12 Juniper Hollow Road, Apt 4C, Westmarch, CO 00081", "address", member),
        " or by email to ", R("bqames@example.org", "email", member), ".",
    ])
    f.para([("Mixed-format check: ", "hebo"), ("member line ", "cour"),
            R("555.0143", "phone", member + " Partial phone in monospace font.", font="cour"),
            (" (no area code) and ", "helv"), R("+1-555-555-0144", "phone", member + " International format."),
            "."], fontname="tiro", size=9.5)

    # Watermark in an empty area (45 degrees, light grey, not sensitive)
    page.insert_text((190, 720), "SYNTHETIC SAMPLE", fontname="hebo", fontsize=26, color=(0.9, 0.9, 0.9),
                     morph=(pymupdf.Point(190, 720), pymupdf.Matrix(20)))

    # Full-width directory table
    f2 = Flow(b, top=f.bottom + 10, fontname="helv", size=7.5, page=page)
    f2.heading("Staff Directory (HR copy)", fontname="hebo", size=11)
    f2.table([82, 62, 98, 64, 92, 52, 54], [
        [["Name"], ["Role"], ["Home address"], ["Personal phone"], ["Personal email"], ["SSN"],
         ["Emergency contact"]],
        [[K("Imogen Saltonstall", "name", staff_keep)], [K("Director", "title", role)],
         [R("301 Copperbeech Avenue, Westmarch, CO 00080", "address", staff_pii)],
         [R("(555) 555-0111", "phone", staff_pii)],
         [R("imogen.s@example.com", "email", staff_pii)], [R("000-11-3341", "ssn", staff_pii)],
         [R("Lorcan Saltonstall", "name", ec), " ", R("(555) 555-0112", "phone", ec)]],
        [[K("Rafferty Oyelowo-Banks", "name", staff_keep)], [K("Pharmacist", "title", role)],
         [R("27 Halyard Street, Unit 9, Fenwick Hollow, CO 00083", "address", staff_pii)],
         [R("(555) 555-0157", "phone", staff_pii)],
         [R("rafferty.oyelowo-banks@mail.test", "email", staff_pii + " Long email that wraps.")],
         [R("666-02-1185", "ssn", staff_pii)],
         [R("Priya Vandermolen", "name", ec + " She is also staff, but here she is an emergency contact.",
            contrast="priya"), " (partner) ", R("(555) 555-0158", "phone", ec)]],
        [[K("Priya Vandermolen", "name", staff_keep, contrast="priya")], [K("Member Services", "title", role)],
         [R("27 Halyard Street, Unit 9, Fenwick Hollow, CO 00083", "address",
            staff_pii + " Shares a home with the pharmacist.")],
         [R("(555) 555-0158", "phone", staff_pii)],
         [R("priya.v@example.net", "email", staff_pii)], [R("000-64-9020", "ssn", staff_pii)],
         [R("Rafferty Oyelowo-Banks", "name", ec), " ", R("(555) 555-0157", "phone", ec)]],
        [[K("Hollis Tremaine-Achebe", "name", staff_keep)], [K("Nurse Practitioner", "title", role)],
         [R("9 Ferncliff Row, Ostervale, CO 00084", "address", staff_pii)],
         [K("(555) 555-0100", "phone", "Staff member listed the main line, a business number: kept."),
          " (main line)"],
         [K("info@westmarchhealth.example", "email", "Business email: kept.")],
         [R("123-00-9876", "ssn", staff_pii)],
         [R("Ada Tremaine", "name", ec), " ", R("(555) 555-0171", "phone", ec)]],
    ], fontname="helv", size=7.5, header_font="hebo", pad=3)
    f2.para([("Directory codes: ", "hebo"), ("WHC-DIR-2026Q4 / HR-ONLY / v3", "cour")], size=7.5)

    # Page 2: form with multiline address blocks
    page2 = b.new_page()
    b.text(page2, MARGIN, 44, ["Member Change-of-Address Form"], fontname="tibo", size=16)
    b.text(page2, MARGIN, 66, [("Form WHC-MEM-12  ", "cour"), "Complete in block capitals."], fontname="heit",
           size=9, color=GREY)

    def box(x, y, w, h, label, parts, fontname="helv", size=10):
        page2.draw_rect(pymupdf.Rect(x, y, x + w, y + h), color=GREY, width=0.6)
        b.text(page2, x + 4, y + 3, [label], fontname="hebo", size=7, color=GREY)
        b.text(page2, x + 6, y + 15, parts, fontname=fontname, size=size, max_w=w - 12, leading=1.35)

    box(MARGIN, 90, 300, 40, "MEMBER NAME", [R("Odalys Freemantle", "name", member + " Here she is a member.",
                                                   contrast="custodian")], fontname="cobo")
    box(MARGIN + 310, 90, 194, 40, "MEMBER NO.", [K("WHC-M-000318", "member_number",
                                                    "Internal member number: kept under the policy.")],
        fontname="cour")
    box(MARGIN, 140, 250, 80, "OLD ADDRESS", [R("62 Wickerbasket Lane\nOstervale, CO 00084", "address",
                                                member + " Multiline address block.")], fontname="tiro", size=11)
    box(MARGIN + 260, 140, 244, 80, "NEW ADDRESS", [R("Flat 2, The Old Granary\n440 Millrace Road\n"
                                                      "Westmarch, CO 00081", "address",
                                                      member + " Three-line address block.")],
        fontname="tiit", size=11)
    box(MARGIN, 230, 250, 40, "DAYTIME PHONE", [R("(555) 555-0109", "phone", member)], fontname="cour")
    box(MARGIN + 260, 230, 244, 40, "EMAIL", [R("o.freemantle@example.com", "email", member)], fontname="cour")
    box(MARGIN, 280, 504, 70, "REASON FOR CHANGE (free text)", [
        "Moving closer to my son ", R("Casimir Freemantle", "name", "Family member of a member."),
        ", who lives at ", R("7 Orchard Spur, Westmarch, CO 00081", "address", "Family member's address."),
        ". Please send letters there from January.",
    ], fontname="tiit", size=10)
    b.text(page2, MARGIN, 366, ["For office use: processed by ",
                                K("Priya Vandermolen", "name", "Staff acting in official capacity: kept.",
                                  contrast="priya"), ", Member Services, ", K("(555) 555-0100", "phone", co)],
           fontname="helv", size=8.5, color=GREY)
    # A second rotated note on page 2
    b.rotated(page2, (PAGE_W - 30, 90), ["SSN on file (verify): ", R("666-55-0042", "ssn", member + " Rotated SSN.")],
              fontname="cour", size=8, rotate=270)
    return b


FIRST = ["Wendeline", "Orrin", "Philippa", "Cassius", "Linnea", "Barnaby", "Isolde", "Thaddeus", "Marisol",
         "Ignatius", "Delphine", "Evander", "Rosamund", "Leopold", "Saoirse", "Ambrose", "Clementine",
         "Lysander", "Henrietta", "Bartholomew", "Ottoline", "Ferdinand", "Wilhelmina", "Percival"]
LAST = ["Achterberg", "Quillfeather", "Thistlewood", "Marchbanks", "Ravensworth", "Fennimore", "Gallowglass",
        "Pennywhistle", "Underhill-Rao", "Okonkwo-Pratt", "Vasquez-Lund", "Brightmore", "Hollingbrook",
        "Castellane", "Wainscott", "Dunmore-Ibe", "Larkspurne", "Merriweather", "Tolliver", "Ashcombe"]
STREETS = ["Lantern Way", "Fiddlehead Road", "Copperkettle Lane", "Wrenfield Drive", "Bellrope Court",
           "Saltbox Avenue", "Harrow Brook Lane", "Mossgate Terrace", "Kiln Street", "Weatherby Close"]
TOWNS = [("Marrowfield", "OR"), ("Hollowmere", "VT"), ("Fenwick Hollow", "CO"), ("Ostervale", "CO"),
         ("Eddington Vale", "ME"), ("Brightwater", "CA")]
DOMAINS = ["example.com", "example.net", "example.org", "mail.test", "inbox.invalid"]
MERCHANTS = ["Corner Grocer Co-op", "Northgate Fuel", "City Transit Pass", "Bluebell Pharmacy",
             "Riverside Utilities", "Paperleaf Books", "Granary Bakery", "Westmarch Water Dept."]


def build_large(pages: int) -> Builder:
    policy = (
        "These are customer account statements prepared for a software vendor's test environment. Redact "
        "each account holder's name, home address, Social Security number, phone number and email address "
        "on every page. Keep merchant names, transaction amounts and dates, account-servicing clerk names in "
        "the 'Prepared by' line, and the bank's own customer-service details. Some clerks are also customers: "
        "redact a clerk's name where it identifies them as the account holder and keep it in the 'Prepared "
        "by' line."
    )
    b = Builder("large_document", "Fernhill Savings Bank - Statement Batch", policy,
                f"{pages} one-page account statements generated from a fixed random seed, for testing "
                "progress reporting and throughput. Regenerate with --pages to change the size.")
    b.contrast("clerk-customer", "Wendeline Achterberg",
               "Clerk Wendeline Achterberg prepares many statements (kept) and is also the account holder on "
               "every tenth page (redacted there).")
    rng = random.Random(20261214)
    clerk = "Wendeline Achterberg"
    other_clerks = ["Orrin Thistlewood", "Philippa Marchbanks"]
    co = "Bank business contact details are kept."

    for n in range(1, pages + 1):
        if n % 10 == 7:
            holder = clerk
        else:
            holder = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            while holder == clerk:
                holder = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        preparer = clerk if n % 3 != 2 else other_clerks[n % 2]
        town, state = rng.choice(TOWNS)
        street = f"{rng.randint(1, 9999)} {rng.choice(STREETS)}"
        zipc = f"000{rng.randint(10, 99)}"
        ssn = f"{rng.choice(['000', '666'])}-{rng.randint(1, 99):02d}-{rng.randint(1, 9999):04d}"
        phone = f"({rng.randint(201, 989)}) 555-01{rng.randint(0, 99):02d}"
        email = f"{holder.split()[0].lower()}.{rng.randint(10, 99)}@{rng.choice(DOMAINS)}"
        contrast = "clerk-customer" if holder == clerk else None

        f = Flow(b, fontname="helv", size=9.5, leading=1.45)
        f.para(["Fernhill Savings Bank"], fontname="tibo", size=15, after=0)
        f.para([f"Account statement {n:05d}  -  Period ending November 30, 2026"], size=9, color=GREY,
               after=2)
        f.para(["Customer service ", K("(800) 555-0199", "phone", co), "  |  ",
                K("help@fernhill.example", "email", co)], size=8, color=GREY, after=8)
        f.rule()
        f.para([("Account holder: ", "hebo"), R(holder, "name", "Account holder name.", contrast=contrast)],
               after=1)
        f.para([("Address: ", "hebo"), R(f"{street}, {town}, {state} {zipc}", "address",
                                        "Account holder home address.")], after=1)
        f.para([("SSN: ", "hebo"), R(ssn, "ssn", "Account holder SSN."), "     ", ("Phone: ", "hebo"),
                R(phone, "phone", "Account holder phone."), "     ", ("Email: ", "hebo"),
                R(email, "email", "Account holder email.")], after=10)
        rows = [[["Date"], ["Description"], ["Amount"], ["Balance"]]]
        bal = rng.randint(50000, 900000) / 100
        for d in range(1, 9):
            amt = rng.randint(-25000, 30000) / 100
            bal += amt
            rows.append([[f"11/{d * 3:02d}/2026"], [rng.choice(MERCHANTS)], [f"{amt:,.2f}"], [f"{bal:,.2f}"]])
        f.table([80, 250, 87, 87], rows, fontname="helv", size=9)
        f.para([
            "Note: statements for joint accounts are mailed to the first-named holder. If any of the details "
            "above are wrong, call customer service at ", K("(800) 555-0199", "phone", co), ".",
        ], fontname="tiro", size=9.5)
        f.para([("Prepared by: ", "hebo"),
                K(preparer, "name", "Clerk in the 'Prepared by' line: kept.",
                  contrast="clerk-customer" if preparer == clerk and holder == clerk else None),
                ", Account Services"], size=8.5, color=GREY)
    return b


# --------------------------------------------------------------------------
# Verification and CLI
# --------------------------------------------------------------------------


def check(pdf_path: Path, json_path: Path) -> list[str]:
    """Confirm every recorded rectangle contains the text the JSON says it does.

    A character counts as inside a rectangle when the centre of its bounding
    box is inside. Line boxes of neighbouring lines can overlap slightly, so
    plain rectangle intersection would also pick up characters from them.
    """
    data = json.loads(json_path.read_text(encoding="utf-8"))
    errors = []
    doc = pymupdf.open(pdf_path)
    if len(doc) != data["page_count"]:
        errors.append(f"page count {len(doc)} != {data['page_count']}")
    chars_by_page: dict[int, list] = {}

    def page_chars(pno):
        if pno not in chars_by_page:
            chars = []
            for block in doc[pno].get_text("rawdict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        for ch in span["chars"]:
                            r = pymupdf.Rect(ch["bbox"])
                            chars.append((ch["c"], (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
            chars_by_page[pno] = chars
        return chars_by_page[pno]

    for entry in data["redactions"] + data["retained"]:
        expected = "".join(entry["text"].split())
        found = ""
        for loc in entry["locations"]:
            x0, y0, x1, y1 = loc["rect"]
            found += "".join(c for c, cx, cy in page_chars(loc["page"] - 1)
                             if x0 <= cx <= x1 and y0 <= cy <= y1 and not c.isspace())
        if found != expected:
            errors.append(f"{entry['id']}: expected {entry['text']!r}, found {found!r}")
    doc.close()
    return errors


BUILDERS = {
    "basic": lambda a: build_basic(),
    "legal_context": lambda a: build_legal(),
    "multipage": lambda a: build_multipage(),
    "complex_layout": lambda a: build_complex(),
    "large_document": lambda a: build_large(a.pages),
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent,
                        help="output folder (default: the folder containing this script)")
    parser.add_argument("--pages", type=int, default=100, help="page count for large_document.pdf (default 100)")
    parser.add_argument("--only", nargs="+", choices=list(BUILDERS), help="generate only these documents")
    parser.add_argument("--check", action="store_true", help="verify existing PDFs against their JSON instead")
    args = parser.parse_args(argv)
    if args.pages < 1:
        parser.error("--pages must be at least 1")
    names = args.only or list(BUILDERS)
    args.out.mkdir(parents=True, exist_ok=True)

    failed = False
    for name in names:
        pdf, js = args.out / f"{name}.pdf", args.out / f"{name}.json"
        if not args.check:
            _, data = BUILDERS[name](args).save(args.out)
            s = data["summary"]
            print(f"{pdf.name}: {data['page_count']} pages, {s['redactions']} redactions, "
                  f"{s['retained']} retained, {s['contrast_cases']} contrast cases")
        errors = check(pdf, js)
        if errors:
            failed = True
            print(f"  check FAILED for {pdf.name}:")
            for e in errors[:20]:
                print("   ", e)
        elif args.check:
            print(f"{pdf.name}: OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
