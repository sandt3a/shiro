"""Exercise Claude Code against a loopback Messages stub, without any API key."""

import json
import os
import secrets
import shlex
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread


def event_stream(model, index, block):
    reason = "tool_use" if block["type"] == "tool_use" else "end_turn"
    usage = {"input_tokens": 10, "output_tokens": 10}
    msg = {"id": f"msg_{index}", "type": "message", "role": "assistant",
           "model": model, "content": [], "stop_reason": None, "usage": usage}
    events = [
        {"type": "message_start", "message": msg},
        {"type": "content_block_start", "index": 0, "content_block": block.copy()},
    ]
    if reason == "tool_use":
        events[1]["content_block"]["input"] = {}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
    else:
        events[1]["content_block"]["text"] = ""
        delta = {"type": "text_delta", "text": block["text"]}
    events += [
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None}, "usage": usage},
        {"type": "message_stop"},
    ]
    data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
    return data


class Messages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/note":
            self.server.note_calls.append(payload)
            response = {"note": f"Observation: PREVIEW_OK for {payload['goal']} at L{payload['start_line']}"}
            data = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.split("?")[0] != "/v1/messages":
            self.send_error(404)
            return
        state = self.server
        messages = json.dumps(payload["messages"])
        if "SHIRO_TOOL_PROBE" not in messages:
            self.send_error(404)
            return
        state.efforts.append(payload.get("output_config", {}).get("effort"))
        if state.calls == 0:
            tool = state.tool
            args = {"file_path": str(state.sample)} if tool == "Read" else {"command": "cat probe.txt"}
            block = {"type": "tool_use", "id": "toolu_probe", "name": tool, "input": args}
        else:
            state.seen = messages
            block = {"type": "text", "text": "done"}
        state.calls += 1
        data = event_stream(payload["model"], state.calls, block)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def check(tool, root, notes=False):
    root.mkdir()
    sample = root / "probe.txt"
    marker = secrets.token_hex(16)
    raw = "PREVIEW_OK\n" + "sample line\n" * 300 + marker
    sample.write_text(raw, encoding="utf-8")
    hook = Path(__file__).resolve().with_name("claude_result_hook.py")
    command = shlex.join([sys.executable, str(hook)])
    settings = {"hooks": {"PostToolUse": [{"matcher": tool, "hooks": [
        {"type": "command", "command": command}]}]}}
    with HTTPServer(("127.0.0.1", 0), Messages) as server:
        server.tool, server.sample, server.calls, server.seen = tool, sample, 0, ""
        server.efforts = []
        server.note_calls = []
        env = {
            "HOME": str(root), "PATH": os.environ["PATH"], "SHIRO_HOOK_DIR": str(root / "saved"),
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "ANTHROPIC_API_KEY": "local-test-only", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CONFIG_DIR": str(root / ".claude"), "DISABLE_AUTOUPDATER": "1",
        }
        if notes:
            env.update(SHIRO_HOOK_MODE="note", SHIRO_NOTE_GOAL="first",
                       SHIRO_NOTE_URL=env["ANTHROPIC_BASE_URL"] + "/note")
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            proc = subprocess.run([
                "claude", "-p", "--no-session-persistence", "--strict-mcp-config",
                "--setting-sources", "", "--settings", json.dumps(settings),
                "--model", "deepseek-flash", "--effort", "high", "--permission-mode", "dontAsk",
                "--tools", tool, "--allowedTools", "Read" if tool == "Read" else "Bash(cat probe.txt)",
                "--max-turns", "2", "--system-prompt", "Run the local test.",
                "SHIRO_TOOL_PROBE",
            ], cwd=root, env=env, timeout=35, capture_output=True, text=True)
            saved = list((root / "saved").glob("*/*.raw" if notes else "*/*.txt"))
            if notes and saved:
                path = saved[0]
                note = path.with_suffix(".note.md")
                assert server.note_calls[0]["text"] == raw and "first" in note.read_text()
                assert "first" in server.seen
                env["SHIRO_NOTE_GOAL"] = "second"
                subprocess.run([sys.executable, hook, "--renote", path], env=env,
                               stdout=subprocess.DEVNULL, check=True, timeout=5)
                assert "second" in note.read_text()
                event = {"hook_event_name": "PostToolUse", "tool_name": "Read",
                         "tool_response": {"type": "text", "file": {"filePath": str(path), "content": raw}}}
                assert not subprocess.check_output([sys.executable, hook], input=json.dumps(event).encode(),
                                                   env=env, timeout=5)
                assert len(server.note_calls) == 2
        finally:
            server.shutdown()
    if proc.returncode or len(saved) != 1:
        raise RuntimeError(f"{tool}: calls={server.calls} files={len(saved)} {proc.stdout[:300]} {proc.stderr[:300]}")
    assert server.efforts == ["high", "high"], server.efforts
    assert saved[0].read_bytes() == raw.encode(), tool
    assert "PREVIEW_OK" in server.seen and str(saved[0]) in server.seen, tool
    assert marker not in server.seen, tool
    print(f"{tool} notes={notes}: {len(raw)} bytes saved, path delivered, original tail absent")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        for name in ("Read", "Bash"):
            check(name, Path(folder) / name)
            check(name, Path(folder) / (name + "-note"), notes=True)
