"""Detection tests that need no LLM: the regex pass and text location."""

import unittest

import pymupdf

from app.scanner import PageText, regex_pass, scan_document

from .helpers import NAMES, load, locations, overlap, pdf

STRUCTURED = {"ssn", "email", "phone"}
# Deliberately partial number in complex_layout ("555.0143", no area code); out of scope for the pattern.
KNOWN_MISSES = {"555.0143"}


def pages_of(name):
    with pymupdf.open(pdf(name)) as doc:
        return [PageText(p) for p in doc]


class RegexPassTest(unittest.TestCase):
    def test_finds_every_ssn_email_and_phone(self):
        for name in NAMES:
            with self.subTest(sample=name):
                found = regex_pass(pages_of(name), ["ssn", "emails", "phones"])
                for page, rect, text in locations(load(name)["redactions"], STRUCTURED):
                    if text in KNOWN_MISSES:
                        continue
                    hit = any(f.page == page and any(overlap(rect, r) > 0.5 for r in f.rects) for f in found)
                    self.assertTrue(hit, f"missed {text!r} on page {page}")

    def test_no_hits_outside_expected_or_retained_items(self):
        # Retained business contacts are matched on purpose; the instructions pass decides on them.
        for name in NAMES:
            with self.subTest(sample=name):
                data = load(name)
                known = locations(data["redactions"]) + locations(data["retained"])
                for f in regex_pass(pages_of(name), ["ssn", "emails", "phones"]):
                    ok = any(f.page == p and any(overlap(rect, r) > 0.5 for r in f.rects) for p, rect, _ in known)
                    self.assertTrue(ok, f"unexpected match {f.text!r} on page {f.page}")

    def test_only_checked_categories(self):
        found = regex_pass(pages_of("basic"), ["ssn"])
        self.assertTrue(found)
        self.assertEqual({f.category for f in found}, {"ssn"})


class LocateTest(unittest.TestCase):
    def test_finds_text_that_wraps_mid_word(self):
        # "rafferty.oyelowo-banks@" / "mail.test" wraps inside a table cell.
        pt = pages_of("complex_layout")[0]
        hits = pt.find("rafferty.oyelowo-banks@mail.test")
        self.assertEqual(len(hits), 1)
        self.assertEqual(len(hits[0]), 2, "one rect per line")

    def test_does_not_match_inside_longer_words(self):
        pt = pages_of("basic")[0]
        self.assertEqual(pt.find("Aber"), [])


class FakeLLM:
    """Stands in for the model: names one real person and one invented one."""

    def complete_json(self, system, user, schema):
        if "items" in schema["properties"]:
            return {"items": [{"text": "Quentin R. Abernathy-Vale", "category": "name"}, {"text": "Nobody Real", "category": "name"}]}
        return {"decisions": [], "additions": []}


class PipelineTest(unittest.TestCase):
    def test_model_output_is_grounded_in_the_page(self):
        findings = scan_document(str(pdf("basic")), FakeLLM(), "", ["names"])
        texts = {f.text for f in findings}
        self.assertIn("Quentin R. Abernathy-Vale", texts)
        self.assertNotIn("Nobody Real", texts, "text not on the page must be dropped")

    def test_unmentioned_candidates_stay_redacted(self):
        # The model returns no decisions; nothing may be silently kept.
        findings = scan_document(str(pdf("basic")), FakeLLM(), "Keep everything", ["ssn"])
        self.assertEqual(len([f for f in findings if f.category == "ssn"]), 3)


if __name__ == "__main__":
    unittest.main()
