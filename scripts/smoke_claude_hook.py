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


class Messages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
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
            reason = "tool_use"
        else:
            state.seen = messages
            block = {"type": "text", "text": "done"}
            reason = "end_turn"
        state.calls += 1
        usage = {"input_tokens": 10, "output_tokens": 10}
        msg = {"id": f"msg_{state.calls}", "type": "message", "role": "assistant",
               "model": payload["model"], "content": [], "stop_reason": None, "usage": usage}
        events = [
            {"type": "message_start", "message": msg},
            {"type": "content_block_start", "index": 0, "content_block": block.copy()},
        ]
        if reason == "tool_use":
            events[1]["content_block"]["input"] = {}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(args)}
        else:
            events[1]["content_block"]["text"] = ""
            delta = {"type": "text_delta", "text": "done"}
        events += [
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None}, "usage": usage},
            {"type": "message_stop"},
        ]
        data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def check(tool, root):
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
        env = {
            "HOME": str(root), "PATH": os.environ["PATH"], "SHIRO_HOOK_DIR": str(root / "saved"),
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "ANTHROPIC_API_KEY": "local-test-only", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CONFIG_DIR": str(root / ".claude"), "DISABLE_AUTOUPDATER": "1",
        }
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
        finally:
            server.shutdown()
    saved = list((root / "saved").glob("*/*.txt"))
    if proc.returncode or len(saved) != 1:
        raise RuntimeError(f"{tool}: calls={server.calls} files={len(saved)} {proc.stdout[:300]} {proc.stderr[:300]}")
    assert server.efforts == ["high", "high"], server.efforts
    assert saved[0].read_bytes() == raw.encode(), tool
    assert "PREVIEW_OK" in server.seen and str(saved[0]) in server.seen, tool
    assert marker not in server.seen, tool
    print(f"{tool}: {len(raw)} bytes saved, preview + path delivered, original tail absent")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        for name in ("Read", "Bash"):
            check(name, Path(folder) / name)
