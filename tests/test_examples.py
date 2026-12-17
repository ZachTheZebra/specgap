import json
import shutil
import subprocess
import sys
from pathlib import Path

from specgap.embedder import make_embedder
from specgap.feedback_store import load_feedback
from specgap.matcher import Matcher
from specgap.models import AppConfig
from specgap.registry import load_specs

ROOT = Path(__file__).resolve().parents[1]

# Labels the shipped corpus must produce with BAAI/bge-small-en-v1.5.
EXPECTED = {
    "FB-export-grayed": ("specified", "FEAT-0044", "Export button is visible"),
    "FB-pdf-export": ("out_of_scope", "FEAT-0044", "PDF"),
    "FB-columns": ("unspecified", None, None),
    "FB-filters-confusing": ("needs_review", None, None),
    "FB-status-closed": ("specified", "FEAT-0043", "Closed"),
    "FB-notifications": ("specified", "FEAT-0050", "email notifications"),
    "FB-filename": ("specified", "FEAT-0044", "ISO timestamp"),
    "FB-email-schedule": ("out_of_scope", "FEAT-0044", "email"),
    "FB-agent-export": ("specified", "FEAT-0044", "Export button is visible"),
    "FB-agent-pdf": ("out_of_scope", "FEAT-0044", "PDF"),
}


def test_example_corpus_routes():
    config = AppConfig.model_validate(yaml_config())
    specs = load_specs(ROOT / "specs")
    items = load_feedback(ROOT / "feedback")
    matcher = Matcher(
        specs,
        make_embedder(config.embedding.provider, config.embedding.model, config.embedding.dimensions),
        threshold=config.threshold,
        review_band=config.review_band,
        ambiguity_margin=config.ambiguity_margin,
    )
    handoffs = {item.feedback_id: handoff for item, handoff in zip(items, matcher.classify_many(items))}
    problems: list[str] = []
    for feedback_id, (label, spec_id, snippet) in EXPECTED.items():
        handoff = handoffs[feedback_id]
        if handoff.classification != label:
            problems.append(
                f"{feedback_id}: {handoff.classification} score={handoff.score:.3f} "
                f"spec={handoff.winning_spec_id} text={handoff.winning_text!r}"
            )
            continue
        if spec_id and handoff.winning_spec_id != spec_id:
            problems.append(f"{feedback_id}: spec {handoff.winning_spec_id}")
        if snippet and snippet not in (handoff.winning_text or ""):
            problems.append(f"{feedback_id}: text {handoff.winning_text!r}")
        if label == "unspecified" and handoff.score >= config.threshold - config.review_band:
            problems.append(f"{feedback_id}: score {handoff.score:.3f} is inside the review band")
        if label == "needs_review" and not (
            config.threshold - config.review_band <= handoff.score < config.threshold
            or handoff.acceptance_score >= config.threshold
            and handoff.non_goal_score >= config.threshold
        ):
            problems.append(f"{feedback_id}: review score {handoff.score:.3f} is outside the band")
    gray = handoffs["FB-export-grayed"]
    if "FEAT-0042" in gray.considered_specs:
        problems.append("superseded FEAT-0042 was still considered")
    if handoffs["FB-notifications"].considered_specs != ["FEAT-0050"]:
        problems.append(f"settings page considered {handoffs['FB-notifications'].considered_specs}")
    assert not problems, "\n".join(problems)


def test_cli_triage_on_a_copy(tmp_path: Path):
    shutil.copytree(ROOT / "specs", tmp_path / "specs")
    shutil.copytree(ROOT / "feedback", tmp_path / "feedback")
    shutil.copy(ROOT / "specgap.yaml", tmp_path / "specgap.yaml")
    result = subprocess.run(
        [sys.executable, "-m", "specgap", "triage", "--open"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "classification: specified" in result.stdout
    assert "classification: out_of_scope" in result.stdout
    assert "classification: unspecified" in result.stdout
    assert "winning_spec: FEAT-0044" in result.stdout
    stored = json.loads((tmp_path / "feedback" / "FB-export-grayed.json").read_text())
    assert stored["status"] == "triaged"
    assert stored["handoff"]["classification"] == "specified"
    assert stored["handoff"]["routed_to"] == "coding-agent"
    again = subprocess.run(
        [sys.executable, "-m", "specgap", "triage"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert again.returncode == 0, again.stderr
    assert "no feedback to triage" in again.stdout


def yaml_config() -> dict:
    import yaml

    raw = yaml.safe_load((ROOT / "specgap.yaml").read_text())
    assert isinstance(raw, dict)
    return raw
