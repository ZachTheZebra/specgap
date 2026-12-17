from datetime import datetime, timezone

from specgap.cli import format_handoff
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
        "source_files": ["src/export.ts"],
        "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return Spec.model_validate(data)


def _feedback(description: str, page_url: str | None = "https://app.example.com/events") -> Feedback:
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
    assert "Bug against FEAT-1" in specified.prompt
    assert "Fix the implementation" in specified.prompt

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
    assert "Nearest sentence, not a decision" in band.prompt
    assert "\n  nearest:" in format_handoff(band)

    close = _matcher(
        [_spec(pages=["/**"])],
        {
            "visible button": [1.0, 0.0, 0.0],
            "pdf export": [0.95, 0.3122, 0.0],
            "both": [1.0, 0.0, 0.0],
        },
    ).classify(_feedback("both"))
    assert close.classification == "needs_review"
    assert "Nearest sentence, not a decision" not in close.prompt
    assert "\n  match:" in format_handoff(close)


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
        _feedback("notify me", "https://app.example.com/settings")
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
    assert page_path("https://app.example.com/events?status=open") == "/events"
    assert page_path("https://app.example.com") == "/"
    assert page_path("/events/") == "/events"
    assert page_path("https://app.example.com/#/events/1") == "/"
    assert page_path("https://app.example.com/o/greenwood/directory (listDirectory)") == (
        "/o/greenwood/directory"
    )
    assert page_path(
        "https://app.example.com/o/greenwood/help, /o/greenwood/shop"
    ) == "/o/greenwood/help"
    assert page_path("https://app.example.com/o/[orgSlug]/memory") == "/o/*/memory"
    assert covers(
        _spec(pages=["/o/*/directory"]),
        "https://app.example.com/o/greenwood/directory (listDirectory)",
    )
    assert covers(
        _spec(pages=["/o/[orgSlug]/memory"]),
        "https://app.example.com/o/greenwood/memory",
    )


def test_page_globs_match_one_segment_or_the_rest():
    spec = _spec(pages=["/events/*/edit"])
    broad = _spec(pages=["/events/**"])
    assert covers(spec, "https://app.example.com/events/123/edit")
    assert not covers(spec, "https://app.example.com/events/123")
    assert not covers(spec, "https://app.example.com/events/123/edit/extra")
    assert covers(broad, "https://app.example.com/events/123/edit/extra")
    assert covers(_spec(pages=["/events"]), "https://app.example.com/events/123")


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
    assert "Feedback (https://app.example.com/events, persona unspecified)" in human_handoff.prompt
    bad = dict(payload)
    bad["confidence"] = 1.2
    with pytest.raises(ValidationError):
        Feedback.model_validate(bad)


QUERY = [1.0, 0.0]
HIGH = [4.0, 3.0]  # cosine 0.80
LOW = [1.0, 4.0]  # cosine 0.24
BAND = [20.0, 21.0]  # cosine 20/29, about 0.690
OVER = [21.0, 20.0]  # cosine 21/29, about 0.724
HOME_LINE = "The company homepage says Start your PTO."
SIGNIN = "Sign-in finds the PTO from the account email."
SCHOOLS = "There is no public directory of schools."
HOME_INTENT = "Company site."


def _classify(specs: list[Spec], vectors: dict[str, list[float]], description: str, page: str | None):
    table = {text: list(vector) for text, vector in vectors.items()}
    table[description] = list(QUERY)
    return Matcher(
        specs,
        TableEmbedder(table),
        threshold=0.72,
        review_band=0.10,
        ambiguity_margin=0.05,
    ).classify(_feedback(description, page))


def _home() -> Spec:
    return _spec(
        "HOME-1",
        feature="Company site",
        intent=HOME_INTENT,
        acceptance_criteria=[HOME_LINE, SIGNIN],
        non_goals=[SCHOOLS],
        pages=["/"],
    )


def test_root_page_matches_only_the_root():
    root = _spec(pages=["/"])
    assert covers(root, "https://app.example.com/")
    assert covers(root, "https://app.example.com")
    assert not covers(root, "https://app.example.com/members")
    assert covers(_spec(pages=["/**"]), "https://app.example.com/members")
    assert not covers(root, None)
    assert not covers(root, " ")
    scoped = _spec(
        pages=["/"],
        non_goals=[{"text": "A discussion board, comments, or chat.", "pages": ["/**"]}],
    )
    assert covers(scoped, "https://app.example.com/groups")


def test_homepage_sentences_stay_on_the_root():
    spec = _home()
    members = "The members table should not feature a “PTO member” column."
    signed_out = "Signed out, the treasurer’s money pages return 307 to login."
    missing = "Missing directory_households error."

    def run(hot: str, description: str, page: str):
        vectors = {HOME_LINE: LOW, SIGNIN: LOW, SCHOOLS: LOW, HOME_INTENT: [0.0, 1.0]}
        vectors[hot] = HIGH
        return _classify([spec], vectors, description, page)

    members_hit = run(HOME_LINE, members, "https://app.example.com/members")
    assert members_hit.classification == "unspecified"
    assert members_hit.winning_text is None
    assert HOME_LINE not in members_hit.prompt

    signin_hit = run(SIGNIN, signed_out, "https://app.example.com/payments")
    assert signin_hit.classification == "unspecified"
    assert signin_hit.winning_text != SIGNIN
    assert SIGNIN not in signin_hit.prompt

    directory_hit = run(SCHOOLS, missing, "https://app.example.com/households")
    assert directory_hit.classification != "out_of_scope"
    assert directory_hit.winning_text != SCHOOLS
    assert SCHOOLS not in directory_hit.prompt

    on_root = run(HOME_LINE, "Headline should say Start your PTO.", "https://app.example.com/")
    assert on_root.classification == "specified"
    assert on_root.winning_text == HOME_LINE


def test_a_denied_exclusion_cannot_win():
    teacher = "A login for a teacher."
    groups = "A class page lists room-parent groups."
    note = "Room-parent groups are not a teacher login."
    spec = _spec(
        "GROUP-1",
        feature="Groups",
        intent="Room parents have a group.",
        acceptance_criteria=[groups],
        non_goals=[teacher],
        pages=["/groups"],
    )
    handoff = _classify(
        [spec],
        {teacher: HIGH, groups: BAND, "Room parents have a group.": [0.0, 1.0]},
        note,
        "https://app.example.com/groups",
    )
    assert handoff.classification == "needs_review"
    assert handoff.winning_text == groups
    assert teacher not in (handoff.winning_text or "")


def test_negation_leaves_an_unrelated_exclusion_in_place():
    note = "export button is not visible"
    handoff = _matcher([_spec()], {note: [0.0, 1.0, 0.0]}).classify(_feedback(note))
    assert handoff.classification == "out_of_scope"
    assert handoff.winning_text == "pdf export"


def test_mixed_note_keeps_the_exclusion_and_names_the_other_spec():
    board = "A discussion board, comments, or chat."
    mail = "Email or text a group."
    note = "Email or text a group, and also a moderated parent board."
    specs = [
        _spec(
            "BOARD-1",
            feature="Exclusions",
            intent="Global exclusions.",
            acceptance_criteria=["The company homepage says hello."],
            non_goals=[{"text": board, "pages": ["/**"]}],
            pages=["/"],
        ),
        _spec(
            "MAIL-1",
            feature="Group mail",
            intent="Message a group.",
            acceptance_criteria=[mail],
            non_goals=["A public directory of schools."],
            pages=["/groups"],
        ),
    ]
    handoff = _classify(
        specs,
        {
            "The company homepage says hello.": LOW,
            board: OVER,
            "Global exclusions.": [0.0, 1.0],
            mail: HIGH,
            "A public directory of schools.": LOW,
            "Message a group.": [0.0, 1.0],
        },
        note,
        "https://app.example.com/groups",
    )
    assert handoff.classification == "out_of_scope"
    assert handoff.routed_to == "none"
    assert handoff.winning_text == board
    assert handoff.attached is not None
    assert handoff.attached.spec_id == "MAIL-1"
    assert handoff.attached.text == mail
    assert "separate slice" in handoff.prompt
    assert "Do not treat the excluded part as a bug." in handoff.prompt
    assert f"also: MAIL-1 {mail}" in format_handoff(handoff)


def _volunteer_specs() -> list[Spec]:
    return [
        _spec(
            "GLOBAL-1",
            feature="Roles",
            intent="Role rules.",
            acceptance_criteria=["One organization role."],
            non_goals=[{"text": "A login for a teacher.", "pages": ["/**"]}],
            pages=["/"],
        ),
        _spec(
            "HOURS-1",
            feature="Volunteer hours",
            intent="Log volunteer hours.",
            acceptance_criteria=["Hours are logged for the volunteer."],
            non_goals=["A public school directory."],
            pages=["/volunteers"],
        ),
    ]


def _volunteer_vectors(teacher: list[float], hours: list[float]) -> dict[str, list[float]]:
    return {
        "One organization role.": LOW,
        "A login for a teacher.": teacher,
        "Role rules.": [0.0, 1.0],
        "Hours are logged for the volunteer.": hours,
        "A public school directory.": LOW,
        "Log volunteer hours.": [0.0, 1.0],
    }


def test_a_page_sentence_beats_a_global_sentence_inside_the_margin():
    handoff = _classify(
        _volunteer_specs(),
        _volunteer_vectors(BAND, [19.0, 21.0]),
        "Auto-log volunteer hours.",
        "https://app.example.com/volunteers",
    )
    assert handoff.winning_text == "Hours are logged for the volunteer."


def test_a_global_sentence_wins_when_it_leads_by_more_than_the_margin():
    handoff = _classify(
        _volunteer_specs(),
        _volunteer_vectors(HIGH, BAND),
        "Auto-log volunteer hours.",
        "https://app.example.com/volunteers",
    )
    assert handoff.classification == "out_of_scope"
    assert handoff.winning_text == "A login for a teacher."
    assert handoff.attached is not None
    assert handoff.attached.text == "Hours are logged for the volunteer."


def test_an_unbuilt_spec_asks_for_the_slice():
    handoff = _matcher([_spec(implemented=False)], {"grayed out": [1.0, 0.0, 0.0]}).classify(
        _feedback("grayed out")
    )
    assert handoff.classification == "specified"
    assert handoff.routed_to == "coding-agent"
    assert "Specified but not built" in handoff.prompt
    assert "Bug" not in handoff.prompt
    assert "Fix the implementation" not in handoff.prompt


def test_empty_source_files_mean_the_slice_is_not_built():
    spec = _spec(source_files=[])
    assert spec.implemented is False
    handoff = _matcher([spec], {"grayed out": [1.0, 0.0, 0.0]}).classify(_feedback("grayed out"))
    assert "Specified but not built" in handoff.prompt


def test_a_denied_teacher_login_cannot_win():
    teacher = "A login for the teacher named on the class"
    groups = "A class group's page is the class hub."
    note = (
        "Signed out, the officer pages /groups and /classes each return 307 to /login?next= "
        "that path, with no heading and the body Redirecting. Neither response shows the class "
        "people or the class shifts. This is one login wall, not a request for a teacher login "
        "or a second organization role."
    )
    spec = _spec(
        acceptance_criteria=[groups],
        non_goals=[teacher],
        pages=["/o/*/groups"],
    )
    handoff = _classify(
        [spec],
        {teacher: HIGH, groups: BAND, "Download a CSV.": [0.0, 1.0]},
        note,
        "https://app.example.com/o/greenwood/groups",
    )
    assert handoff.winning_text == groups
    assert "Signed-out door" not in handoff.prompt


def test_a_slice_guard_does_not_outrank_the_next_slice():
    guard = "Writing new hours from this view"
    written = "When the shift is done, one hour entry is written."
    note = "Signing up for a volunteer slot should auto log those hours"
    specs = [
        _spec(
            "READ-1",
            feature="Read hours",
            intent="See saved hours.",
            acceptance_criteria=["The page lists saved hours."],
            non_goals=[guard],
            pages=["/o/*/volunteers"],
        ),
        _spec(
            "WRITE-1",
            feature="Write hours",
            intent="A shift writes an hour entry.",
            acceptance_criteria=[written],
            non_goals=["Guessing hours from a free-text time"],
            pages=["/o/*/volunteers"],
            source_files=[],
        ),
    ]
    handoff = _classify(
        specs,
        {
            "The page lists saved hours.": LOW,
            guard: [17.0, 18.0],
            "See saved hours.": [0.0, 1.0],
            written: [13.0, 15.0],
            "Guessing hours from a free-text time": LOW,
            "A shift writes an hour entry.": [0.0, 1.0],
        },
        note,
        "https://app.example.com/o/greenwood/volunteers",
    )
    assert handoff.winning_spec_id == "WRITE-1"
    assert handoff.winning_text == written
    assert "Specified but not built" not in handoff.prompt


def test_a_product_wide_exclusion_leaves_the_rest_of_the_spec_behind():
    board = "A discussion board, comments, or chat."
    homepage = "The company homepage says Start your PTO."
    mail = "The lead of a group can email that group."
    note = "Email or text a group, and also a moderated parent board."
    specs = [
        _spec(
            "HOME-9",
            feature="Company site",
            intent="Company site.",
            acceptance_criteria=[homepage],
            non_goals=[{"text": board, "pages": ["/**"]}, "The word Buy on the company site"],
            pages=["/"],
        ),
        _spec(
            "MAIL-9",
            feature="Group mail",
            intent="Email a group.",
            acceptance_criteria=[mail],
            non_goals=["The lead emailing a different group"],
            pages=["/o/*/mail"],
        ),
    ]
    handoff = _classify(
        specs,
        {
            homepage: HIGH,
            board: OVER,
            "The word Buy on the company site": HIGH,
            "Company site.": [0.0, 1.0],
            mail: BAND,
            "The lead emailing a different group": LOW,
            "Email a group.": [0.0, 1.0],
        },
        note,
        "https://app.example.com/o/greenwood/mail",
    )
    assert handoff.classification == "out_of_scope"
    assert handoff.winning_text == board
    assert homepage not in (handoff.winning_text or "")
    assert handoff.attached is not None
    assert handoff.attached.text == mail


def test_a_global_exclusion_does_not_cover_a_signed_out_door():
    teacher = "A login for a teacher."
    note = (
        "Signed out, the president cannot open the year overview. "
        "/o/greenwood/home returns 307 to /login with next set to that path."
    )
    spec = _spec(
        intent=HOME_INTENT,
        acceptance_criteria=[HOME_LINE],
        non_goals=[{"text": teacher, "pages": ["/**"]}],
        pages=["/"],
    )
    handoff = _classify(
        [spec],
        {HOME_LINE: HIGH, teacher: HIGH, HOME_INTENT: [0.0, 1.0]},
        note,
        "https://app.example.com/o/greenwood/home",
    )
    assert handoff.classification == "unspecified"
    assert handoff.winning_text is None
    assert handoff.considered_specs == []
    assert "Signed-out door" in handoff.prompt
    assert teacher not in handoff.prompt
    assert "Start your PTO" not in handoff.prompt
    assert "Design gap" not in handoff.prompt


def test_a_login_redirect_with_no_spec_is_a_signed_out_door():
    note = (
        "Signed out, the president cannot open the year overview. "
        "/o/greenwood/home, /site, /team, and /handoff each return 307 to /login "
        "with next set to that path. Those jobs stay behind one sign-in door."
    )
    handoff = _classify(
        [_spec(pages=["/events"])],
        {"visible button": LOW, "pdf export": LOW, "Download a CSV.": [0.0, 1.0]},
        note,
        "https://app.example.com/o/greenwood/home",
    )
    assert handoff.classification == "unspecified"
    assert handoff.winning_text is None
    assert "Signed-out door" in handoff.prompt
    assert "Design gap" not in handoff.prompt
    assert "Reconsider the spec" not in handoff.prompt


def test_blank_page_url_reviews_with_no_sentence():
    handoff = _matcher([_spec()], {"nothing": [1.0, 0.0, 0.0]}).classify(_feedback("nothing", None))
    assert handoff.classification == "needs_review"
    assert handoff.routed_to == "human-review"
    assert handoff.winning_text is None
    assert handoff.winning_spec_id is None
    assert handoff.considered_specs == []
    assert "Nearest sentence" not in handoff.prompt
    assert "visible button" not in handoff.prompt
    blank = _matcher([_spec()], {"nothing": [1.0, 0.0, 0.0]}).classify(_feedback("nothing", "  "))
    assert blank.winning_text is None
    assert blank.classification == "needs_review"
    assert "\n  match: -" in format_handoff(handoff)
