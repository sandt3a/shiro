"""Replay main-session input sizes and total cost with subsequent actions held fixed."""

import argparse
import csv
import hashlib
from decimal import Decimal
from pathlib import Path

TRACE = Path(__file__).resolve().parents[1] / "benchmarks/flare26-window-100-v1.csv"
DIGEST = "0be862d79258cf2cb0e46a3ce45b221e94ba0758d8f200678dbb4ce67f4d979b"
TAIL = TRACE.with_name("flare26-window-101-140-v1.csv")
TAIL_DIGEST = "40fe5ef16bfd02df23ef3dae256f28216490b5827cf2cf0bfe3b8d4208b81fe4"


def read_trace(path, digest):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"Trace changed: {path.name}")
    return [{k: int(v) for k, v in r.items()} for r in csv.DictReader(raw.decode().splitlines())]


def load_trace(full=False):
    rows = read_trace(TRACE, DIGEST)
    if full:
        rows.extend(read_trace(TAIL, TAIL_DIGEST))
    return rows


def account(miss, hit, output):
    if min(miss, hit, output) < 0:
        raise ValueError("Negative token count")
    cost = Decimal(100 * miss + 2 * hit + 400 * output) / 100_000_000
    return miss + hit + output, cost


def totals(rows):
    return account(*(sum(r[k] for r in rows) for k in ("uncached", "hit", "output")))


def inputs(rows):
    return [r["uncached"] + r["hit"] for r in rows]


def handoff(rows, after, fixed, note):
    if not 1 <= after < len(rows) or min(fixed, note) < 0:
        raise ValueError("Use a valid cut and nonnegative state sizes")
    prefix = rows[after]["hit"]
    new = fixed + note
    main = rows[:after]
    for i, row in enumerate(rows[after:]):
        if row["hit"] < prefix:
            raise ValueError("Cached prefix not sustained")
        main.append(dict(row, uncached=row["uncached"] + (new if i == 0 else 0),
                         hit=row["hit"] - prefix + (new if i else 0)))
    auxiliary = [dict(uncached=0, hit=prefix, output=note)]
    return main, auxiliary


def note_requests(rows, size):
    """Replace jumps of 10k or more. Each note enters the main session once cold."""
    if not 1 <= size <= 10_000:
        raise ValueError("Use 1 to 10000 tokens per note")
    indices, auxiliary = [], []
    main = rows[:1]
    removed = 0
    for i, (prev, curr) in enumerate(zip(rows, rows[1:]), 1):
        if removed > curr["hit"]:
            raise ValueError("Insufficient cached input")
        miss = curr["uncached"]
        hit = curr["hit"] - removed
        gap = miss + curr["hit"] - prev["uncached"] - prev["hit"] - prev["output"]
        if gap >= 10_000:
            if gap > miss:
                raise ValueError("Jump exceeds uncached input")
            indices.append(i)
            auxiliary.append(dict(uncached=gap, hit=0, output=size))
            miss -= gap - size
            removed += gap - size
        main.append(dict(curr, uncached=miss, hit=hit))
    return indices, main, auxiliary


def report(label, main, auxiliary, threshold, baseline=None):
    sizes = inputs(main)
    count = sum(v >= threshold for v in sizes)
    print(f"{label}: main input peak={max(sizes):,} last={sizes[-1]:,} "
          f">={threshold:,}: {count}/{len(main)} | auxiliary input peak={max(inputs(auxiliary), default=0):,}")
    tokens, fee = totals(main + auxiliary)
    print(f"  all calls: {tokens:,} tokens | CNY {fee:.8f} at fixed rates")
    if baseline is not None:
        print(f"  delta: {tokens-baseline[0]:+,} tokens | CNY {fee-baseline[1]:+.8f}")
    return tokens, fee


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Use all 140 requests instead of the first 100")
    parser.add_argument("--threshold", type=int, default=256_000, help="Diagnostic main input threshold in tokens")
    parser.add_argument("--after", type=int, default=50, help="Cut after this main request")
    parser.add_argument("--fixed", type=int, default=8192, help="Fixed non-note prefix tokens")
    parser.add_argument("--note", type=int, default=4096, help="Generated handoff tokens")
    parser.add_argument("--large-notes", type=int, metavar="SIZE",
                        help="Also model a separate SIZE-token note for each net jump of 10k or more")
    args = parser.parse_args()
    if args.threshold <= 0:
        parser.error("Threshold must be positive")
    try:
        rows = load_trace(args.full)
        projected = handoff(rows, args.after, args.fixed, args.note)
        if args.large_notes is not None:
            indices, local, notes = note_requests(rows, args.large_notes)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    baseline = report(f"observed ({rows[-1]['end_ms']/1000}s)", rows, [], args.threshold)
    if args.large_notes is not None:
        report(f"notes only after {indices}", local, notes, args.threshold, baseline)
    report(f"handoff after {args.after}", *projected, args.threshold, baseline)
    print("Independent projections. Evidence retention, time and outcome unknown.")


if __name__ == "__main__":
    main()
