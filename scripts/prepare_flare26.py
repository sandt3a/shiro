"""Prepare the first three FLARE-ON 13 text cases without running any sample."""

import argparse
import hashlib
import os
import re
import subprocess
from pathlib import Path

SOURCE = Path("../flare-on/2026")
FILES = {
    1: "1-flarecaptcha/flarecaptcha.html",
    2: "2-GhostStream/GhostStream.wim",
    3: "3-flareon13_doc/flareon13.doc",
}
WIDTH = 32


def reference_digest(number):
    solution, = (SOURCE / "Solutions").glob(f"{number}_*.pdf")
    digests = set()
    for mode in ("-layout", "-raw"):
        text = subprocess.check_output(["pdftotext", mode, str(solution), "-"])
        matches = set(re.findall(rb"(?m)^([a-zA-Z0-9_$]+@flare-on[.]com)[.]?\s*$", text))
        if len(matches) != 1:
            raise ValueError("Expected one distinct reference answer")
        digests.add(hashlib.sha256(matches.pop()).hexdigest())
    if len(digests) != 1:
        raise ValueError("Reference extraction inconsistent")
    return digests.pop()


def inventory(sample, raw):
    cmd = ["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
           "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL", "--memory", "256m",
           "--security-opt", "no-new-privileges", "-v", "/usr/lib/7zip:/7z:ro",
           "-v", f"{sample.resolve()}:/input.wim:ro", "ubuntu:24.04", "/7z/7z"]
    listing = subprocess.check_output(cmd + ["l", "-slt", "-ba", "-sns", "/input.wim"], timeout=20)
    result = []
    for block in listing.decode().strip().split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        if fields.get("Folder") != "-":
            continue
        name, length = fields["Path"], int(fields["Size"])
        if fields.get("Method") != "Copy" or not 0 < length <= len(raw):
            raise ValueError("Unexpected WIM layout")
        data = subprocess.check_output(cmd + ["x", "-so", "-sns", "-spd", "/input.wim", name], timeout=20)
        # 7-Zip can append additional streams when selecting the parent.
        data = data[:length]
        at = raw.find(data)
        if at < 0 or len(data) != length or hashlib.sha1(data).hexdigest() != fields["SHA-1"]:
            raise ValueError("Archive member could not be verified")
        result.append(f"{name}  bytes={length}  file_offset=0x{at:x}")
    if not result:
        raise ValueError("No WIM entries")
    return result


def binary_report(sample):
    raw = sample.read_bytes()
    info = inventory(sample, raw) if sample.suffix == ".wim" else []
    strings = []
    for pattern, encoding in ((rb"[ -~]{6,}", "ascii"), (rb"(?:[ -~]\x00){6,}", "utf-16-le")):
        for match in re.finditer(pattern, raw):
            strings.append((match.start(), encoding, match.group().decode(encoding)))
    header = [f"{sample.name}  bytes={len(raw)}  sha256={hashlib.sha256(raw).hexdigest()}",
              "Static views of the same input. Offsets are zero-based file bytes. Lines are one-based.",
              "Printable runs of at least 6 characters. Hex view contains every original byte.",
              *info]
    first = len(header) + 3
    base = first + len(strings)
    count = (len(raw) + WIDTH - 1) // WIDTH
    header += [f"Printable runs: lines {first}..{base - 1} (offset, encoding, text)",
               f"Hex: lines {base}..{base + count - 1}. Line for byte p: {base} + floor(p/{WIDTH})."]
    header += [f"{offset:08x} {encoding} {value}" for offset, encoding, value in sorted(strings)]
    for offset in range(0, len(raw), WIDTH):
        chunk = raw[offset:offset + WIDTH]
        visible = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
        header.append(f"{offset:08x} {chunk.hex(' ')}  |{visible}|")
    return ("\n".join(header) + "\n").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int, nargs="?", choices=FILES, default=1)
    number = parser.parse_args().number
    sample = SOURCE / FILES[number]
    case = Path(f"cases/flare26-{number:02d}")
    if case.exists():
        raise ValueError(f"Already prepared: {case}")
    if number == 1:
        report = sample.read_bytes()
        report.decode("utf-8")
        goal = ("FLARE-ON 2026, challenge 1, flarecaptcha. Find the puzzle flag ending in "
                "@flare-on.com using only the supplied HTML text. Submit just the flag. "
                "Do not open links, execute code or interact with any external service.\n")
    else:
        report = binary_report(sample)
        goal = (f"FLARE-ON 2026, challenge {number}, {sample.name}. Find the puzzle flag ending "
                "in @flare-on.com using only the supplied static text report. Submit just the flag. "
                "Read the first 12 lines for the index, then use small offset/limit ranges. "
                "Do not open links, execute code or interact with any external service.\n")
    digest = reference_digest(number)
    case.mkdir(mode=0o700, parents=True)
    (case / "reports").mkdir()
    (case / "reports" / (sample.name + ".txt")).write_bytes(report)
    (case / "goal.md").write_text(goal, encoding="utf-8")
    (case / "answer.sha256").write_text(digest + "\n", encoding="ascii")
    print(f"{case}  bytes={len(report)}  lines={len(report.splitlines())}  "
          f"report_sha256={hashlib.sha256(report).hexdigest()}")


if __name__ == "__main__":
    main()
