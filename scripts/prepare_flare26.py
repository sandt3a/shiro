"""Prepare the single FLARE-ON 13 text case without launching the sample."""

import hashlib
import re
import subprocess
from pathlib import Path


def main():
    source = Path("../flare-on/2026")
    sample = source / "1-flarecaptcha/flarecaptcha.html"
    solution = source / "Solutions/1_ flarecaptcha.pdf"
    report = sample.read_bytes()
    report.decode("utf-8")
    text = subprocess.check_output(["pdftotext", "-layout", str(solution), "-"])
    matches = set(re.findall(rb"(?m)^([a-zA-Z0-9_]+@flare-on[.]com)[.]?\s*$", text))
    if len(matches) != 1:
        raise ValueError("Expected one distinct reference answer")
    digest = hashlib.sha256(matches.pop()).hexdigest()

    case = Path("cases/flare26-01")
    case.mkdir(mode=0o700, parents=True)
    (case / "reports").mkdir()
    (case / "reports/flarecaptcha.html.txt").write_bytes(report)
    (case / "goal.md").write_text(
        "FLARE-ON 2026, challenge 1, flarecaptcha. Find the puzzle flag ending in "
        "@flare-on.com using only the supplied HTML text. Submit just the flag. "
        "Do not open links, execute code or interact with any external service.\n",
        encoding="utf-8",
    )
    (case / "answer.sha256").write_text(digest + "\n", encoding="ascii")
    print(f"{case}  report_sha256={hashlib.sha256(report).hexdigest()}")


if __name__ == "__main__":
    main()
