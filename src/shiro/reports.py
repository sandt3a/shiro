import re
from bisect import bisect_right
from pathlib import Path

LIMIT = 2048


class Report:
    def __init__(self, rid: str, path: Path, artifacts: Path | None = None):
        self.id = rid
        self.data = path.read_bytes()
        self.data.decode("utf-8")
        if artifacts is not None:
            (artifacts / f"{rid}.txt").write_bytes(self.data)
        self.starts = [0] if self.data else []
        self.starts.extend(m.end() for m in re.finditer(rb"\r\n|\r|\n", self.data)
                           if m.end() < len(self.data))
        self.info = {"id": rid, "name": path.name, "bytes": len(self.data),
                     "lines": len(self.starts)}

    def _position(self, index: int) -> dict | None:
        if index >= len(self.data):
            return None
        line = bisect_right(self.starts, index)
        return {"line": line, "offset": index - self.starts[line - 1]}

    def _boundary(self, index: int, direction: int) -> int:
        while index < len(self.data) and self.data[index] & 0xC0 == 0x80:
            index += direction
        return index

    def _segment(self, start: int, end: int) -> dict:
        return {**self._position(start), "text": self.data[start:end].decode("utf-8")}

    def _end(self, line: int) -> int:
        return self.starts[line] if line < len(self.starts) else len(self.data)

    def preview(self) -> dict:
        size = len(self.data)
        result = {"op": "preview", "id": self.id, "next": None, "truncated": size > LIMIT}
        if size <= LIMIT:
            result["segments"] = [self._segment(0, size)] if size else []
        else:
            left = self._boundary(LIMIT // 2, -1)
            right = self._boundary(size - LIMIT // 2, 1)
            result["segments"] = [self._segment(0, left), self._segment(right, size)]
            result["next"] = self._position(left)
            result["omitted"] = {"start": result["next"], "end": self._position(right)}
        return result

    def read(self, line: int, count: int, offset: int = 0) -> dict:
        if not 1 <= line <= len(self.starts) or not 1 <= count <= 40:
            raise ValueError("Invalid line or count")
        start = self.starts[line - 1] + offset
        if offset < 0 or start >= self._end(line) or self._boundary(start, -1) != start:
            raise ValueError("Invalid UTF-8 byte offset")
        end = self._boundary(min(start + LIMIT, self._end(line + count - 1)), -1)
        return {"op": "read", "id": self.id, "segments": [self._segment(start, end)],
                "next": self._position(end), "truncated": end < len(self.data)}

    def search(self, text: str) -> dict:
        if not text or "\n" in text or "\r" in text:
            raise ValueError("Search requires a nonempty, single-line literal")
        needle = text.encode()
        matches = []
        for line, start in enumerate(self.starts, 1):
            end = self._end(line)
            index = self.data.find(needle, start, end)
            if index >= 0:
                matches.append((start, end, index))
                if len(matches) == 6:
                    break

        more = len(matches) > 5
        segments = []
        cursor = None
        remaining = LIMIT
        for i, (start, end, hit) in enumerate(matches[:5]):
            width = remaining // (min(5, len(matches)) - i)
            # Preserve the hit even when the beginning of the line is far away.
            left = max(start, min(hit - max(0, width - len(needle)) // 2, end - width))
            left = self._boundary(left, 1)
            right = self._boundary(min(end, left + width), -1)
            part = self._segment(left, right)
            part["truncated"] = left > start or right < end
            segments.append(part)
            remaining -= right - left
            if cursor is None and right < end:
                cursor = self._position(right)
        if more and cursor is None:
            cursor = self._position(matches[5][0])
        return {"op": "search", "id": self.id, "segments": segments, "more": more,
                "truncated": more or any(s["truncated"] for s in segments), "next": cursor}


def serve(directory: Path):
    import json
    import sys

    reports = {}
    for line in sys.stdin:
        try:
            action = json.loads(line)
            rid = action["id"]
            if not re.fullmatch(r"r[1-9][0-9]*", rid):
                raise ValueError("Unknown report ID")
            if rid not in reports:
                reports[rid] = Report(rid, directory / f"{rid}.txt")
            report = reports[rid]
            match action["op"]:
                case "preview":
                    result = report.preview()
                case "read":
                    result = report.read(action["line"], action["count"], action.get("offset", 0))
                case "search":
                    result = report.search(action["text"])
                case _:
                    raise ValueError("Unknown report operation")
        except (ValueError, KeyError, TypeError, OSError) as exc:
            result = {"error": str(exc)}
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    serve(Path("/reports"))
