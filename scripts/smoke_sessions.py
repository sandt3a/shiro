"""Offline handoff exercise with real Claude Code and a deterministic Messages stub."""

import base64
import hashlib
import json
import multiprocessing
import re
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from manage_sessions import FINISH, REVIEW, compact, execute, handoff, start
from smoke_claude_hook import event_stream


def reply(payload, block):
    body = event_stream(payload["model"], len(payload["messages"]), block)
    return dict(status=200, type="text/event-stream", body=base64.b64encode(body).decode())


def handle(payload):
    messages = [m for m in payload["messages"] if m["role"] != "system"]
    first = compact(messages[0])
    review, finish = REVIEW[:35] in first, FINISH[:35] in first
    if len(messages) == 1:
        args = {"file_path": "/work/report.txt"}
        if finish:
            content = messages[0]["content"]
            prompt = content if isinstance(content, str) else next(
                b["text"] for b in content if b.get("type") == "text" and FINISH[:35] in b["text"])
            state = json.JSONDecoder().raw_decode(prompt[prompt.index('{"goal"'):])[0]
            (lo, left), (right, hi) = state["note"]["evidence"]
            assert [left + 1, right - 1] in state["uncited"]
            args.update(offset=lo, limit=hi - lo + 1)
        return reply(payload, {"type": "tool_use", "id": "toolu_check", "name": "Read", "input": args})
    assert len(messages) == 3
    result = next(b for b in messages[-1]["content"] if b["type"] == "tool_result")["content"]
    if isinstance(result, list):
        result = "\n".join(x["text"] for x in result)
    source = re.findall(r"(\d+)\s*(?:→|\t)SOURCE ([a-f0-9]+)", result)
    copy = re.findall(r"(\d+)\s*(?:→|\t)COPY ([a-f0-9]+)", result)
    assert source and copy, (result[:150], result[-150:])
    if review:
        assert "OLD_HISTORY_" in result
        # Deliberately leave the third source row out of both notes.
        lo, hi = int(source[0][0]), int(copy[-1][0])
        out = compact(dict(observed="Two ordered manifests", open="Missing row, if any?",
                           evidence=[[lo, lo + 1], [lo + 3, hi]], next="Compare in order"))
    else:
        ids = [x for _, x in source]
        other = [x for _, x in copy]
        missing = [x for x in ids if x not in other]
        assert [x for x in ids if x not in missing] == other
        out = missing[0] if missing else "MATCH"
    return reply(payload, {"type": "text", "text": out})


def rejected(call, reason):
    try:
        call()
    except ValueError as exc:
        assert reason in str(exc), exc
    else:
        raise AssertionError(reason)


def check(case, gap):
    reports = case / "reports"
    reports.mkdir(parents=True)
    marker = "OLD_HISTORY_" + secrets.token_hex(16)
    rows = [secrets.token_hex(5) for _ in range(6)]
    copied = rows.copy()
    expected = copied.pop(2) if gap else "MATCH"
    goal = "Compare SOURCE and COPY in order. Return the missing ID, or MATCH if identical."
    raw = [marker] + [f"Unused sample {i:04d} padding text" for i in range(360 + secrets.randbelow(40))]
    raw += ["SOURCE " + x for x in rows] + ["COPY " + x for x in copied]
    (reports / "manifest.txt").write_text("\n".join(raw) + "\n")
    (case / "goal.md").write_text(goal)
    expected_hash = hashlib.sha256(expected.encode()).hexdigest()
    (case / "answer.sha256").write_text(expected_hash)

    def stub(payload):
        wire = compact(payload)
        assert expected_hash not in wire
        if FINISH[:35] in wire:
            assert marker not in wire and "Two ordered manifests" in wire
            assert REVIEW[:35] not in wire
            if not any(m["role"] == "assistant" for m in payload["messages"]):
                assert all(x not in wire for x in rows)
        elif any(m["role"] == "assistant" for m in payload["messages"]):
            assert marker in wire
        return handle(payload)

    direct = start(case, backend="stub")
    before = execute(direct, "direct", stub=stub)
    root = start(case, backend="stub", requests=4)
    worker = multiprocessing.get_context("spawn").Process(target=execute, args=(root, "review"),
                                                         kwargs={"stub": handle})
    worker.start()
    worker.join()
    assert worker.exitcode == 0
    paused = json.loads((root / "result.json").read_bytes())
    assert paused["status"] == "paused" and paused["requests"] == 2
    assert marker not in (root / "handoff.json").read_text()
    for filename, error in (("report.txt", "Report changed"), ("handoff.json", "not resumable"),
                            ("task.json", "not resumable")):
        path = root / filename
        data = path.read_bytes()
        path.write_bytes(data + b" ")
        rejected(lambda: execute(root, "finish", stub=stub), error)
        path.write_bytes(data)
    after = execute(root, "finish", stub=stub)
    rejected(lambda: execute(root, "finish", stub=stub), "not resumable")
    assert before["status"] == after["status"] == "solved"
    assert after["requests"] == 4
    assert after["tokens"] is None and after["micros"] == 0
    a, b = after["sessions"]
    assert a["id"] != b["id"] and b["unread_cited_lines"] == 0
    assert a["observed_lines"] == len(raw) and b["observed_lines"] == len(rows) + len(copied)
    assert b["reads"] == [{"offset": len(raw) - len(rows) - len(copied) + 1,
                           "limit": len(rows) + len(copied)}]
    old = before["sessions"][0]["message_bytes"][-1]
    new = b["message_bytes"][-1]
    assert new < old and new < a["message_bytes"][-1]
    print(f"gap={gap}: direct={old}B review={a['message_bytes'][-1]}B finish={new}B "
          f"reread={b['reads']} direct_dir={direct} managed_dir={root}", flush=True)
    if gap:
        short = start(case, backend="stub", requests=2)
        execute(short, "review", stub=stub)
        rejected(lambda: execute(short, "finish", stub=stub), "Shared request limit")
        assert len((short / "requests.jsonl").read_text().splitlines()) == 2
        note = json.loads((root / "handoff.json").read_bytes())["note"]
        for refs in ([[0, 1]], [[1, 2], [2, 3]], [[1, len(raw) + 1]], [[True, 1]]):
            rejected(lambda: handoff(compact(dict(note, evidence=refs)), len(raw)), "evidence")
        rejected(lambda: handoff("x" * 2049, 1), "Oversized")


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        check(Path(d) / "missing", True)
        check(Path(d) / "complete", False)
    print("Fresh sessions, gap recovery, checkpoint integrity and shared request limit OK")
