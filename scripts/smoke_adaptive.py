"""Exercise context admission and lazy note reads without contacting a provider."""

import hashlib
import json
import re
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from manage_sessions import compact, handoff, read_calls, run_adaptive, start
from shiro import session_policy as policy
from smoke_sessions import rejected, reply

REPORT = "/work/report.txt"
SOFT, HARD = 12 * 1024, 32 * 1024


def context(payload):
    messages = [m for m in payload["messages"] if m["role"] != "system"]
    first = messages[0]["content"]
    if isinstance(first, list):
        first = next(b["text"] for b in first if b.get("type") == "text" and '{"goal"' in b["text"])
    data = json.JSONDecoder().raw_decode(first[first.index('{"goal"'):])[0]
    return data, (len(messages) - 1) // 2


def read(payload, step, offset, limit, path=REPORT):
    return reply(payload, {"type": "tool_use", "id": f"toolu_{step}", "name": "Read",
                           "input": dict(file_path=path, offset=offset, limit=limit)})


def respond(payload, **data):
    return reply(payload, {"type": "text", "text": compact(data)})


def reader(payload):
    data, step = context(payload)
    n = data["session"]
    wire = compact(payload)
    assert policy.input_size(payload) < HARD
    assert policy.ADAPTIVE_OUTPUT in compact(payload["system"])
    assert policy.DIRECT_OUTPUT not in compact(payload["system"])
    assert len(data["index"]) == n - 1 and data["remaining_sessions"] == 5 - n
    assert (policy.WARNING in wire) == (n == 2 and step == 1)
    assert "NeverForwardThis" not in wire
    if policy.CHECKPOINT in wire:
        assert n == 3 and step == 1 and "footer" in wire
        assert "tools" not in payload and "Shiro usage" not in wire and "first source only" not in wire
        return respond(payload, action="handoff", note=dict(
            topic="Footer", observed="OnlyInCheckpoint", evidence=[[700, 700]],
            open="Find indexed row", next="Inspect withheld result"))
    assert wire.count("Shiro usage") == 1
    assert int(re.search(r"input=\s*(\d+)", wire)[1]) == policy.input_size(payload)
    initial_allowance = {1: 11, 2: 9, 3: 7, 4: 4}
    assert int(re.search(r"Requests left including this one: (\d+)", wire)[1]) == initial_allowance[n] - step
    assert "OnlyInCheckpoint" not in wire
    if n > 1:
        assert "first source only" not in wire
    if n > 2:
        assert "OnlyInSecondNote" not in wire and "large batch" not in wire
    if n == 1:
        if step == 0:
            return read(payload, step, 1, 1)
        target = re.search(r"lookup row (\d+)", wire)[1]
        note = dict(topic="Manifest index", observed="IndexPointer=" + target, evidence=[[1, 1]],
                    open="Check batch records", next="Read the batch")
        return respond(payload, action="handoff", note=note)
    if n == 2:
        assert data["working"]["next"] == "Read the batch" and "IndexPointer" not in wire
        if step == 0:
            return read(payload, step, 2, 220)
        assert "large batch" in wire
        return respond(payload, action="handoff", note=dict(
            observed="OnlyInSecondNote", evidence=[[2, 221]], open="Find row", next="Check the footer"))
    if n == 3:
        assert "IndexPointer" not in wire
        if step == 0:
            return read(payload, step, data["lines"], 1)
        assert step == 1 and "footer" in wire
        return read(payload, step, 1, data["lines"])
    assert n == 4 and data["working"]["retry"] == [{"offset": 1, "limit": data["lines"]}]
    assert [x["kind"] for x in data["index"]] == ["model", "soft", "checkpoint"]
    assert data["working"]["next"] == "Inspect withheld result"
    if step == 0:
        assert "WithheldMarker" not in wire
        return read(payload, step, 451, 1, data["working"]["pending"]["path"])
    if step == 1:
        assert "WithheldMarker" in wire
        assert "IndexPointer" not in wire
        selected = next(x for x in data["index"] if x["topic"] == "Manifest index")
        return read(payload, step, 1, 80, "/work/notes/" + selected["id"] + ".json")
    if step == 2:
        return read(payload, step, int(re.search(r"IndexPointer=(\d+)", wire)[1]), 1)
    assert step == 3
    return respond(payload, action="answer", answer=re.search(r"value ([a-f0-9]+)", wire)[1])


def exercise(case):
    rows = ["large batch " + ("b" * 70)] * 700
    target = 500 + secrets.randbelow(100)
    answer = secrets.token_hex(10)
    rows[0] = f"first source only: lookup row {target}"
    rows[300] = "NeverForwardThis"
    rows[450] = "WithheldMarker"
    rows[target - 1] = "value " + answer
    rows[-1] = "footer"
    (case / "reports").mkdir()
    (case / "reports/list.txt").write_text("\n".join(rows))
    (case / "goal.md").write_text("Find the indexed value.")
    (case / "answer.sha256").write_text(hashlib.sha256(answer.encode()).hexdigest())
    root = start(case, backend="stub", adaptive=policy.limits(SOFT, HARD), requests=11)
    paused = run_adaptive(root, pause=True, stub=reader)
    assert paused["status"] == "paused" and paused["requests"] == 2
    first = root / "notes/N001.json"
    original = first.read_bytes()
    first.write_bytes(original + b" ")
    rejected(lambda: run_adaptive(root, resume=True, stub=reader), "Historical note changed")
    first.write_bytes(original)
    for _ in range(2):
        paused = run_adaptive(root, resume=True, pause=True, stub=reader)
    assert paused["status"] == "paused" and paused["requests"] == 7
    pending = root / "session-003/pending.txt"
    raw = pending.read_bytes()
    assert b"NeverForwardThis" in raw
    pending.write_bytes(raw + b" ")
    rejected(lambda: run_adaptive(root, resume=True, stub=reader), "Pending result changed")
    pending.write_bytes(raw)
    state = run_adaptive(root, resume=True, stub=reader)
    assert state["status"] == "solved" and state["requests"] == 11
    rejected(lambda: run_adaptive(root, resume=True, stub=reader), "not resumable")
    sessions = state["sessions"]
    assert len({s["id"] for s in sessions}) == len(sessions) == 4
    assert sessions[1]["soft_at"] == 2 and sessions[2]["blocked_bytes"] >= HARD
    assert sessions[2]["observed_lines"] == 1 and sessions[3]["observed_lines"] == 1
    assert sessions[2]["checkpoint"] == "saved"
    assert json.loads((root / "notes/N003.json").read_bytes())["note"]["evidence"] == [[700, 700]]
    assert sessions[3]["reads"][0]["pending"] == "N003"
    assert sessions[3]["reads"][1]["note"] == "N001"
    assert [s["observed_lines"] for s in sessions] == [1, 220, 1, 1]
    logs = [json.loads(row) for row in (root / "requests.jsonl").read_text().splitlines()]
    assert len(logs) == 11 and [r["index"] for r in logs if r.get("checkpoint")] == [7]
    print(root, "solved", [(s.get("handoff", "answer"), s["input_bytes"]) for s in sessions],
          "blocked", sessions[2]["blocked_bytes"], flush=True)

    def blocked(payload):
        raise AssertionError("Oversized initial request reached provider")

    tiny = start(case, backend="stub", adaptive=policy.limits(1, 2))
    rejected(lambda: run_adaptive(tiny, stub=blocked), "Initial input")
    assert json.loads((tiny / "result.json").read_bytes())["requests"] == 0

    def voluntary(payload):
        if context(payload)[1] == 0:
            return read(payload, 0, 1, 1)
        return respond(payload, action="handoff", note=dict(
            observed="Index", evidence=[[1, 1]], open="Question", next="Check"))

    limited = start(case, backend="stub", adaptive=policy.limits(sessions=1))
    rejected(lambda: run_adaptive(limited, stub=voluntary), "Session limit")
    assert json.loads((limited / "result.json").read_bytes())["status"] == "budget_exhausted"
    print("Initial input guard, session cap, integrity checks and one-shot resume OK")

    def invalid(payload):
        _, step = context(payload)
        wire = compact(payload)
        assert "NeverForwardThis" not in wire
        if policy.CHECKPOINT in wire:
            return respond(payload, action="handoff", note=dict(
                observed="Not delivered", evidence=[[301, 301]], open="Question", next="Check"))
        if step == 0:
            return read(payload, step, 700, 1)
        return read(payload, step, 1, 700)

    fallback = start(case, backend="stub", adaptive=policy.limits(SOFT, HARD))
    result = run_adaptive(fallback, pause=True, stub=invalid)
    assert result["sessions"][0]["checkpoint"] == "invalid" and result["requests"] == 3
    saved = json.loads((fallback / "notes/N001.json").read_bytes())
    assert saved["kind"] == "hard" and saved["delivered"] == [[700, 700]] and "note" not in saved
    print("Unseen checkpoint evidence rejected, pending text retained")

    def overshoot(payload):
        assert not context(payload)[1]
        return read(payload, 0, 1, 700)

    initial = start(case, backend="stub", adaptive=policy.limits(SOFT, HARD))
    result = run_adaptive(initial, pause=True, stub=overshoot)
    assert result["requests"] == 1 and result["sessions"][0]["checkpoint"] == "no_evidence"
    assert result["notes"][0]["evidence"] == [] and result["working"]["pending"]["bytes"] > HARD

    rows = [f"Sample {i:05d} " + "a" * 84 for i in range(4000)]
    (case / "reports/list.txt").write_text("\n".join(rows))
    sizes = []

    def many(payload):
        _, step = context(payload)
        wire = compact(payload)
        if policy.CHECKPOINT in wire:
            assert "tools" not in payload and policy.input_size(payload) < policy.HARD_BYTES
            return respond(payload, action="handoff", note=dict(
                observed="First entry", evidence=[[1, 1]], open="Continue?", next="Check pending"))
        assert "Requests left" not in wire and "CNY 4.000000" in wire
        size = policy.input_size(payload)
        assert size < policy.HARD_BYTES and (policy.WARNING in wire) == (size >= policy.SOFT_BYTES)
        assert int(re.search(r"input=\s*(\d+)", wire)[1]) == size
        assert int(re.search(r"remaining=\s*(\d+)", wire)[1]) == policy.HARD_BYTES - size
        assert int(re.search(r"growth=\s*([+-]\d+)", wire)[1]) == (size - sizes[-1] if sizes else 0)
        sizes.append(size)
        assert step < 20
        return read(payload, step, step * 170 + 1, 170)

    unlimited = start(case, backend="stub", adaptive=policy.limits())
    result = run_adaptive(unlimited, pause=True, stub=many)
    only, = result["sessions"]
    assert result["status"] == "paused" and result["requests"] == len(sizes) + 1 and len(sizes) > 12
    assert only["checkpoint"] == "saved" and only["blocked_bytes"] >= policy.HARD_BYTES
    assert 1 < only["soft_at"] < len(sizes)
    print("Default limits, single session:", result["requests"], "calls, soft at", only["soft_at"],
          "peak", max(sizes), "blocked", only["blocked_bytes"], "checkpoint", only["input_bytes"][-1])


def boundaries():
    payload = {"messages": [{"role": "user", "content": "résumé"}], "system": "a"}
    size = policy.input_size(payload)
    assert size == len(compact(payload).encode())
    assert policy.limits() == {"soft": 192 * 1024, "hard": 256 * 1024, "sessions": 4}
    session = {"input_bytes": []}
    budget = dict(seconds=60, micros=2_000_000, requests_left=None)
    sent, size = policy.admit(payload, policy.limits(800, 900), session, [], **budget)
    assert size == policy.input_size(sent) and "Shiro usage" not in compact(payload)
    assert "soft_at" not in session
    for caps in (policy.limits(size - 1, size), policy.limits(size, size + 1)):
        try:
            policy.admit(payload, caps, session, [], **budget)
        except policy.ForcedHandoff:
            assert session["blocked_bytes"] >= caps["hard"]
        else:
            raise AssertionError("Hard cutoff, including warning overhead, must be enforced")
    assert not session["input_bytes"]
    rejected(lambda: policy.limits(100, 100), "Require")
    rejected(lambda: policy.decision('{"action":"answer","answer":" " }'), "Invalid")
    rejected(lambda: handoff(compact({"topic": "é" * 41}), 1, indexed=True), "topic")
    assert policy.decision('{"action":"stop","reason":"done"}') == ("stop", "done")
    assert policy.decision("item-A") == ("answer", "item-A")
    assert policy.decision("UNKNOWN") == ("stop", "UNKNOWN")
    try:
        policy.decision('{"action":"handoff"')
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("Malformed JSON accepted as an answer")
    args = {"file_path": "/work/notes/N001.json"}
    blocks = [{"type": "tool_use", "id": "t", "name": "Read", "input": args},
              {"type": "tool_result", "tool_use_id": "t", "content": "1\tdata"}]
    msg = dict(model="deepseek-flash", output_config={"effort": "high"}, messages=[dict(content=blocks)])
    seen = set()
    read_calls(msg, ["data"], seen, {args["file_path"]})
    assert not seen
    rejected(lambda: read_calls(msg, ["data"], seen), "indexed notes")


if __name__ == "__main__":
    boundaries()
    with TemporaryDirectory() as folder:
        exercise(Path(folder))
