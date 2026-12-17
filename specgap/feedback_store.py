"""One JSON file per feedback item under the feedback directory."""

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from specgap.models import Feedback


def new_feedback_id(now: datetime | None = None) -> str:
    moment = now or datetime.now(timezone.utc)
    return f"FB-{moment.strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:4]}"


def feedback_file(directory: Path, feedback_id: str) -> Path:
    return directory / f"{feedback_id}.json"


def save_feedback(directory: Path, item: Feedback) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = feedback_file(directory, item.feedback_id)
    path.write_text(item.model_dump_json(indent=2) + "\n")
    return path


def load_feedback(directory: Path) -> list[Feedback]:
    if not directory.is_dir():
        return []
    items: list[Feedback] = []
    for path in sorted(directory.glob("*.json")):
        try:
            items.append(Feedback.model_validate_json(path.read_text()))
        except ValidationError as exc:
            raise ValueError(f"{path.name} is not valid feedback: {exc}") from exc
    return items


def open_feedback(directory: Path) -> list[Feedback]:
    return [item for item in load_feedback(directory) if item.status == "new"]


def ingest_feedback(
    directory: Path,
    *,
    description: str,
    screenshot: str | None = None,
    page_url: str | None = None,
    viewport: str | None = None,
    persona: str | None = None,
    context: str | None = None,
    source: str = "human",
    agent_id: str | None = None,
    probe_type: str | None = None,
    confidence: float | None = None,
    feedback_id: str | None = None,
    timestamp: datetime | None = None,
    status: str = "new",
) -> Feedback:
    item = Feedback(
        feedback_id=feedback_id or new_feedback_id(),
        description=description,
        screenshot=screenshot,
        page_url=page_url,
        viewport=viewport,
        persona=persona,
        context=context,
        source=source,  # type: ignore[arg-type]
        agent_id=agent_id,
        probe_type=probe_type,
        confidence=confidence,
        timestamp=timestamp or datetime.now(timezone.utc),
        status=status,  # type: ignore[arg-type]
    )
    if feedback_file(directory, item.feedback_id).exists():
        raise ValueError(f"{item.feedback_id} already exists")
    save_feedback(directory, item)
    return item


def ingest_mapping(directory: Path, raw: dict) -> Feedback:
    payload = dict(raw)
    payload.setdefault("feedback_id", new_feedback_id())
    payload.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    payload.setdefault("status", "new")
    try:
        item = Feedback.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"invalid feedback: {exc}") from exc
    if feedback_file(directory, item.feedback_id).exists():
        raise ValueError(f"{item.feedback_id} already exists")
    save_feedback(directory, item)
    return item


def ingest_jsonl(directory: Path, path: Path) -> list[Feedback]:
    items: list[Feedback] = []
    for line_number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{line_number} is not JSON") from exc
        if not isinstance(raw, dict):
            raise ValueError(f"{path.name}:{line_number} must be an object")
        items.append(ingest_mapping(directory, raw))
    return items
