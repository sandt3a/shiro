"""Archive text tool results and optionally substitute a task-specific note."""

import http.client
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

THRESHOLD = 2048


def generate(text, start, tool):
    url = urlsplit(os.environ["SHIRO_NOTE_URL"])
    if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port:
        raise ValueError("Expected a loopback note service")
    body = json.dumps({"goal": os.environ["SHIRO_NOTE_GOAL"], "tool": tool,
                       "text": text, "start_line": start}, ensure_ascii=False).encode()
    timeout = float(os.getenv("SHIRO_NOTE_TIMEOUT", "45"))
    conn = http.client.HTTPConnection("127.0.0.1", url.port, timeout=timeout)
    try:
        target = url.path or "/"
        if url.query:
            target += "?" + url.query
        conn.request("POST", target, body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Note service unavailable")
        data = json.loads(response.read(65536))
    finally:
        conn.close()
    note = data.get("note") if isinstance(data, dict) else None
    if not isinstance(note, str) or not note.strip():
        raise ValueError("Missing note")
    return note.strip()


def fallback(text, start):
    lines = text.split("\n")
    end = len(lines) - 1
    indexes = sorted({0, min(end, 1), end // 2, max(0, end - 1), end})
    excerpts = []
    for i in indexes:
        line = lines[i].rstrip("\r")
        if len(line) > 140:
            line = line[:90] + " … " + line[-45:]
        excerpts.append(f"L{start + i}  {line}")
    return ("## Observation\nPreview only (note service unavailable).\n"
            "## Relevance\nNot assessed.\n## Evidence\n" + "\n".join(excerpts)
            + "\n## Omitted\nUnsampled lines and middle portions of long lines.")


def write_note(raw, text, start, tool):
    saved = raw.with_suffix(".note.md")
    try:
        note = generate(text, start, tool)
    except (KeyError, ValueError, OSError, http.client.HTTPException):
        if saved.exists():
            raise SystemExit("Note generation failed. Previous note retained.")
        note = fallback(text, start)
    header = (f"<!-- {tool} {start} -->\n"
              f"Raw: {raw} ({raw.stat().st_size} bytes). Source L{start} = raw L1. "
              "Use Read with offset and limit for exact text.\n\n")
    with tempfile.NamedTemporaryFile(dir=raw.parent, mode="w", encoding="utf-8", delete=False) as f:
        f.write(header + note + "\n")
    Path(f.name).replace(saved)
    return header + note


def renote(root, raw):
    if raw.parent.parent != root or raw.suffix != ".raw":
        raise ValueError("Expected an archived raw file in the configured hook directory")
    header = raw.with_suffix(".note.md").read_text(encoding="utf-8").splitlines()[0]
    match = re.fullmatch(r"<!-- (Read|Bash) ([0-9]+) -->", header)
    if not match:
        raise ValueError("Missing note source metadata")
    print(write_note(raw, raw.read_bytes().decode(), int(match[2]), match[1]))


def main():
    root = Path(os.environ["SHIRO_HOOK_DIR"]).resolve()
    if len(sys.argv) == 3 and sys.argv[1] == "--renote":
        return renote(root, Path(sys.argv[2]).resolve())
    event = json.load(sys.stdin)
    if event.get("hook_event_name") != "PostToolUse":
        return
    tool, result = event["tool_name"], event.get("tool_response")
    if not isinstance(result, dict):
        return
    notes = os.getenv("SHIRO_HOOK_MODE") == "note"
    start = 1
    if tool == "Read" and result.get("type") == "text":
        file = result["file"]
        source = file.get("filePath") or event.get("tool_input", {}).get("file_path")
        if notes and source:
            path = (Path(event.get("cwd", ".")) / source).resolve()
            if path.is_relative_to(root) and path.name.endswith((".raw", ".note.md")):
                return
        text = file["content"]
        start = file.get("startLine") or event.get("tool_input", {}).get("offset") or 1
    elif tool == "Bash" and not result.get("isImage") and not result.get("stderr"):
        text = result.get("stdout")
    else:
        return
    if not isinstance(text, str):
        return
    session, call = event["session_id"], event["tool_use_id"]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in (session, call)):
        return
    folder = root / session
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (call + (".raw" if notes else ".txt"))
    with path.open("xb") as stream:
        size = stream.write(text.encode())
    if size <= THRESHOLD:
        return
    if notes:
        preview = write_note(path, text, start, tool)
    else:
        preview = text[:160] + f"\n[shiro saved {size} bytes to {path}]"
    if tool == "Read":
        replacement = {**result, "file": {**result["file"], "content": preview,
                                          "numLines": len(preview.splitlines())}}
    else:
        replacement = {**result, "stdout": preview}
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                             "updatedToolOutput": replacement}}))


if __name__ == "__main__":
    main()
