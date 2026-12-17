from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from specgap.models import Spec
from specgap.registry import RegistryError, active_specs, deposit_spec, load_specs, validate_registry

ROOT = Path(__file__).resolve().parents[1]


def _spec(spec_id: str = "FEAT-1", **overrides) -> Spec:
    data = {
        "spec_id": spec_id,
        "agent": "design-agent",
        "feature": "Export",
        "intent": "Download a CSV.",
        "acceptance_criteria": ["Export button is visible"],
        "non_goals": ["PDF export"],
        "pages": ["/events"],
        "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return Spec.model_validate(data)


def test_shipped_registry_is_valid():
    errors = validate_registry(ROOT / "specs")
    assert errors == []
    specs = load_specs(ROOT / "specs")
    assert {spec.spec_id for spec in active_specs(specs)} == {
        "FEAT-0043",
        "FEAT-0044",
        "FEAT-0050",
    }


def test_missing_field_is_reported(tmp_path: Path):
    (tmp_path / "FEAT-1.yaml").write_text("spec_id: FEAT-1\nfeature: Export\n")
    errors = validate_registry(tmp_path)
    assert any("FEAT-1.yaml" in error for error in errors)


def test_deposit_is_immutable_and_amendments_are_new_ids(tmp_path: Path):
    original = _spec()
    deposit_spec(tmp_path, original)
    with pytest.raises(RegistryError, match="already deposited"):
        deposit_spec(tmp_path, original)
    amendment = _spec(
        "FEAT-2",
        supersedes="FEAT-1",
        updated_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
        acceptance_criteria=["Export button is visible and labeled Export"],
    )
    deposit_spec(tmp_path, amendment)
    assert validate_registry(tmp_path) == []
    assert [spec.spec_id for spec in active_specs(load_specs(tmp_path))] == ["FEAT-2"]


def test_edited_spec_fails_validation(tmp_path: Path):
    deposit_spec(tmp_path, _spec())
    path = tmp_path / "FEAT-1.yaml"
    text = path.read_text().replace("Download a CSV.", "Download a secret CSV.")
    path.write_text(text)
    errors = validate_registry(tmp_path)
    assert any("changed after deposit" in error for error in errors)


def test_supersedes_must_name_a_deposited_spec(tmp_path: Path):
    with pytest.raises(RegistryError, match="not deposited"):
        deposit_spec(tmp_path, _spec(supersedes="FEAT-0"))


def test_cycle_is_rejected(tmp_path: Path):
    import hashlib
    import json

    deposit_spec(tmp_path, _spec("FEAT-1"))
    deposit_spec(tmp_path, _spec("FEAT-2", supersedes="FEAT-1"))
    first = tmp_path / "FEAT-1.yaml"
    edited = yaml.safe_load(first.read_text())
    edited["supersedes"] = "FEAT-2"
    first.write_text(yaml.safe_dump(edited, sort_keys=False))
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest["specs"]["FEAT-1"]["sha256"] = hashlib.sha256(first.read_bytes()).hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    errors = validate_registry(tmp_path)
    assert any("cycle" in error for error in errors)
