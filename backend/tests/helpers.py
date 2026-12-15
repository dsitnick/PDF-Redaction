"""Shared helpers: load a sample and its expected results from samples/."""

import json
from pathlib import Path
from types import SimpleNamespace

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
NAMES = ["basic", "legal_context", "multipage", "complex_layout", "large_document"]


def load(name: str) -> dict:
    return json.loads((SAMPLES / f"{name}.json").read_text())


def pdf(name: str) -> Path:
    return SAMPLES / f"{name}.pdf"


def locations(entries: list[dict], categories: set[str] | None = None) -> list[tuple[int, list[float], str]]:
    """(page, rect, text) for every location of every entry, optionally filtered by category."""
    return [
        (loc["page"], loc["rect"], e["text"])
        for e in entries
        if categories is None or e["category"] in categories
        for loc in e["locations"]
    ]


def expected_redactions(name: str) -> list[SimpleNamespace]:
    """The sample's expected redactions, one per location, shaped like the app's redactions."""
    return [
        SimpleNamespace(id=f"{e['id']}-{i}", page=loc["page"], rects=[tuple(loc["rect"])], text=e["text"])
        for e in load(name)["redactions"]
        for i, loc in enumerate(e["locations"])
    ]


def overlap(a, b) -> float:
    """Intersection area divided by the smaller rect's area."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / smaller if smaller > 0 else 0.0
