"""Paired trials on two synthetic functions, with a single Flash spending limit."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from time import monotonic
from uuid import uuid4

from shiro.__main__ import Run
from shiro.flash import MICROS

SOURCE = Path("benchmarks/toolbox-v1/receipts.c")
CASES = {
    "invoice": ((89, 17843, 1), (56, 6729, 1)),
    "balance": ((73621, 2849, 9), (13465, 3761, 4)),
}
ORDER = [("invoice", x) for x in "ABCD"] + [("balance", x) for x in "DCBA"]
CHECK = """Before submitting, predict the separate example's return value, then read r2
to check it. Put prediction=<decimal> in notes.open on the action that first accesses r2.
If the prediction disagrees, revisit the rule. Never submit the example's value."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepare():
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}",
                                     os.getenv("SHIRO_TOOLBOX_IMAGE", "shiro-toolbox:12.2")], text=True).strip()
    root = Path("runs") / ("toolbox-" + uuid4().hex)
    root.mkdir(mode=0o700, parents=True)
    started = monotonic()
    data = subprocess.check_output(
        ["scripts/toolbox", "run", "--input", str(SOURCE), "bash", "-ec",
         """gcc -g -O0 -Wall -Wextra -Werror -x c /input/sample -o receipts
         while read -r name a b c; do ./receipts "$name" "$a" "$b" "$c"; done
         decompile receipts"""],
        env=dict(os.environ, SHIRO_TOOLBOX_IMAGE=image), timeout=120,
        input="".join(f"{name} {a} {b} {c}\n" for name, args in CASES.items()
                      for a, b, c in args).encode())
    *values, report = data.split(b"\n", len(CASES) * 2)
    if not all(v.isdigit() for v in values) or len(values) != 2 * len(CASES):
        raise ValueError("Unexpected fixture output")
    plan = dict(image=image, source=digest(SOURCE.read_bytes()), report=digest(report),
                setup_seconds=monotonic() - started, order=ORDER, turns=8, seconds=120, tokens=24000,
                inputs={})
    for i, (name, (target, example)) in enumerate(CASES.items()):
        answer, check = values[i*2:i*2 + 2]
        signature = f"uint {name}(".encode()
        if signature not in report[1024:-1024] or answer in report or answer == check:
            raise ValueError("Fixture should require looking up the function")
        for arm in "ABCD":
            case = root / f"{name}-{arm}"
            (case / "reports").mkdir(parents=True)
            goal = (f"Find the unsigned decimal return value of {name}{target} from the Ghidra C "
                    f"listing in r1. Use the actual function body. All values fit uint32. "
                    f"r2 contains the result of a separate example {name}{example}. "
                    "Submit just the target decimal digits, no whitespace.")
            if arm in "CD":
                goal += "\n" + CHECK
            (case / "goal.md").write_text(goal)
            (case / "answer.sha256").write_text(digest(answer))
            (case / "reports/1-listing.txt").write_bytes(report)
            (case / "reports/2-example.txt").write_bytes(check + b"\n")
            for path in case.rglob("*"):
                if path.is_file():
                    plan["inputs"][str(path.relative_to(root))] = digest(path.read_bytes())
    (root / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    print(root, flush=True)
    return root


class Calculator:
    instructions = """Additional action: {"op":"calc","sheet":"x=37*81\\nx+x//7"}.
Use this integer calculator to avoid arithmetic errors. Each sheet starts empty. Use Python
integer literals, assignments, + - * // % ==, parentheses, and optionally one for loop using
range(start,stop) with at most 100 steps. Use plain assignments, no imports or calls.
End with an expression (no print). At most 2048 UTF-8 bytes. The tool returns its value."""

    def __init__(self, image):
        self.image = image

    def __call__(self, sheet, deadline):
        if len(sheet.encode()) > 2048:
            return dict(op="calc", error="Sheet too long")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            raw = subprocess.check_output(
                ["scripts/toolbox", "run", "--input", "scripts/integer_sheet.py",
                 "python3", "-I", "-B", "-S", "/input/sample"],
                input=sheet.encode(), timeout=min(remaining, 10),
                env=dict(os.environ, SHIRO_TOOLBOX_IMAGE=self.image))
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError from exc
        return dict(op="calc", **json.loads(raw))


def measure(root, plan, name, arm, available):
    case = root / f"{name}-{arm}"
    files = {str(p.relative_to(root)): digest(p.read_bytes()) for p in case.rglob("*") if p.is_file()}
    if files != {k: v for k, v in plan["inputs"].items() if k.startswith(case.name + "/")}:
        raise ValueError("Trial input changed")
    args = argparse.Namespace(case=case, image=plan["image"], docker=True, deepseek_flash=True,
                              max_tokens=plan["tokens"], max_turns=plan["turns"],
                              timeout=plan["seconds"], max_yuan=Decimal(available) / MICROS)
    runner = Run(args, calculator=Calculator(args.image) if arm in "BD" else None)
    print(name, arm, runner.path, flush=True)
    runner.execute()
    result = json.loads((runner.path / "result.json").read_bytes())
    events = [json.loads(line) for line in (runner.path / "events.jsonl").read_bytes().splitlines()]
    actions = [e for e in events if e["event"] == "decision"]
    uses = [e["usage"] for e in events if "usage" in e]
    probe = next((e for e in actions if e["action"].get("id") == "r2"), None)
    prediction = re.search(r"prediction=(\d+)", probe["notes"].get("open", "")) if probe else None
    reference = (case / "reports/2-example.txt").read_text().strip()
    row = dict(case=name, arm=arm, run=runner.path.name, status=result["status"],
               seconds=result["elapsed_seconds"], tokens=result["tokens"],
               micros=None if runner.unknown else runner.budget.spent,
               peak=max((u["prompt_tokens"] for u in uses), default=None),
               output=sum(u["completion_tokens"] for u in uses),
               actions=[e["action"]["op"] for e in actions], example=bool(probe),
               prediction_ok=None if not prediction else prediction[1] == reference)
    with (root / "results.jsonl").open("a") as stream:
        print(json.dumps(row), file=stream)
    print(row, flush=True)
    if runner.unknown or result["status"] in ("error", "stopped") and result["reason"] == "interrupted":
        raise RuntimeError("Interrupted or unpriced trial")
    return runner.budget.spent


def trial(root, yuan):
    plan = json.loads((root / "plan.json").read_bytes())
    remaining = int(yuan * MICROS)
    with (root / "budget.json").open("x") as stream:
        json.dump(dict(limit_micros=remaining, model="deepseek-flash", effort="high"), stream)
    for name, arm in plan["order"]:
        remaining -= measure(root, plan, name, arm, remaining)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deepseek-flash", action="store_true", help="Run all eight paid trials")
    parser.add_argument("--max-yuan", type=Decimal, default=Decimal("4"))
    options = parser.parse_args()
    if not options.max_yuan.is_finite() or not 0 < options.max_yuan <= 10:
        parser.error("Use a positive shared budget of at most 10 yuan")
    root = prepare()
    if options.deepseek_flash:
        trial(root, options.max_yuan)
