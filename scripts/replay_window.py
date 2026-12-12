"""Counterfactual token accounting only. This never runs a solver."""

import argparse
import csv
import hashlib
from decimal import Decimal
from pathlib import Path

TRACE = Path(__file__).resolve().parents[1] / "benchmarks/flare26-window-100-v1.csv"
DIGEST = "0be862d79258cf2cb0e46a3ce45b221e94ba0758d8f200678dbb4ce67f4d979b"


def load_trace():
    raw = TRACE.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Trace changed")
    return [{k: int(v) for k, v in r.items()} for r in csv.DictReader(raw.decode().splitlines())]


def account(miss, hit, output):
    if min(miss, hit, output) < 0:
        raise ValueError("Negative token count")
    cost = Decimal(100 * miss + 2 * hit + 400 * output) / 100_000_000
    return miss + hit + output, cost


def replay(rows, after=50, fixed=8192, note=4096):
    if not 1 <= after < len(rows) or min(fixed, note) < 0:
        raise ValueError("Use a valid cut and nonnegative state sizes")
    tail = rows[after:]
    prefix = tail[0]["hit"]
    if min(r["hit"] for r in tail) < prefix:
        raise ValueError("Cached prefix not sustained")
    # One cached read to write the note. The new prefix is cold once.
    new = fixed + note
    n = len(tail)
    miss, hit, output = (sum(r[k] for r in rows) for k in ("uncached", "hit", "output"))
    before = account(miss, hit, output)
    projected = account(miss + new, hit - n * prefix + prefix + (n - 1) * new, output + note)
    return before, projected


def large_notes(rows, size):
    """Replace net input jumps of 10k or more, holding later actions fixed."""
    if not 1 <= size <= 10_000:
        raise ValueError("Use 1 to 10000 tokens per note")
    miss, hit, output = (sum(r[k] for r in rows) for k in ("uncached", "hit", "output"))
    indices = []
    removed = 0
    for i, (prev, curr) in enumerate(zip(rows, rows[1:]), 1):
        if removed > curr["hit"]:
            raise ValueError("Insufficient cached input")
        hit -= removed
        gap = curr["uncached"] + curr["hit"] - prev["uncached"] - prev["hit"] - prev["output"]
        if gap < 10_000:
            continue
        if gap > curr["uncached"]:
            raise ValueError("Jump exceeds uncached input")
        indices.append(i)
        # The full jump moves to the note request. Its replacement is cold once.
        miss += size
        output += size
        removed += gap - size
    return indices, account(miss, hit, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--after", type=int, default=50, help="Cut after request 1 to 99")
    parser.add_argument("--fixed", type=int, default=8192, help="Fixed non-note prefix tokens")
    parser.add_argument("--note", type=int, default=4096, help="Generated handoff tokens")
    parser.add_argument("--large-notes", type=int, metavar="SIZE",
                        help="Also model a separate SIZE-token note for each net jump of 10k or more")
    args = parser.parse_args()
    try:
        rows = load_trace()
        before, projected = replay(rows, args.after, args.fixed, args.note)
        if args.large_notes is not None:
            indices, local = large_notes(rows, args.large_notes)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"observed: {before[0]:,} tokens | CNY {before[1]:.8f} at fixed rates | {rows[-1]['end_ms']/1000}s")
    print(f"handoff after {args.after}: {projected[0]:,} tokens | CNY {projected[1]:.8f}")
    print(f"delta: {projected[0]-before[0]:+,} tokens | CNY {projected[1]-before[1]:+.8f}")
    if args.large_notes is not None:
        print(f"notes only after {indices}: {local[0]:,} tokens | CNY {local[1]:.8f}")
        print(f"delta: {local[0]-before[0]:+,} tokens | CNY {local[1]-before[1]:+.8f}")
    print("Projections are independent. Time and outcome unknown.")


if __name__ == "__main__":
    main()
