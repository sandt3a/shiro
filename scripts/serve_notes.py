"""Opt-in local note service for a single trusted Claude Code session."""

import http.client
import json
import secrets
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

from shiro.flash import FlashBudget, MICROS
from shiro.model import Model
from shiro.notes import note_request


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != route:
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 2_000_000:
                raise ValueError
            payload = note_request(json.loads(self.rfile.read(size)))
        except (TypeError, ValueError, KeyError, AttributeError):
            self.send_error(400)
            return
        if not budget.can_request(payload["max_tokens"]):
            self.send_error(429)
            return
        try:
            note, total = model._post(json.dumps(payload).encode(), timeout=40)
            if total is None:
                raise ValueError("Missing usage")
            budget.charge(model.usage, total)
        except (ValueError, TypeError, AttributeError, OSError, http.client.HTTPException):
            budget.spent = budget.limit
            self.send_error(502)
            return
        print(f"tokens={total} cumulative_upper_yuan={budget.spent / MICROS:.6f}", flush=True)
        body = json.dumps({"note": note}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    model = Model(flash=True)
    budget = FlashBudget(Decimal("4"))
    route = "/" + secrets.token_hex(24)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        print(f"export SHIRO_NOTE_URL=http://127.0.0.1:{server.server_port}{route}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
