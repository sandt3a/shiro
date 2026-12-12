"""Run one read-only, disconnected report reader per case."""

import json
import os
import socket
import subprocess
from contextlib import suppress
from pathlib import Path
from time import monotonic
from uuid import uuid4


class OfflineReports:
    def __init__(self, artifacts: Path, image: str, deadline: float):
        if not image or image.startswith("-"):
            raise ValueError("Invalid Docker image")
        self.deadline = deadline
        self.name = f"shiro-{uuid4().hex}"
        reader = Path(__file__).with_name("reports.py").resolve()
        self.command = [
            "docker", "run", "-i", "--rm", "--name", self.name,
            "--pull", "never", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", f"{os.getuid() or 65534}:{os.getgid() or 65534}",
            "--mount", f"type=bind,src={artifacts.resolve()},dst=/reports,readonly",
            "--mount", f"type=bind,src={reader},dst=/reader.py,readonly",
            "--entrypoint", "python", image, "-I", "-B", "-S", "/reader.py",
        ]

    def _remaining(self) -> float:
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Report deadline exceeded")
        return remaining

    def __enter__(self):
        self._remaining()
        self.channel, child = socket.socketpair()
        with child:
            try:
                self.process = subprocess.Popen(self.command, stdin=child, stdout=child)
            except BaseException:
                self.channel.close()
                raise
        return self

    def request(self, action: dict) -> dict:
        self.channel.settimeout(self._remaining())
        self.channel.sendall(json.dumps(action).encode() + b"\n")
        response = bytearray()
        while not response.endswith(b"\n"):
            self.channel.settimeout(self._remaining())
            chunk = self.channel.recv(16384)
            if not chunk:
                raise ValueError("Docker report reader stopped. Check daemon, image and mounts.")
            response.extend(chunk)
            if len(response) > 65536:
                raise ValueError("Oversized reader response")
        result = json.loads(response)
        if "error" in result:
            raise ValueError(result["error"])
        return result

    def __exit__(self, *_):
        self.channel.close()
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, timeout=3)
            self.process.kill()
            self.process.wait()
