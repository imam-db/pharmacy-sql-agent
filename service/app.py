"""The HTTP side of the demo service: two routes, for one trusted caller.

    POST /ask     {"question": "..."}  ->  text/event-stream of step / answer / error / usage
    GET  /health                       ->  {"ok": true}

The caller is the front door, not a browser (docs/specs/live-demo.md §4). It proves itself
with a shared secret; who may ask and how often is decided there. This server only protects
one request: body size, question length, token budget, deadline, and how many run at once.

Standard library only (ADR 0005).
"""

from __future__ import annotations

import hmac
import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from agent.llm import LLMClient
from service.core import Settings, ask, error_event

SECRET_HEADER = "X-Demo-Secret"
MAX_BODY_BYTES = 4096
SOCKET_TIMEOUT = 15.0  # seconds to read a request; the response may take longer


def make_server(
    address: tuple[str, int],
    *,
    client: LLMClient,
    settings: Settings,
    shared_secret: str | None,
    max_concurrent: int = 2,
    log: Callable[[str], None] = lambda line: print(line, flush=True),
) -> ThreadingHTTPServer:
    """A server ready to `serve_forever()`. `shared_secret=None` is for local use only."""
    slots = threading.BoundedSemaphore(max_concurrent)

    class Handler(BaseHTTPRequestHandler):
        server_version = "pharmacy-sql-agent-demo"
        sys_version = ""
        protocol_version = "HTTP/1.1"
        timeout = SOCKET_TIMEOUT

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class's name
            pass  # the default line includes the path; `_done` below logs what is wanted

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def do_GET(self) -> None:  # noqa: N802 - the base class's name
            if self.path == "/health":
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/ask":
                return self._json(404, {"error": "not_found"})
            if shared_secret is not None:
                given = self.headers.get(SECRET_HEADER, "")
                if not hmac.compare_digest(given.encode(), shared_secret.encode()):
                    return self._json(403, {"error": "forbidden"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._json(411, {"error": "length_required"})
            if not 0 < length <= MAX_BODY_BYTES:
                return self._json(413, {"error": "too_large"})
            try:
                question = json.loads(self.rfile.read(length))["question"]
            except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                return self._json(400, {"error": "bad_request"})
            if not slots.acquire(blocking=False):
                return self._json(429, {"error": "busy"})
            try:
                self._stream(question)
            finally:
                slots.release()

        def _stream(self, question: object) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            gone = False

            def emit(event: str, data: dict[str, Any]) -> None:
                nonlocal gone
                if gone:
                    return  # the caller left; the run finishes, nothing more is written
                try:
                    self.wfile.write(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                except OSError:
                    gone = True

            try:
                run = ask(question, client=client, settings=settings, emit=emit)
            except Exception:  # noqa: BLE001 - `ask` should not raise; if it does, say nothing specific
                emit("error", error_event("internal"))
                run = None
            # Counts only: no question text, no address (spec §6).
            if run is None:
                log("ask refused_or_failed")
            else:
                log(
                    f"ask stop={run.stop_reason} tool_calls={run.tool_calls} "
                    f"tokens={run.usage.total_tokens} seconds={run.seconds:.1f}"
                )

    return ThreadingHTTPServer(address, Handler)
