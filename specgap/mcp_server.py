"""Minimal stdio MCP server so an agent graph can deposit, read, and triage specs."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from specgap.config import load_app_config, resolve_path
from specgap.embedder import make_embedder
from specgap.feedback_store import load_feedback, open_feedback, save_feedback
from specgap.matcher import Matcher
from specgap.models import Feedback, Spec
from specgap.registry import deposit_spec, load_specs

_LINE_SCHEMA = {
    "oneOf": [
        {"type": "string"},
        {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "pages": {"type": "array", "items": {"type": "string"}},
            },
        },
    ]
}

_TOOLS = [
    {
        "name": "list_open_feedback",
        "description": "List feedback items whose status is new.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "classify_feedback",
        "description": (
            "Classify one stored feedback item by id, or classify an ad-hoc description "
            "without storing it. Pass feedback_id or description, not both."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "feedback_id": {"type": "string"},
                "description": {"type": "string"},
                "page_url": {"type": "string"},
                "viewport": {"type": "string"},
                "persona": {"type": "string"},
                "screenshot": {"type": "string"},
                "context": {
                    "type": "string",
                    "description": "Extra text embedded with the description. Does not select specs.",
                },
                "source": {"type": "string", "enum": ["human", "agent"]},
                "agent_id": {"type": "string"},
                "probe_type": {"type": "string"},
                "confidence": {
                    "type": "number",
                    "description": "Probe certainty from 0 to 1. Does not affect classification.",
                },
            },
        },
    },
    {
        "name": "triage",
        "description": "Classify every open feedback item and store the handoff on each item.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_spec",
        "description": "Return one deposited spec by id, including specs that have been superseded.",
        "inputSchema": {
            "type": "object",
            "properties": {"spec_id": {"type": "string"}},
            "required": ["spec_id"],
        },
    },
    {
        "name": "deposit_spec",
        "description": "Deposit a new immutable spec. Refuses an id that already exists.",
        "inputSchema": {
            "type": "object",
            "required": [
                "spec_id",
                "agent",
                "feature",
                "intent",
                "acceptance_criteria",
                "non_goals",
                "pages",
                "created_at",
                "updated_at",
            ],
            "properties": {
                "spec_id": {"type": "string"},
                "agent": {"type": "string"},
                "feature": {"type": "string"},
                "intent": {"type": "string"},
                "acceptance_criteria": {"type": "array", "items": _LINE_SCHEMA},
                "non_goals": {"type": "array", "items": _LINE_SCHEMA},
                "source_files": {"type": "array", "items": {"type": "string"}},
                "pages": {"type": "array", "items": {"type": "string"}},
                "implemented": {"type": "boolean"},
                "created_at": {"type": "string"},
                "updated_at": {"type": "string"},
                "supersedes": {"type": "string"},
            },
        },
    },
]


class McpServer:
    def __init__(self, start: Path, specs_dir: Path | None = None, feedback_dir: Path | None = None) -> None:
        cfg, base = load_app_config(start)
        self.cfg = cfg
        self.specs_dir = specs_dir or resolve_path(base, cfg.registry.path)
        self.feedback_dir = feedback_dir or resolve_path(base, cfg.feedback.path)
        self._embedder = None

    def call(self, name: str, arguments: dict) -> object:
        if name == "list_open_feedback":
            return [item.model_dump(mode="json") for item in open_feedback(self.feedback_dir)]
        if name == "get_spec":
            return self._get_spec(arguments["spec_id"])
        if name == "deposit_spec":
            spec = Spec.model_validate(arguments)
            path = deposit_spec(self.specs_dir, spec)
            return {"spec_id": spec.spec_id, "file": str(path)}
        if name == "classify_feedback":
            return self._classify_one(arguments).model_dump(mode="json")
        if name == "triage":
            return [handoff.model_dump(mode="json") for handoff in self._triage_open()]
        raise ValueError(f"unknown tool {name}")

    def _get_spec(self, spec_id: str) -> dict:
        for spec in load_specs(self.specs_dir):
            if spec.spec_id == spec_id:
                return spec.model_dump(mode="json")
        raise ValueError(f"unknown spec {spec_id}")

    def _embedder_get(self):
        if self._embedder is None:
            embedding = self.cfg.embedding
            self._embedder = make_embedder(
                embedding.provider, embedding.model, embedding.dimensions
            )
        return self._embedder

    def _matcher(self) -> Matcher:
        return Matcher(
            load_specs(self.specs_dir),
            self._embedder_get(),
            threshold=self.cfg.threshold,
            review_band=self.cfg.review_band,
            ambiguity_margin=self.cfg.ambiguity_margin,
        )

    def _classify_one(self, arguments: dict):
        feedback_id = arguments.get("feedback_id")
        description = arguments.get("description")
        if bool(feedback_id) == bool(description):
            raise ValueError("pass feedback_id or description, not both")
        if feedback_id:
            item = next(
                (found for found in load_feedback(self.feedback_dir) if found.feedback_id == feedback_id),
                None,
            )
            if item is None:
                raise ValueError(f"unknown feedback {feedback_id}")
            handoff = self._matcher().classify(item)
            item.status = "triaged"
            item.handoff = handoff
            save_feedback(self.feedback_dir, item)
            return handoff
        item = Feedback(
            feedback_id="adhoc",
            description=description,
            page_url=arguments.get("page_url"),
            viewport=arguments.get("viewport"),
            persona=arguments.get("persona"),
            screenshot=arguments.get("screenshot"),
            context=arguments.get("context"),
            source=arguments.get("source") or "human",
            agent_id=arguments.get("agent_id"),
            probe_type=arguments.get("probe_type"),
            confidence=arguments.get("confidence"),
            timestamp=datetime.now(timezone.utc),
        )
        return self._matcher().classify(item)

    def _triage_open(self):
        items = open_feedback(self.feedback_dir)
        handoffs = self._matcher().classify_many(items)
        for item, handoff in zip(items, handoffs):
            item.status = "triaged"
            item.handoff = handoff
            save_feedback(self.feedback_dir, item)
        return handoffs


def run_stdio(start: Path, specs_dir: Path | None = None, feedback_dir: Path | None = None) -> None:
    server = McpServer(start, specs_dir, feedback_dir)
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        message = _read_message(stdin)
        if message is None:
            return
        response = _dispatch(server, message)
        if response is not None:
            _write_message(stdout, response)


def _dispatch(server: McpServer, message: dict) -> dict | None:
    method = message.get("method")
    msg_id = message.get("id")
    if msg_id is None:
        return None
    if method == "initialize":
        params = message.get("params") or {}
        return _result(
            msg_id,
            {
                "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "specgap", "version": "0.1.0"},
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": _TOOLS})
    if method == "tools/call":
        params = message.get("params") or {}
        try:
            payload = server.call(params.get("name", ""), params.get("arguments") or {})
            text = json.dumps(payload, indent=2)
            return _result(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as exc:  # tool errors stay on the MCP result
            return _result(
                msg_id,
                {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            )
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _read_message(stream) -> dict | None:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("utf-8")
        if ":" not in decoded:
            continue
        key, value = decoded.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    length = int(headers.get("content-length", "0"))
    if length <= 0:
        return None
    body = stream.read(length)
    if len(body) < length:
        return None
    return json.loads(body)


def _write_message(stream, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    stream.flush()
