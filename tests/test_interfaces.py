import json
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from specgap.mcp_server import _read_message, _write_message
from specgap.serve import make_server
from specgap.models import AppConfig

ROOT = Path(__file__).resolve().parents[1]


def _message(proc, payload: dict) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    _write_message(proc.stdin, payload)
    message = _read_message(proc.stdout)
    assert message is not None
    return message


def test_mcp_lists_and_deposits(tmp_path: Path):
    (tmp_path / "specgap.yaml").write_text(
        "registry:\n  path: ./specs\nfeedback:\n  path: ./feedback\n"
        "embedding:\n  provider: lexical\n"
    )
    (tmp_path / "specs").mkdir()
    (tmp_path / "feedback").mkdir()
    (tmp_path / "feedback" / "FB-open.json").write_text(
        json.dumps(
            {
                "feedback_id": "FB-open",
                "description": "hello",
                "timestamp": "2026-12-17T00:00:00Z",
                "status": "new",
            }
        )
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "specgap", "mcp"],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        init = _message(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            },
        )
        assert init["result"]["serverInfo"]["name"] == "specgap"
        _write_message(proc.stdin, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = _message(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {tool["name"] for tool in tools["result"]["tools"]}
        assert names == {
            "list_open_feedback",
            "classify_feedback",
            "triage",
            "get_spec",
            "deposit_spec",
        }
        listed = _message(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "list_open_feedback", "arguments": {}},
            },
        )
        body = json.loads(listed["result"]["content"][0]["text"])
        assert body[0]["feedback_id"] == "FB-open"
        deposited = _message(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "deposit_spec",
                    "arguments": {
                        "spec_id": "FEAT-9",
                        "agent": "design-agent",
                        "feature": "Export",
                        "intent": "Download a CSV.",
                        "acceptance_criteria": ["Export button is visible"],
                        "non_goals": ["PDF export"],
                        "pages": ["/events"],
                        "created_at": "2026-12-01T00:00:00Z",
                        "updated_at": "2026-12-01T00:00:00Z",
                    },
                },
            },
        )
        assert deposited["result"]["isError"] is False
        fetched = _message(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "get_spec", "arguments": {"spec_id": "FEAT-9"}},
            },
        )
        spec = json.loads(fetched["result"]["content"][0]["text"])
        assert spec["spec_id"] == "FEAT-9"
    finally:
        proc.kill()
        proc.wait(timeout=5)


def test_serve_stores_a_note_and_a_screenshot(tmp_path: Path):
    specs = tmp_path / "specs"
    feedback = tmp_path / "feedback"
    specs.mkdir()
    feedback.mkdir()
    config = AppConfig.model_validate({"embedding": {"provider": "lexical"}})
    server = make_server("127.0.0.1", 0, specs, feedback, config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/")
        assert b"widget.js" in page.read()
        script = urllib.request.urlopen(f"http://127.0.0.1:{port}/widget.js").read()
        assert b"specgap-feedback" in script
        assert b"BroadcastChannel" in script
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/feedback",
            data=json.dumps(
                {
                    "description": "the export button is grayed out",
                    "page_url": "https://app.example.com/events",
                    "viewport": "1440x900",
                    "source": "human",
                    "screenshot": (
                        "data:image/png;base64,"
                        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
                        "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
                    ),
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        payload = json.load(urllib.request.urlopen(request))
        assert payload["ok"] is True
        stored = list(feedback.glob("*.json"))
        assert len(stored) == 1
        item = json.loads(stored[0].read_text())
        assert item["status"] == "new"
        assert item["handoff"] is None
        assert item["feedback_id"] == payload["feedback_id"]
        shot = Path(item["screenshot"])
        assert shot.is_file()
        assert shot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        bare = urllib.request.Request(
            f"http://127.0.0.1:{port}/feedback",
            data=json.dumps({"description": "note only"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        second = json.load(urllib.request.urlopen(bare))
        assert second["ok"] is True
        note = json.loads((feedback / f"{second['feedback_id']}.json").read_text())
        assert note["screenshot"] is None
        assert note["status"] == "new"
    finally:
        server.shutdown()


def test_demo_runs_without_a_model(capsys):
    from specgap.cli import main

    assert main(["demo"]) == 0
    output = capsys.readouterr().out
    assert "classification: specified" in output
    assert "classification: out_of_scope" in output
    assert "classification: unspecified" in output
    assert "No model was downloaded" in output


def test_explain_and_resolve(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from specgap.cli import main
    from specgap.models import Spec
    from specgap.registry import deposit_spec

    monkeypatch.chdir(tmp_path)
    (tmp_path / "specgap.yaml").write_text(
        "registry:\n  path: ./specs\nfeedback:\n  path: ./feedback\n"
        "embedding:\n  provider: lexical\n"
    )
    deposit_spec(
        tmp_path / "specs",
        Spec.model_validate(
            {
                "spec_id": "FEAT-1",
                "agent": "design-agent",
                "feature": "Export",
                "intent": "Download a CSV.",
                "acceptance_criteria": ["Export button is visible when the user has the export permission"],
                "non_goals": ["PDF export"],
                "pages": ["/events"],
                "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
                "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
            }
        ),
    )
    assert (
        main(
            [
                "ingest",
                "--text",
                "The export button is not visible when the user has the export permission",
                "--url",
                "https://example.com/events",
            ]
        )
        == 0
    )
    feedback_id = next((tmp_path / "feedback").glob("*.json")).stem
    assert main(["explain", feedback_id]) == 0
    assert main(["resolve", feedback_id]) == 0
    stored = json.loads(next((tmp_path / "feedback").glob("*.json")).read_text())
    assert stored["status"] == "resolved"
    assert main(["triage"]) == 0


def test_cli_validate_ingest_and_tune():
    validate = subprocess.run(
        [sys.executable, "-m", "specgap", "validate"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert validate.returncode == 0, validate.stderr
    assert "4 specs, 3 active" in validate.stdout

    tune = subprocess.run(
        [sys.executable, "-m", "specgap", "tune"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert tune.returncode == 0, tune.stderr
    assert "does not fit a threshold" in tune.stdout
    assert "0.72" in tune.stdout


def test_ingest_accepts_agent_provenance(tmp_path, monkeypatch):
    from specgap.cli import main

    monkeypatch.chdir(tmp_path)
    (tmp_path / "specgap.yaml").write_text(
        "registry:\n  path: ./specs\nfeedback:\n  path: ./feedback\n"
        "embedding:\n  provider: lexical\n"
    )
    (tmp_path / "feedback").mkdir()
    assert (
        main(
            [
                "ingest",
                "--text",
                "the export button is grayed out",
                "--url",
                "https://example.com/events",
                "--source",
                "agent",
                "--agent-id",
                "accessibility-persona",
                "--probe-type",
                "visual",
                "--confidence",
                "0.9",
            ]
        )
        == 0
    )
    stored = json.loads(next((tmp_path / "feedback").glob("*.json")).read_text())
    assert stored["source"] == "agent"
    assert stored["agent_id"] == "accessibility-persona"
    assert stored["probe_type"] == "visual"
    assert stored["confidence"] == 0.9
    assert stored["status"] == "new"


def test_shipped_notes_keep_a_source():
    from specgap.feedback_store import load_feedback

    items = {item.feedback_id: item for item in load_feedback(ROOT / "feedback")}
    assert items["FB-export-grayed"].source == "human"
    assert items["FB-export-grayed"].agent_id is None
    agent = items["FB-agent-export"]
    assert agent.source == "agent"
    assert agent.agent_id == "accessibility-persona"
    assert agent.probe_type == "visual"
    assert agent.confidence == 0.9
    assert items["FB-agent-pdf"].agent_id == "edge-case-sweeper"
    assert items["FB-agent-pdf"].status == "new"


def test_example_screenshots_are_pngs():
    for name, shot in (
        ("FB-export-grayed", "feedback/screenshots/export-button.png"),
        ("FB-pdf-export", "feedback/screenshots/pdf-request.png"),
    ):
        item = json.loads((ROOT / "feedback" / f"{name}.json").read_text())
        assert item["screenshot"] == shot
        assert item["status"] == "new"
        assert (ROOT / shot).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
