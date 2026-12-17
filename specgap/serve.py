"""Local widget server. POST /feedback stores the item and returns a handoff."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from specgap.embedder import make_embedder
from specgap.feedback_store import ingest_mapping, save_feedback
from specgap.matcher import Matcher
from specgap.models import AppConfig
from specgap.registry import RegistryError, load_specs

STATIC = Path(__file__).resolve().parent / "static"
# shortcut: 8MB cap, raise it when screenshots need to be larger
MAX_BODY = 8 * 1024 * 1024


def make_server(
    host: str,
    port: int,
    specs_dir: Path,
    feedback_dir: Path,
    config: AppConfig,
) -> ThreadingHTTPServer:
    embedder = None
    lock = threading.Lock()

    def get_embedder():
        nonlocal embedder
        with lock:
            if embedder is None:
                embedder = make_embedder(
                    config.embedding.provider,
                    config.embedding.model,
                    config.embedding.dimensions,
                )
            return embedder

    class Handler(BaseHTTPRequestHandler):
        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            route = self.path.split("?", 1)[0]
            if route in {"/", "/index.html"}:
                self._bytes((STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif route == "/widget.js":
                self._bytes((STATIC / "widget.js").read_bytes(), "text/javascript; charset=utf-8")
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            route = self.path.split("?", 1)[0]
            if route != "/feedback":
                self._json(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_BODY:
                self._json(413, {"error": "body too large"})
                return
            try:
                raw = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(raw, dict):
                    raise ValueError("body must be a JSON object")
                item = ingest_mapping(feedback_dir, raw)
                matcher = Matcher(
                    load_specs(specs_dir),
                    get_embedder(),
                    threshold=config.threshold,
                    review_band=config.review_band,
                    ambiguity_margin=config.ambiguity_margin,
                )
                handoff = matcher.classify(item)
            except (ValueError, json.JSONDecodeError, OSError, RegistryError) as exc:
                self._json(400, {"error": str(exc)})
                return
            item.status = "triaged"
            item.handoff = handoff
            save_feedback(feedback_dir, item)
            self._json(
                200,
                {
                    "feedback_id": item.feedback_id,
                    "handoff": handoff.model_dump(mode="json"),
                },
            )

        def _bytes(self, payload: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _json(self, status: int, payload: dict) -> None:
            self._bytes(json.dumps(payload).encode(), "application/json", status)

        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def log_message(self, fmt: str, *args) -> None:
            print(f"{self.address_string()} {fmt % args}", file=sys.stderr)

    return ThreadingHTTPServer((host, port), Handler)
