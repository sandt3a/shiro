"""One paired, billed FLARE-ON 2026 report test with the host as sole API client."""

import argparse
import base64
import hashlib
import http.client
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from time import monotonic
from uuid import uuid4

from shiro.flash import FlashBudget
from shiro.notes import note_request

CASE = Path("cases/flare26-01")
REPORT = CASE / "reports/flarecaptcha.html.txt"
MODEL = "deepseek-flash"
OUTPUT = 8192


def post(note, payload, key, timeout):
    path = "/chat/completions" if note else "/anthropic/v1/messages"
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    if not note:
        headers["anthropic-version"] = "2023-06-01"
    conn = http.client.HTTPSConnection("api.deepseek.com", timeout=timeout)
    try:
        conn.request("POST", path, json.dumps(payload).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"DeepSeek HTTP {response.status}")
        return response.getheader("Content-Type"), response.read()
    finally:
        conn.close()


def main_usage(body, stream):
    if not stream:
        return json.loads(body)["usage"]
    for line in reversed(body.splitlines()):
        if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
            event = json.loads(line[5:])
            if event.get("type") == "message_delta":
                return event["usage"]
    raise ValueError("Missing final stream usage")


def request(msg, budget, key, deadline):
    note = msg["path"] == "/note"
    data = msg["data"]
    row = {"role": "note" if note else "main"}
    if note:
        payload = note_request(data)
    else:
        if msg["path"] != "/v1/messages" or data["model"] != MODEL:
            raise ValueError("Unexpected model request")
        if any(t.get("name") != "Read" or "type" in t for t in data.get("tools", [])):
            raise ValueError("Only Read is supported")
        payload = data
        payload["max_tokens"] = min(OUTPUT, payload["max_tokens"])
        if payload.get("output_config", {}).get("effort") != "high":
            raise ValueError("Unexpected effort")
        last = json.dumps(data["messages"][-1], ensure_ascii=False)
        row["received_note"] = "<!-- Read " in last
        row["reads"] = [{"raw": str(b["input"].get("file_path", "")).endswith(".raw"),
                         "offset": b["input"].get("offset"), "limit": b["input"].get("limit")}
                        for m in data["messages"] if isinstance(m["content"], list)
                        for b in m["content"] if b.get("type") == "tool_use" and b["name"] == "Read"]
        row["read_count"] = sum(b.get("type") == "tool_result" for m in data["messages"]
                                if isinstance(m["content"], list) for b in m["content"])
    started = monotonic()
    if started >= deadline or not budget.can_request(payload["max_tokens"]):
        raise ValueError("Time or shared spending limit reached")
    kind, body = post(note, payload, key, min(40 if note else 90, deadline - started))
    if note:
        response = json.loads(body)
        usage = response["usage"]
        prompt, output = usage["prompt_tokens"], usage["completion_tokens"]
        cached = usage.get("prompt_cache_hit_tokens", 0)
        text = response["choices"][0]["message"]["content"]
        body = json.dumps({"note": text}).encode()
        kind = "application/json"
    else:
        usage = main_usage(body, payload.get("stream"))
        cached = usage.get("cache_read_input_tokens", 0)
        prompt = usage["input_tokens"] + cached + usage.get("cache_creation_input_tokens", 0)
        output = usage["output_tokens"]
    normalized = {"prompt_tokens": prompt, "completion_tokens": output, "prompt_cache_hit_tokens": cached}
    row.update(budget.charge(normalized, prompt + output))
    row["seconds"] = round(monotonic() - started, 3)
    return row, {"type": kind, "body": base64.b64encode(body).decode(), "status": 200}


def command(mode, folder, image, name, *, report=REPORT, goal=None, notes=None, output=None):
    python = Path(sys.base_prefix).resolve()
    if python in (Path("/"), Path("/usr"), Path("/usr/local")):
        raise ValueError("Use a standalone uv-managed Python installation")
    mounts = [(python, "/opt/python"),
              (Path(os.getenv("SHIRO_CLAUDE_BIN", "/opt/claude-code/bin/claude")), "/opt/claude"),
              (Path("scripts/cc_trial.py"), "/trial.py"),
              (Path("scripts/claude_result_hook.py"), "/hook.py"), (report, "/work/report.txt")]
    if notes:
        mounts.extend((path, target) for target, path in notes.items())
    if mode == "session":
        mounts.append((Path("scripts/cc_session.py"), "/session.py"))
        args = ["/session.py", goal, output]
    else:
        args = ["/trial.py", mode, (CASE / "goal.md").read_text().strip() if goal is None else goal]
    cmd = ["docker", "run", "--rm", "--pull", "never", "--network", "none", "-i",
           "--name", name, "--read-only", "--tmpfs", "/tmp", "--workdir", "/work",
           "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges"]
    for source, target in mounts:
        cmd.extend(["-v", f"{source.resolve(strict=True)}:{target}:ro"])
    return cmd + ["-v", f"{folder.resolve()}/files:/work/files", image, "/opt/python/bin/python3",
                  "-I", "-B", *args]


def run(mode, root, budget, key, image):
    folder = root / mode
    (folder / "files").mkdir(parents=True)
    name = "shiro-" + uuid4().hex
    args = command(mode, folder, image, name)
    started = monotonic()
    rows = []
    final = None
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        try:
            for line in proc.stdout:
                msg = json.loads(line)
                if "final" in msg:
                    final = msg
                    break
                row, reply = request(msg, budget, key, started + 180)
                rows.append(row)
                print(mode, row, flush=True)
                with (folder / "requests.jsonl").open("a") as log:
                    print(json.dumps(row), file=log)
                print(json.dumps(reply), file=proc.stdin, flush=True)
            if proc.wait(timeout=10) or final is None:
                raise RuntimeError("Container exited before returning a result")
        finally:
            if proc.poll() is None:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
    elapsed = round(monotonic() - started, 3)
    candidate = final.pop("final").strip()
    correct = hashlib.sha256(candidate.encode()).hexdigest() == (CASE / "answer.sha256").read_text().strip()
    usage = {k: sum(r["usage"][k] for r in rows)
             for k in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens")}
    notes = list((folder / "files").glob("*/*.note.md"))
    fallback = any("Preview only (note service unavailable)" in n.read_text() for n in notes)
    result = dict(final, mode=mode, solved=correct and not final["error"], seconds=elapsed,
                  total_tokens=usage["prompt_tokens"] + usage["completion_tokens"],
                  report_sha256=hashlib.sha256(REPORT.read_bytes()).hexdigest(), fallback=fallback,
                  usage=usage, image=image, model=MODEL, effort="high",
                  reads=max((r.get("read_count", 0) for r in rows), default=0),
                  note_requests=sum(r["role"] == "note" for r in rows),
                  notes_seen=sum(r.get("received_note", False) for r in rows),
                  cost_upper_yuan=round(sum(r["cost_upper_yuan"] for r in rows), 6))
    (folder / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result, flush=True)
    if (final["error"] or not result["reads"] or fallback
            or (mode == "note" and (not result["notes_seen"] or not notes))):
        raise RuntimeError("Invalid trial. Inspect the recorded usage and hook artifacts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--note-first", action="store_true", help="Reverse the order for a second pair")
    args = parser.parse_args()
    if not (CASE / "answer.sha256").is_file() or not REPORT.is_file():
        parser.error("Missing case. Run scripts/prepare_flare26.py first.")
    root = Path("runs") / ("pair-" + uuid4().hex)
    root.mkdir(mode=0o700, parents=True)
    print(root, flush=True)
    image = subprocess.check_output(["docker", "image", "inspect", "ubuntu:24.04",
                                     "--format", "{{.Id}}"], text=True).strip()
    budget = FlashBudget(Decimal("4"))
    key = Path(".apikey").read_text(encoding="ascii").strip()
    for mode in (("note", "direct") if args.note_first else ("direct", "note")):
        run(mode, root, budget, key, image)
