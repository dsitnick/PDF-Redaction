"""Redaction tests: apply the samples' expected redactions, then check the result
independently of the app's own verification."""

import tempfile
import unittest
from pathlib import Path

import pymupdf

from app import redactor

from .helpers import NAMES, expected_redactions, load, pdf


def _compact(s: str) -> str:
    return "".join(s.split())


class PermanentRedactionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.outputs = {}
        for name in NAMES:
            out = Path(cls.tmp.name) / f"{name}-redacted.pdf"
            redactor.apply(pdf(name), out, expected_redactions(name))
            cls.outputs[name] = out

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_redacted_text_cannot_be_extracted(self):
        for name in NAMES:
            with self.subTest(sample=name), pymupdf.open(self.outputs[name]) as doc:
                for r in expected_redactions(name):
                    under = _compact(doc[r.page - 1].get_textbox(pymupdf.Rect(r.rects[0])))
                    self.assertNotIn(_compact(r.text), under, f"{r.text!r} still readable on page {r.page}")

    def test_no_overlay_or_annotation_is_left(self):
        for name in NAMES:
            with self.subTest(sample=name), pymupdf.open(self.outputs[name]) as doc:
                self.assertEqual(sum(1 for p in doc for _ in p.annots()), 0)

    def test_retained_text_is_still_there(self):
        for name in NAMES:
            with self.subTest(sample=name), pymupdf.open(self.outputs[name]) as doc:
                for e in load(name)["retained"]:
                    # Wrapped text has one location per line, so read them all.
                    got = "".join(_compact(doc[loc["page"] - 1].get_textbox(pymupdf.Rect(loc["rect"]))) for loc in e["locations"])
                    self.assertIn(_compact(e["text"]), got, f"retained {e['text']!r} damaged")

    def test_layout_and_page_order_are_unchanged(self):
        # Every word that no box touches keeps its exact position.
        for name in NAMES:
            redactions = expected_redactions(name)
            with self.subTest(sample=name), pymupdf.open(pdf(name)) as before, pymupdf.open(self.outputs[name]) as after:
                self.assertEqual(before.page_count, after.page_count)
                for i in range(before.page_count):
                    boxes = [pymupdf.Rect(rect) for r in redactions if r.page == i + 1 for rect in r.rects]
                    remaining = after[i].get_text("words")
                    for w in before[i].get_text("words"):
                        if any(pymupdf.Rect(w[:4]).intersects(b) for b in boxes):
                            continue
                        same_place = any(
                            v[4] == w[4] and abs(v[0] - w[0]) < 0.5 and abs(v[1] - w[1]) < 0.5 for v in remaining
                        )
                        self.assertTrue(same_place, f"{w[4]!r} moved on page {i + 1}")

    def test_metadata_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "with-metadata.pdf"
            with pymupdf.open(pdf("basic")) as doc:
                doc.set_metadata({"author": "Quentin R. Abernathy-Vale"})
                doc.save(src)
            out = Path(tmp) / "out.pdf"
            redactor.apply(src, out, expected_redactions("basic"))
            with pymupdf.open(out) as doc:
                self.assertFalse(doc.metadata.get("author"))


class VerificationTest(unittest.TestCase):
    def test_passes_on_properly_redacted_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in NAMES:
                with self.subTest(sample=name):
                    out = Path(tmp) / f"{name}.pdf"
                    redactor.apply(pdf(name), out, expected_redactions(name))
                    result = redactor.verify(out, expected_redactions(name))
                    self.assertTrue(result.passed, result.failures[:3])

    def test_fails_on_the_unredacted_original(self):
        result = redactor.verify(pdf("basic"), expected_redactions("basic"))
        self.assertFalse(result.passed)

    def test_fails_when_text_is_only_covered_by_black_boxes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "covered.pdf"
            with pymupdf.open(pdf("basic")) as doc:
                for r in expected_redactions("basic"):
                    doc[r.page - 1].draw_rect(pymupdf.Rect(r.rects[0]), color=(0, 0, 0), fill=(0, 0, 0))
                doc.save(out)
            self.assertFalse(redactor.verify(out, expected_redactions("basic")).passed)


class AnnotationTest(unittest.TestCase):
    def test_annotated_copy_has_redact_marks_and_keeps_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "annotated.pdf"
            redactions = expected_redactions("basic")
            redactor.annotate(pdf("basic"), out, redactions)
            with pymupdf.open(out) as doc:
                marks = [a for p in doc for a in p.annots() if a.type[0] == pymupdf.PDF_ANNOT_REDACT]
                self.assertEqual(len(marks), len(redactions))
                self.assertIn("Quentin R. Abernathy-Vale", doc[0].get_text())


if __name__ == "__main__":
    unittest.main()
