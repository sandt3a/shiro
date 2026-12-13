"""Score the frozen Read control or two matched compare_notes runs without provider calls."""

import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "benchmarks/flare26-read-v1.json"
FIELDS = ("miss", "hit", "output")
MODES = ("direct", "note")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_hash(path, expected):
    data = path.read_bytes()
    if expected is not None:
        require(hashlib.sha256(data).hexdigest() == expected, f"Hash mismatch: {path}")
    return data


def read_run(folder, mode, contract, frozen=None):
    result = json.loads(check_hash(folder / "result.json", frozen["result_sha256"] if frozen else None))
    lines = check_hash(folder / "requests.jsonl", frozen["usage_sha256"] if frozen else None).splitlines()
    rows = [json.loads(line) for line in lines]
    require(all(result[k] == contract[k] for k in ("model", "effort", "image")), "Protocol mismatch")
    if frozen is None:
        require(result["report_sha256"] == contract["report_sha256"], "Report mismatch")
        require(result["fallback"] is False, "Note fallback")
    require(result["mode"] == mode and result["error"] is False and result["denials"] == 0, "Invalid run")
    require(0 < result["turns"] <= contract["turn_limit"], "Turn limit exceeded")
    require(rows and all(r["role"] in ("main", "note") for r in rows), "Invalid requests")
    reads = max(r.get("read_count", 0) for r in rows)
    require(reads == result["reads"] and reads > 0, "Invalid reading count")
    notes = sum(r["role"] == "note" for r in rows)
    require(notes == result["note_requests"] and bool(notes) == (mode == "note"), "Invalid arm")
    require(sum(r.get("received_note", False) for r in rows) == result["notes_seen"] == notes,
            "Missing note delivery")
    fields = ("prompt_tokens", "prompt_cache_hit_tokens", "completion_tokens")
    for row in rows:
        usage = row["usage"]
        require(all(type(usage[k]) is int and usage[k] >= 0 for k in fields)
                and usage["prompt_cache_hit_tokens"] <= usage["prompt_tokens"]
                and usage["completion_tokens"] <= contract[row["role"] + "_output_limit"], "Invalid usage")
    totals = {k: sum(r["usage"][k] for r in rows) for k in fields}
    require(totals == result["usage"], "Usage mismatch")
    hit = totals["prompt_cache_hit_tokens"]
    observed = dict(passed=result["solved"], ms=round(result["seconds"] * 1000), reads=reads,
                    main_inputs=[r["usage"]["prompt_tokens"] for r in rows if r["role"] == "main"],
                    aux_inputs=[r["usage"]["prompt_tokens"] for r in rows if r["role"] == "note"],
                    requests=len(rows), hit=hit, miss=totals["prompt_tokens"] - hit,
                    output=totals["completion_tokens"])
    if frozen is not None:
        require(all(frozen[k] == v for k, v in observed.items()), "Frozen counts differ")
    else:
        require(sum(observed[k] for k in FIELDS) == result["total_tokens"], "Token total differs")
    return observed


def summarize(records, rates):
    n = len(records)
    for r in records:
        require(type(r["passed"]) is bool and all(type(r[k]) is int and r[k] >= 0 for k in FIELDS)
                and type(r["ms"]) is int and r["ms"] > 0, "Invalid observation")
        sizes = r["main_inputs"] + r["aux_inputs"]
        require(r["main_inputs"] and all(type(n) is int and n > 0 for n in sizes)
                and len(sizes) == r["requests"] and sum(sizes) == r["miss"] + r["hit"],
                "Invalid request input sizes")
    tokens = sum(r[k] for r in records for k in FIELDS)
    fee = sum(r[k] * Decimal(str(rates[k])) for k in FIELDS for r in records) / 1_000_000
    return {"passes": sum(r["passed"] for r in records), "attempts": n,
            "peaks": [max(r["main_inputs"]) for r in records],
            "last": [r["main_inputs"][-1] for r in records],
            "aux_peaks": [max(r["aux_inputs"], default=0) for r in records],
            "total_ms": sum(r["ms"] for r in records), "total_tokens": tokens, "cny": fee}


def score(snapshot, verify=False, folders=None):
    pairs = snapshot["pairs"]
    require(len(pairs) == 2 and len({p["run"] for p in pairs}) == 2, "Need two distinct pairs")
    require([p["order"] for p in pairs] == [list(MODES), list(reversed(MODES))], "Order mismatch")
    if verify or folders:
        case = ROOT / "cases" / snapshot["case"]
        contract = snapshot["contract"]
        check_hash(case / "goal.md", contract["goal_sha256"])
        check_hash(case / "reports/flarecaptcha.html.txt", contract["report_sha256"])
        check_hash(ROOT / "scripts/cc_trial.py", contract["trial_script_sha256"])
        if folders:
            require(len({p.resolve() for p in folders}) == 2, "Need two distinct pairs")
        checked = []
        for i, pair in enumerate(pairs):
            directory = folders[i] if folders else ROOT / "runs" / pair["run"]
            data = {}
            for mode in MODES:
                data[mode] = read_run(directory / mode, mode, contract, None if folders else pair[mode])
            checked.append(data)
        pairs = checked
    results = {mode: summarize([p[mode] for p in pairs], snapshot["rates_cny_per_million"]) for mode in MODES}
    for pair in pairs:
        require(not pair["direct"]["aux_inputs"] and pair["note"]["aux_inputs"], "Wrong input roles")
        upper_micros = sum(2 * (pair[m]["miss"] + pair[m]["hit"]) + 8 * pair[m]["output"] for m in MODES)
        require(upper_micros <= snapshot["contract"]["pair_budget_cny"] * 1_000_000, "Pair over budget")
    return results


def compare(direct, note):
    dp = note["passes"] - direct["passes"]
    dt = note["total_ms"] - direct["total_ms"]
    dk = note["total_tokens"] - direct["total_tokens"]
    if dp < 0:
        verdict = "fewer passes"
    elif not note["passes"]:
        verdict = "no passes"
    elif dp == dt == dk == 0:
        verdict = "tie"
    elif dt <= 0 and dk <= 0:
        verdict = "improvement"
    elif dp == 0 and dt >= 0 and dk >= 0:
        verdict = "more resources"
    else:
        verdict = "trade-off"
    return f"note - direct: passes={dp:+d} s={dt/1000:+.3f} tokens={dk:+d} | overall: {verdict}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--verify-runs", action="store_true", help="Check the frozen logs, input and CLI driver")
    source.add_argument("--pairs", nargs=2, type=Path, metavar=("DIRECT_FIRST", "NOTE_FIRST"),
                        help="Score two new local pair directories in the declared order")
    args = parser.parse_args()
    try:
        snapshot = json.loads(SNAPSHOT.read_bytes())
        results = score(snapshot, args.verify_runs, args.pairs)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    label = "new pairs, order declared" if args.pairs else f"frozen, logs checked: {args.verify_runs}"
    print(f"{snapshot['name']} | one task | {label}")
    for mode, stats in results.items():
        print(f"{mode:7} passed={stats['passes']}/{stats['attempts']} total s={stats['total_ms']/1000:.3f} "
              f"tokens={stats['total_tokens']} CNY={stats['cny']:.8f}")
        print(f"  main input peaks={stats['peaks']} last={stats['last']} | "
              f"auxiliary peaks={stats['aux_peaks']} (pair order)")
        for label, count in (("per attempt", stats["attempts"]), ("per pass", stats["passes"])):
            if not count:
                print(f"  {label}: n/a")
                continue
            print(f"  {label:11} s={stats['total_ms']/count/1000:.4f} "
                  f"tokens={stats['total_tokens']/count:.1f} CNY={stats['cny']/count:.8f}")
    for key in ("peaks", "last"):
        baseline = sum(results["direct"][key])
        ratio = sum(results["note"][key]) / baseline - 1
        print(f"mean main input {key}: {ratio:+.1%} vs direct")
    print(compare(**results))


if __name__ == "__main__":
    main()
