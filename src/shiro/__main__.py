import argparse
import hashlib
import json
import math
import re
import sys
from contextlib import ExitStack
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import monotonic
from uuid import uuid4

from .flash import FlashBudget, MICROS
from .model import Model
from .offline import OfflineReports
from .reports import Report


def compact(data) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def parse_decision(raw: str, *, calculator=False) -> tuple[dict, dict]:
    decision = json.loads(raw)
    if not isinstance(decision, dict) or decision.keys() != {"notes", "action"}:
        raise ValueError("Expected notes and action")
    notes, action = decision["notes"], decision["action"]
    if not isinstance(notes, dict) or len(compact(notes).encode()) > 1024:
        raise ValueError("Expected notes object of at most 1 KiB")
    observed = notes.get("observed", [])
    if (notes.keys() - {"observed", "open"} or not isinstance(observed, list)
            or not all(isinstance(x, str) for x in observed)
            or not isinstance(notes.get("open", ""), str)):
        raise ValueError("Invalid notes")
    if not isinstance(action, dict) or not isinstance(action.get("op"), str):
        raise ValueError("Expected one action")
    fields = {
        "read": {"id": str, "line": int, "count": int, "offset": int},
        "search": {"id": str, "text": str},
        "stop": {"reason": str},
        "submit": {"answer": str},
    }.get(action["op"])
    if calculator and action["op"] == "calc":
        fields = {"sheet": str}
    if not fields or action.keys() - fields.keys() - {"op"}:
        raise ValueError("Invalid action")
    for name, kind in fields.items():
        if type(action.get(name, 0 if name == "offset" else None)) is not kind:
            raise ValueError(f"Invalid action field: {name}")
    compact(action).encode()
    return notes, action


class Run:
    def __init__(self, args: argparse.Namespace, *, calculator=None):
        self.args = args
        self.calculator = calculator
        self.started = monotonic()
        self.deadline = self.started + args.timeout
        self.path = Path("runs") / uuid4().hex
        self.turns = self.known_tokens = 0
        self.unknown = False
        self.budget = FlashBudget(args.max_yuan) if args.deepseek_flash else None
        self.notes = {}
        self.answer = None

    def log(self, event: str, **fields):
        entry = {"event": event, "turn": self.turns,
                 "elapsed_seconds": round(monotonic() - self.started, 6), **fields}
        with (self.path / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(compact(entry) + "\n")

    def solve(self, stack: ExitStack) -> tuple[str, str]:
        case = self.args.case
        artifacts = self.path / "artifacts"
        artifacts.mkdir()
        goal = (case / "goal.md").read_text(encoding="utf-8")
        digest = (case / "answer.sha256").read_text(encoding="ascii").strip().lower()
        if not goal.strip() or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid goal.md or answer.sha256")
        paths = sorted((case / "reports").glob("*.txt"))
        if not paths:
            raise ValueError("No reports/*.txt found")
        reports = {f"r{i}": Report(f"r{i}", path, artifacts)
                   for i, path in enumerate(paths, 1)}
        catalog = [report.info for report in reports.values()]
        report_ids = set(reports)
        worker = None
        if self.args.docker:
            reports.clear()
            worker = stack.enter_context(OfflineReports(artifacts, self.args.image, self.deadline))
            result = worker.request({"op": "preview", "id": "r1"})
        else:
            result = reports["r1"].preview()
        model = Model(flash=self.args.deepseek_flash)
        if self.calculator is not None:
            model.instructions += "\n" + self.calculator.instructions
        self.log("start", reports=catalog, result=result, model=model.name,
                 image=self.args.image if worker else None,
                 reasoning_effort=model.reasoning_effort, output_limit=model.output_limit,
                 max_yuan=self.budget.limit / MICROS if self.budget else None)

        while self.turns < self.args.max_turns:
            remaining = {"turns": self.args.max_turns - self.turns,
                         "tokens": self.args.max_tokens - self.known_tokens,
                         "seconds": round(self.deadline - monotonic(), 3)}
            context = {"goal": goal, "reports": catalog, "remaining": remaining,
                       "notes": self.notes, "result": result}
            estimate = model.estimate(context)
            limit = min(model.output_limit, remaining["tokens"] - estimate)
            if self.budget and not self.budget.can_request(max(0, limit)):
                return "budget_exhausted", "yuan"
            if limit <= 0:
                return "budget_exhausted", "tokens"
            if monotonic() >= self.deadline:
                return "budget_exhausted", "timeout"
            self.log("request", turn=self.turns + 1, estimated_input=estimate, max_tokens=limit)
            timeout = self.deadline - monotonic()
            if timeout <= 0:
                return "budget_exhausted", "timeout"

            self.turns += 1
            self.unknown = True
            raw, tokens = model.decide(context, max_tokens=limit, timeout=timeout)
            if monotonic() >= self.deadline:
                return "budget_exhausted", "timeout"
            if tokens is None:
                return "error", "Model usage missing"
            self.known_tokens += tokens
            self.unknown = False
            cost = self.budget.charge(model.usage, tokens) if self.budget else {}
            try:
                notes, action = parse_decision(raw, calculator=self.calculator is not None)
            except ValueError:
                self.log("invalid_decision", tokens=tokens, raw=ascii(raw), **cost)
                raise
            self.notes = notes
            self.log("decision", tokens=tokens, notes=notes, action=action, **cost)

            op = action["op"]
            if op == "submit":
                self.answer = action["answer"]
                correct = hashlib.sha256(self.answer.encode()).hexdigest() == digest
                return ("solved", "match") if correct else ("wrong_answer", "mismatch")
            if op == "stop":
                return "stopped", action["reason"]
            if op == "calc":
                result = self.calculator(action["sheet"], self.deadline)
                self.log("result", result=result)
                continue
            if action["id"] not in report_ids:
                raise ValueError("Unknown report ID")
            if worker:
                result = worker.request(action)
            elif op == "read":
                result = reports[action["id"]].read(action["line"], action["count"], action.get("offset", 0))
            else:
                result = reports[action["id"]].search(action["text"])
            self.log("result", result=result)
        return "budget_exhausted", "turns"

    def execute(self) -> int:
        self.path.mkdir(mode=0o700, parents=True)
        try:
            with ExitStack() as stack:
                status, reason = self.solve(stack)
        except KeyboardInterrupt:
            status, reason = "stopped", "interrupted"
        except TimeoutError:
            status, reason = "budget_exhausted", "timeout"
        except (ValueError, OSError, RecursionError) as exc:
            status, reason = "error", str(exc)
        tokens = "unknown" if self.unknown else self.known_tokens
        elapsed = round(monotonic() - self.started, 6)
        result = {"status": status, "reason": reason, "answer": self.answer,
                  "notes": self.notes, "turns": self.turns, "tokens": tokens,
                  "known_tokens": self.known_tokens, "elapsed_seconds": elapsed}
        if self.budget:
            result["cost_upper_yuan"] = "unknown" if self.unknown else self.budget.spent / MICROS
        (self.path / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.log("finish", **result)
        print(f"{status} {compact(reason)} turns={self.turns} tokens={tokens} "
              f"elapsed={elapsed:.3f}s {self.path}")
        return {"solved": 0, "error": 2}.get(status, 1)


def main() -> int:
    parser = argparse.ArgumentParser(prog="shiro")
    run = parser.add_subparsers(required=True).add_parser("run")
    run.add_argument("case", type=Path)
    run.add_argument("--max-turns", type=int, default=6)
    run.add_argument("--max-tokens", type=int, default=12000)
    run.add_argument("--timeout", type=float, default=120)
    run.add_argument("--docker", action="store_true", help="Read reports in a networkless container")
    run.add_argument("--image", default="python:3.13-alpine", help="Preloaded local Python image")
    run.add_argument("--deepseek-flash", action="store_true", help="Use api.deepseek.com and .apikey")
    run.add_argument("--max-yuan", help="Flash spending limit for this run (default 10)")
    args = parser.parse_args()
    if args.max_yuan is not None and not args.deepseek_flash:
        parser.error("--max-yuan requires --deepseek-flash")
    try:
        args.max_yuan = Decimal(args.max_yuan if args.max_yuan is not None else "10")
        if not args.max_yuan.is_finite() or not 0 < args.max_yuan <= 10:
            parser.error("Expected 0 < --max-yuan <= 10")
    except InvalidOperation:
        parser.error("Invalid --max-yuan")
    if min(args.max_turns, args.max_tokens, args.timeout) <= 0 or not math.isfinite(args.timeout):
        parser.error("Budgets must be positive and finite")
    try:
        return Run(args).execute()
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
