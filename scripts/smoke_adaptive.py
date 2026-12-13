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
    assert [x["kind"] for x in data["index"]] == ["model", "soft", "hard"]
    if step == 0:
        assert "IndexPointer" not in wire
        selected = next(x for x in data["index"] if x["topic"] == "Manifest index")
        return read(payload, step, 1, 80, "/work/notes/" + selected["id"] + ".json")
    if step == 1:
        return read(payload, step, int(re.search(r"IndexPointer=(\d+)", wire)[1]), 1)
    assert step == 2
    return respond(payload, action="answer", answer=re.search(r"value ([a-f0-9]+)", wire)[1])


def exercise(case):
    rows = ["large batch " + ("b" * 70)] * 700
    target = 500 + secrets.randbelow(100)
    answer = secrets.token_hex(10)
    rows[0] = f"first source only: lookup row {target}"
    rows[300] = "NeverForwardThis"
    rows[target - 1] = "value " + answer
    rows[-1] = "footer"
    (case / "reports").mkdir()
    (case / "reports/list.txt").write_text("\n".join(rows))
    (case / "goal.md").write_text("Find the indexed value.")
    (case / "answer.sha256").write_text(hashlib.sha256(answer.encode()).hexdigest())
    root = start(case, backend="stub", adaptive=policy.limits(SOFT, HARD), requests=9)
    paused = run_adaptive(root, pause=True, stub=reader)
    assert paused["status"] == "paused" and paused["requests"] == 2
    first = root / "notes/N001.json"
    original = first.read_bytes()
    first.write_bytes(original + b" ")
    rejected(lambda: run_adaptive(root, resume=True, stub=reader), "Historical note changed")
    first.write_bytes(original)
    state = run_adaptive(root, resume=True, stub=reader)
    assert state["status"] == "solved" and state["requests"] == 9
    rejected(lambda: run_adaptive(root, resume=True, stub=reader), "not resumable")
    sessions = state["sessions"]
    assert len({s["id"] for s in sessions}) == len(sessions) == 4
    assert sessions[1]["soft_at"] == 2 and sessions[2]["blocked_bytes"] >= HARD
    assert sessions[2]["observed_lines"] == 1 and sessions[3]["observed_lines"] == 1
    assert json.loads((root / "notes/N003.json").read_bytes())["delivered"] == [[700, 700]]
    assert sessions[3]["reads"][0]["note"] == "N001"
    assert [s["observed_lines"] for s in sessions] == [1, 220, 1, 1]
    assert len((root / "requests.jsonl").read_text().splitlines()) == 9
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


def boundaries():
    payload = {"messages": [{"role": "user", "content": "résumé"}], "system": "a"}
    size = policy.input_size(payload)
    assert size == len(compact(payload).encode())
    session = {"input_bytes": []}
    assert policy.admit(dict(payload), policy.limits(size + 1, size + 2), session, []) == size
    assert "soft_at" not in session
    for caps in (policy.limits(size - 1, size), policy.limits(size, size + 1)):
        try:
            policy.admit(dict(payload), caps, session, [])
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
