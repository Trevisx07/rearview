"""A local stand-in for the model API that plays a fixed list of tool calls.

It lets tests run the real Claude Code without a model, a login or any cost.
"""

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

ToolCall = tuple[str, dict[str, Any]]


@dataclass
class FakeApi:
    """requests holds the body of every model request, to see what Claude Code sent."""

    url: str = ""
    requests: list[dict[str, Any]] = field(default_factory=list)

    @property
    def sent_text(self) -> str:
        return json.dumps(self.requests)


@contextmanager
def fake_api(script: Sequence[ToolCall], answer: str = "Synthetic answer.") -> Iterator[FakeApi]:
    api = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_arguments: Any) -> None:
            pass

        def do_GET(self) -> None:
            self._reply(404, "application/json", b"{}")

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            if "count_tokens" in self.path:
                self._reply(200, "application/json", b'{"input_tokens": 10}')
            elif "/messages" not in self.path:
                self._reply(404, "application/json", b"{}")
            else:
                api.requests.append(body)
                events = _events(body, script, answer, len(api.requests))
                data = "".join(
                    f"event: {kind}\ndata: {json.dumps({'type': kind, **value})}\n\n"
                    for kind, value in events
                )
                self._reply(200, "text/event-stream", data.encode())

        def _reply(self, status: int, content_type: str, data: bytes) -> None:
            self.send_response(status)
            self.send_header("content-type", content_type)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    api.url = f"http://127.0.0.1:{server.server_port}"
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield api
    finally:
        server.shutdown()
        server.server_close()


def _events(
    body: dict[str, Any], script: Sequence[ToolCall], answer: str, number: int
) -> list[tuple[str, dict[str, Any]]]:
    done = json.dumps(body["messages"]).count('"tool_result"')
    block: dict[str, Any]
    if body.get("tools") and done < len(script):
        name, tool_input = script[done]
        block = {"type": "tool_use", "id": f"toolu_{number:04}", "name": name, "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(tool_input)}
        stop = "tool_use"
    else:
        block = {"type": "text", "text": ""}
        delta = {"type": "text_delta", "text": answer}
        stop = "end_turn"
    message = {
        "id": f"msg_{number}",
        "type": "message",
        "role": "assistant",
        "model": body.get("model", "fake"),
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 1},
    }
    return [
        ("message_start", {"message": message}),
        ("content_block_start", {"index": 0, "content_block": block}),
        ("content_block_delta", {"index": 0, "delta": delta}),
        ("content_block_stop", {"index": 0}),
        (
            "message_delta",
            {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}},
        ),
        ("message_stop", {}),
    ]
