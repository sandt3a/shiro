"""Exercise one offline run with a deterministic, in-process model stand-in."""

import http.client
import json
import os
import re
import sys
from unittest.mock import patch

from shiro.__main__ import main


def reply(method, path, body, headers):
    assert (method, path) == ("POST", "/v1/chat/completions")
    payload = json.loads(body)
    assert 0 < payload["max_tokens"] <= 512
    context = json.loads(payload["messages"][1]["content"])
    assert set(context) == {"goal", "reports", "remaining", "notes", "result"}
    result = context["result"]
    first = result["segments"][0]
    notes = {}
    if result["op"] == "preview":
        assert result["omitted"] and "0047" not in str(result)
        action = {"op": "search", "id": result["id"], "text": "label=Lotus"}
    elif result["op"] == "search":
        assert "label=Lotus" in first["text"]
        notes["observed"] = [f"r1:L{first['line']} Lotus"]
        action = {"op": "read", "id": result["id"], "line": first["line"] + 1, "count": 1}
    else:
        assert result["op"] == "read" and context["notes"]["observed"]
        answer = re.search(r"count=(\d+)", first["text"])[1]
        notes["observed"] = [f"r1:L{first['line']} count={answer}"]
        action = {"op": "submit", "answer": answer}
    message = json.dumps({"notes": notes, "action": action})
    return json.dumps({"choices": [{"message": {"content": message}}],
                       "usage": {"total_tokens": 100}}).encode()


if __name__ == "__main__":
    config = {"SHIRO_MODEL": "mock", "SHIRO_BASE_URL": "http://mock.invalid/v1", "SHIRO_API_KEY": ""}
    with patch.dict(os.environ, config), patch.object(http.client, "HTTPConnection") as client:
        connection = client.return_value
        response = connection.getresponse.return_value
        response.status = 200

        def respond(*args, **kwargs):
            response.read.return_value = reply(*args, **kwargs)

        connection.request.side_effect = respond
        with patch.object(sys, "argv", ["shiro", "run", "examples/lotus"]):
            sys.exit(main())
