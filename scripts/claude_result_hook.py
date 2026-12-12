"""Opt-in Claude Code PostToolUse hook for Read and text-only Bash results."""

import json
import os
import re
import sys
from pathlib import Path


def main():
    event = json.load(sys.stdin)
    if event.get("hook_event_name") != "PostToolUse":
        return
    tool, result = event["tool_name"], event.get("tool_response")
    if not isinstance(result, dict):
        return
    if tool == "Read" and result.get("type") == "text":
        text = result["file"]["content"]
    elif tool == "Bash" and not result.get("isImage") and not result.get("stderr"):
        text = result.get("stdout")
    else:
        return
    if not isinstance(text, str):
        return
    session, call = event["session_id"], event["tool_use_id"]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in (session, call)):
        return
    root = Path(os.environ["SHIRO_HOOK_DIR"]).resolve()
    folder = root / session
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"{call}.txt"
    with path.open("xb") as stream:
        stream.write(text.encode())
    if path.stat().st_size <= 2048:
        return
    preview = text[:160] + f"\n[shiro saved {path.stat().st_size} bytes to {path}]"
    if tool == "Read":
        replacement = {**result, "file": {**result["file"], "content": preview,
                                          "numLines": len(preview.splitlines())}}
    else:
        replacement = {**result, "stdout": preview}
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                             "updatedToolOutput": replacement}}))


if __name__ == "__main__":
    main()
