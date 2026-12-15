"""Writes an annotated and a permanently redacted copy of every sample PDF.

Uses each sample's expected redactions (samples/*.json) as the approved list, so the
outputs show the redaction engine on a known-correct set; detection is tested separately.

    cd backend
    .venv/bin/python -m tools.make_sample_outputs

Output goes to samples/output/. Each redacted copy is verified; a failure is reported
and that file is not written.
"""

import sys
from pathlib import Path

from app import redactor
from tests.helpers import NAMES, SAMPLES, expected_redactions, pdf

OUTPUT = SAMPLES / "output"


def main() -> int:
    OUTPUT.mkdir(exist_ok=True)
    failed = False
    for name in NAMES:
        redactions = expected_redactions(name)
        redactor.annotate(pdf(name), OUTPUT / f"{name}-annotated.pdf", redactions)

        redacted = OUTPUT / f"{name}-redacted.pdf"
        redactor.apply(pdf(name), redacted, redactions)
        result = redactor.verify(redacted, redactions)
        if result.passed:
            print(f"{name}: {len(redactions)} boxes, verified")
        else:
            failed = True
            redacted.unlink()
            print(f"{name}: VERIFICATION FAILED, redacted copy not written")
            for f in result.failures:
                print(f"  page {f['page']}: {f['problem']}")
    print(f"Wrote {OUTPUT}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
