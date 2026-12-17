"""Local widget server. POST /feedback stores a new note for later triage."""

import base64
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from specgap.feedback_store import ingest_mapping, save_feedback
from specgap.models import AppConfig
from specgap.registry import RegistryError

STATIC = Path(__file__).resolve().parent / "static"
# shortcut: 8MB cap, raise it when screenshots need to be larger
MAX_BODY = 8 * 1024 * 1024


def detach_screenshot(raw: dict) -> tuple[dict, bytes | None, str]:
    """Pull a data-URL image off the payload. Other screenshot values stay put."""
    payload = dict(raw)
    value = payload.get("screenshot")
    if not isinstance(value, str) or not value.startswith("data:"):
        return payload, None, "png"
    header, sep, encoded = value.partition(",")
    kind = header.split(";", 1)[0].removeprefix("data:")
    if sep != "," or not kind.startswith("image/") or "base64" not in header:
        raise ValueError("screenshot must be a base64 image data URL")
    ext = {"image/jpeg": "jpg", "image/webp": "webp"}.get(kind, "png")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ValueError("screenshot data URL is not valid base64") from exc
    if not data:
        raise ValueError("screenshot is empty")
    payload["screenshot"] = None
    return payload, data, ext


def write_screenshot(feedback_dir: Path, feedback_id: str, data: bytes, ext: str) -> str:
    folder = feedback_dir / "screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{feedback_id}.{ext}"
    path.write_bytes(data)
    return str(path.resolve())


def make_server(
    host: str,
    port: int,
    specs_dir: Path,
    feedback_dir: Path,
    config: AppConfig,
) -> ThreadingHTTPServer:
    # Triage is a separate command. The CLI still passes these.
    del specs_dir, config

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
                raw, image, ext = detach_screenshot(raw)
                item = ingest_mapping(feedback_dir, raw)
                if image is not None:
                    item.screenshot = write_screenshot(feedback_dir, item.feedback_id, image, ext)
                    save_feedback(feedback_dir, item)
            except (ValueError, json.JSONDecodeError, OSError, RegistryError) as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(200, {"ok": True, "feedback_id": item.feedback_id})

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
