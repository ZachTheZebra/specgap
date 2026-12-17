from datetime import datetime, timezone

from specgap.matcher import Matcher, covers, decide, page_path
from specgap.models import Feedback, Spec


def _spec(spec_id: str = "FEAT-1", **overrides) -> Spec:
    data = {
        "spec_id": spec_id,
        "agent": "design-agent",
        "feature": "Export",
        "intent": "Download a CSV.",
        "acceptance_criteria": ["visible button"],
        "non_goals": ["pdf export"],
        "pages": ["/events"],
        "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return Spec.model_validate(data)


def _feedback(description: str, page_url: str | None = "https://pto.example.com/events") -> Feedback:
    return Feedback(
        feedback_id="FB-1",
        description=description,
        page_url=page_url,
        timestamp=datetime(2026, 12, 17, tzinfo=timezone.utc),
    )


class TableEmbedder:
    def __init__(self, table: dict[str, list[float]]) -> None:
        self.table = table

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(self.table[text]) for text in texts]


BASE = {
    "visible button": [1.0, 0.0, 0.0],
    "pdf export": [0.0, 1.0, 0.0],
    "Download a CSV.": [0.0, 0.0, 1.0],
}


def _matcher(specs: list[Spec], extra: dict[str, list[float]]) -> Matcher:
    return Matcher(
        specs,
        TableEmbedder({**BASE, **extra}),
        threshold=0.72,
        review_band=0.10,
        ambiguity_margin=0.05,
    )


def test_decide_table():
    kwargs = {"threshold": 0.72, "review_band": 0.10, "ambiguity_margin": 0.05}
    assert decide(0.90, 0.10, **kwargs) == "specified"
    assert decide(0.90, 0.90, **kwargs) == "specified"
    assert decide(0.80, 0.78, **kwargs) == "needs_review"
    assert decide(0.10, 0.90, **kwargs) == "out_of_scope"
    assert decide(0.74, 0.77, **kwargs) == "needs_review"
    assert decide(0.65, 0.10, **kwargs) == "needs_review"
    assert decide(0.40, 0.20, **kwargs) == "unspecified"


def test_labels_follow_the_injected_vectors():
    specs = [_spec()]
    specified = _matcher(specs, {"grayed out": [1.0, 0.0, 0.0]}).classify(
        _feedback("grayed out")
    )
    assert specified.classification == "specified"
    assert specified.winning_spec_id == "FEAT-1"
    assert specified.winning_text == "visible button"
    assert specified.routed_to == "coding-agent"

    excluded = _matcher(specs, {"add pdf": [0.0, 1.0, 0.0]}).classify(_feedback("add pdf"))
    assert excluded.classification == "out_of_scope"
    assert excluded.routed_to == "none"
    assert excluded.winning_text == "pdf export"

    # Intent embeds to the same axis as this feedback. That must not count as specified.
    gap = _matcher(specs, {"odd columns": [0.0, 0.0, 1.0]}).classify(_feedback("odd columns"))
    assert gap.classification == "unspecified"
    assert gap.routed_to == "design-agent"
    assert gap.intent_score == 1.0


def test_review_band_and_close_calls():
    band = _matcher([_spec()], {"unsure": [0.65, 0.0, 0.76]}).classify(_feedback("unsure"))
    assert band.classification == "needs_review"
    assert band.routed_to == "human-review"

    close = _matcher(
        [_spec()],
        {
            "visible button": [1.0, 0.0, 0.0],
            "pdf export": [0.95, 0.3122, 0.0],
            "both": [1.0, 0.0, 0.0],
        },
    ).classify(_feedback("both"))
    assert close.classification == "needs_review"


def test_page_filter_ignores_other_routes():
    specs = [
        _spec(),
        _spec(
            "FEAT-9",
            feature="Settings",
            intent="Control email.",
            acceptance_criteria=["email switch"],
            non_goals=["SMS"],
            pages=["/settings"],
        ),
    ]
    extra = {
        "email switch": [0.0, 0.0, 1.0],
        "Control email.": [0.0, 1.0, 0.0],
        "SMS": [0.0, 1.0, 0.0],
        "notify me": [0.0, 0.0, 1.0],
    }
    on_events = _matcher(specs, extra).classify(_feedback("notify me"))
    assert on_events.considered_specs == ["FEAT-1"]
    assert on_events.classification == "unspecified"

    on_settings = _matcher(specs, extra).classify(
        _feedback("notify me", "https://pto.example.com/settings")
    )
    assert on_settings.classification == "specified"
    assert on_settings.winning_spec_id == "FEAT-9"


def test_superseded_spec_cannot_win():
    specs = [
        _spec("FEAT-1", acceptance_criteria=["old wording"]),
        _spec(
            "FEAT-2",
            supersedes="FEAT-1",
            acceptance_criteria=["new wording"],
            updated_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
        ),
    ]
    extra = {
        "old wording": [1.0, 0.0, 0.0],
        "new wording": [0.8, 0.6, 0.0],
        "same bug": [1.0, 0.0, 0.0],
    }
    handoff = _matcher(specs, extra).classify(_feedback("same bug"))
    assert handoff.winning_spec_id == "FEAT-2"
    assert handoff.classification == "specified"
    assert "FEAT-1" not in handoff.considered_specs


def test_page_path_drops_query_and_host():
    assert page_path("https://pto.example.com/events?status=open") == "/events"
    assert page_path("https://pto.example.com") == "/"
    assert page_path("/events/") == "/events"
    assert page_path("https://pto.example.com/#/events/1") == "/"


def test_page_globs_match_one_segment_or_the_rest():
    spec = _spec(pages=["/events/*/edit"])
    broad = _spec(pages=["/events/**"])
    assert covers(spec, "https://pto.example.com/events/123/edit")
    assert not covers(spec, "https://pto.example.com/events/123")
    assert not covers(spec, "https://pto.example.com/events/123/edit/extra")
    assert covers(broad, "https://pto.example.com/events/123/edit/extra")
    assert covers(_spec(pages=["/events"]), "https://pto.example.com/events/123")


def test_context_is_embedded_with_the_description():
    seen: list[str] = []

    class RecordingEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            seen.extend(texts)
            return [[1.0, 0.0, 0.0] for _ in texts]

    item = _feedback("grayed out")
    item.context = "component=ExportButton flag=export_v2"
    _matcher([_spec()], {}).embedder  # keep the helper's table unused
    Matcher(
        [_spec()],
        RecordingEmbedder(),
        threshold=0.72,
        review_band=0.10,
        ambiguity_margin=0.05,
    ).classify(item)
    assert seen[-1] == "grayed out\ncomponent=ExportButton flag=export_v2"


def test_explain_ranks_acceptance_lines():
    specs = [
        _spec(
            acceptance_criteria=["visible button", "csv download"],
            non_goals=["pdf export", "excel export"],
        )
    ]
    extra = {
        "csv download": [0.6, 0.8, 0.0],
        "excel export": [0.0, 0.2, 0.0],
        "grayed out": [1.0, 0.0, 0.0],
    }
    explanation = _matcher(specs, extra).explain(_feedback("grayed out"))
    assert [line.text for line in explanation.acceptance] == ["visible button", "csv download"]
    assert explanation.acceptance[0].score > explanation.acceptance[1].score
    assert explanation.non_goals[0].text == "pdf export"


def test_agent_source_does_not_change_the_label():
    import pytest
    from pydantic import ValidationError

    human = _feedback("grayed out")
    assert human.source == "human"
    assert human.agent_id is None
    assert human.confidence is None
    legacy = Feedback.model_validate(
        {
            "feedback_id": "FB-old",
            "description": "hello",
            "timestamp": "2026-12-17T00:00:00Z",
        }
    )
    assert legacy.source == "human"
    payload = human.model_dump(mode="json")
    payload.update(
        {
            "source": "agent",
            "agent_id": "  accessibility-persona  ",
            "probe_type": " visual ",
            "confidence": 0.9,
        }
    )
    agent = Feedback.model_validate(payload)
    assert agent.agent_id == "accessibility-persona"
    assert agent.probe_type == "visual"
    matcher = _matcher([_spec()], {"grayed out": [1.0, 0.0, 0.0]})
    human_handoff = matcher.classify(human)
    agent_handoff = matcher.classify(agent)
    assert human_handoff.classification == agent_handoff.classification == "specified"
    assert human_handoff.score == agent_handoff.score
    assert "Feedback from agent accessibility-persona" in agent_handoff.prompt
    assert "Feedback (https://pto.example.com/events, persona unspecified)" in human_handoff.prompt
    bad = dict(payload)
    bad["confidence"] = 1.2
    with pytest.raises(ValidationError):
        Feedback.model_validate(bad)
