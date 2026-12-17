import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from specgap.check import check_linked_specs
from specgap.feedback_store import ingest_feedback, ingest_jsonl, load_feedback
from specgap.registry import deposit_spec
from specgap.models import Spec


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    specs = tmp_path / "specs"
    specs.mkdir()
    deposit_spec(
        specs,
        Spec.model_validate(
            {
                "spec_id": "FEAT-1",
                "agent": "design-agent",
                "feature": "Export",
                "intent": "Download a CSV.",
                "acceptance_criteria": ["Export button is visible"],
                "non_goals": ["PDF export"],
                "pages": ["/events"],
                "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
                "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
            }
        ),
    )
    source = tmp_path / "src"
    source.mkdir()
    (source / "app.py").write_text("print('ok')\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")
    return tmp_path


def test_ingest_json_and_jsonl(tmp_path: Path):
    item = ingest_feedback(
        tmp_path,
        description="the export button is grayed out",
        page_url="https://app.example.com/events",
        viewport="1440x900",
        persona="qa",
    )
    assert item.status == "new"
    assert load_feedback(tmp_path)[0].feedback_id == item.feedback_id
    with pytest.raises(ValueError, match="already exists"):
        ingest_feedback(tmp_path, description="again", feedback_id=item.feedback_id)

    jsonl = tmp_path / "batch.jsonl"
    jsonl.write_text(
        json.dumps({"description": "one", "feedback_id": "FB-one"})
        + "\n"
        + json.dumps({"description": "two", "feedback_id": "FB-two"})
        + "\n"
    )
    ingested = ingest_jsonl(tmp_path, jsonl)
    assert [entry.feedback_id for entry in ingested] == ["FB-one", "FB-two"]


def test_check_requires_a_spec_link(tmp_path: Path):
    root = _repo(tmp_path)
    app = root / "src" / "app.py"
    app.write_text("print('changed')\n")
    errors = check_linked_specs(root, base=None, code_paths=[], spec_ids={"FEAT-1"})
    assert errors and "without a linked spec" in errors[0]

    app.write_text("print('changed')  # Spec-Id: FEAT-1\n")
    assert check_linked_specs(root, base=None, code_paths=[], spec_ids={"FEAT-1"}) == []

    app.write_text("print('changed')  # Spec-Id: FEAT-missing\n")
    missing = check_linked_specs(root, base=None, code_paths=[], spec_ids={"FEAT-1"})
    assert missing and "FEAT-missing" in missing[0]

    app.write_text("print('changed')\n")
    (root / "specs" / "FEAT-2.yaml").write_text("spec_id: FEAT-2\n")
    assert check_linked_specs(root, base=None, code_paths=[], spec_ids={"FEAT-1"}) == []


def test_check_ignores_docs_and_limits_code_paths(tmp_path: Path):
    root = _repo(tmp_path)
    (root / "README.md").write_text("docs only\n")
    assert check_linked_specs(root, base=None, code_paths=[], spec_ids={"FEAT-1"}) == []

    (root / "src" / "app.py").write_text("print('changed')\n")
    assert (
        check_linked_specs(root, base=None, code_paths=["other"], spec_ids={"FEAT-1"}) == []
    )
