"""Score feedback against acceptance criteria and non-goals."""

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from specgap.embedder import Embedder, cosine
from specgap.models import ROUTES, Feedback, Handoff, Spec
from specgap.registry import active_specs

Kind = Literal["acceptance", "non_goal", "intent"]


def decide(
    acceptance_score: float,
    non_goal_score: float,
    *,
    threshold: float,
    review_band: float,
    ambiguity_margin: float,
) -> str:
    """Pick a label from the best acceptance score and the best non-goal score.

    A tie at or above the threshold stays with the acceptance criterion.
    When the non-goal leads by more than ambiguity_margin, the item is out of scope.
    When both clear the threshold but the lead is inside that margin, a human reviews.
    Intent is not an input: a high intent score alone is not "specified".
    """
    floor = threshold - review_band
    if non_goal_score > acceptance_score and non_goal_score >= threshold:
        if (
            acceptance_score >= threshold
            and (non_goal_score - acceptance_score) <= ambiguity_margin
        ):
            return "needs_review"
        return "out_of_scope"
    if acceptance_score >= threshold:
        if (
            non_goal_score >= threshold
            and 0 < (acceptance_score - non_goal_score) <= ambiguity_margin
        ):
            return "needs_review"
        return "specified"
    if max(acceptance_score, non_goal_score) >= floor:
        return "needs_review"
    return "unspecified"


def page_path(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme or parts.netloc:
        path = parts.path or "/"
    else:
        path = parts.path or url
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        path = path.rstrip("/")
    return path or "/"


def covers(spec: Spec, page_url: str | None) -> bool:
    if page_url is None or not page_url.strip():
        return True
    path = page_path(page_url)
    return any(_page_match(page, path) for page in spec.pages)


def _page_match(page: str, path: str) -> bool:
    if page == "/":
        return True
    if "*" not in page:
        return path == page or path.startswith(page + "/")
    return _glob_regex(page).match(path) is not None


def _glob_regex(page: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(page):
        if page.startswith("**", index):
            parts.append(".*")
            index += 2
        elif page[index] == "*":
            parts.append("[^/]*")
            index += 1
        else:
            parts.append(re.escape(page[index]))
            index += 1
    return re.compile("^" + "".join(parts) + "$")


def feedback_text(item: Feedback) -> str:
    """Text that gets embedded. Context is extra, not a page selector."""
    if item.context:
        return f"{item.description}\n{item.context}"
    return item.description


@dataclass(frozen=True)
class LineScore:
    spec_id: str
    kind: Kind
    text: str
    score: float


@dataclass
class Explanation:
    handoff: Handoff
    acceptance: list[LineScore]
    non_goals: list[LineScore]


@dataclass
class Candidate:
    spec: Spec
    kind: Kind
    text: str
    vector: list[float]
    score: float = 0.0


class Matcher:
    def __init__(
        self,
        specs: list[Spec],
        embedder: Embedder,
        *,
        threshold: float,
        review_band: float,
        ambiguity_margin: float,
    ) -> None:
        self.threshold = threshold
        self.review_band = review_band
        self.ambiguity_margin = ambiguity_margin
        self.embedder = embedder
        self.specs = active_specs(specs)
        texts: list[str] = []
        meta: list[tuple[Spec, Kind, str]] = []
        for spec in self.specs:
            for criterion in spec.acceptance_criteria:
                meta.append((spec, "acceptance", criterion))
                texts.append(criterion)
            for non_goal in spec.non_goals:
                meta.append((spec, "non_goal", non_goal))
                texts.append(non_goal)
            intent = spec.intent.strip()
            meta.append((spec, "intent", intent))
            texts.append(intent)
        vectors = embedder.embed(texts) if texts else []
        self.candidates = [
            Candidate(spec, kind, text, vector)
            for (spec, kind, text), vector in zip(meta, vectors)
        ]

    def explain_many(self, items: list[Feedback]) -> list[Explanation]:
        if not items:
            return []
        vectors = self.embedder.embed([feedback_text(item) for item in items])
        return [self._score(item, vector) for item, vector in zip(items, vectors)]

    def explain(self, item: Feedback) -> Explanation:
        return self.explain_many([item])[0]

    def classify_many(self, items: list[Feedback]) -> list[Handoff]:
        return [explanation.handoff for explanation in self.explain_many(items)]

    def classify(self, item: Feedback) -> Handoff:
        return self.explain(item).handoff

    def _score(self, item: Feedback, vector: list[float]) -> Explanation:
        considered = [spec for spec in self.specs if covers(spec, item.page_url)]
        considered_ids = [spec.spec_id for spec in considered]
        allowed = set(considered_ids)
        relevant = [
            candidate
            for candidate in self.candidates
            if candidate.spec.spec_id in allowed
        ]
        for candidate in relevant:
            candidate.score = cosine(vector, candidate.vector)

        if not relevant:
            handoff = _handoff(
                item,
                "unspecified",
                None,
                0.0,
                0.0,
                0.0,
                0.0,
                considered_ids,
                _prompt(item, "unspecified", None, None, None),
            )
            return Explanation(handoff, [], [])

        best_acceptance = _best(relevant, "acceptance")
        best_non_goal = _best(relevant, "non_goal")
        best_intent = _best(relevant, "intent")
        acceptance_score = best_acceptance.score if best_acceptance else 0.0
        non_goal_score = best_non_goal.score if best_non_goal else 0.0
        intent_score = best_intent.score if best_intent else 0.0
        label = decide(
            acceptance_score,
            non_goal_score,
            threshold=self.threshold,
            review_band=self.review_band,
            ambiguity_margin=self.ambiguity_margin,
        )
        winner = _winner(label, best_acceptance, best_non_goal)
        score = winner.score if winner else max(acceptance_score, non_goal_score)
        handoff = _handoff(
            item,
            label,
            winner,
            score,
            acceptance_score,
            non_goal_score,
            intent_score,
            considered_ids,
            _prompt(item, label, winner, acceptance_score, non_goal_score),
        )
        return Explanation(
            handoff,
            _ranked(relevant, "acceptance"),
            _ranked(relevant, "non_goal"),
        )


def _ranked(candidates: list[Candidate], kind: Kind) -> list[LineScore]:
    pool = [candidate for candidate in candidates if candidate.kind == kind]
    pool.sort(key=lambda candidate: candidate.score, reverse=True)
    return [
        LineScore(candidate.spec.spec_id, candidate.kind, candidate.text, candidate.score)
        for candidate in pool
    ]


def _best(candidates: list[Candidate], kind: Kind) -> Candidate | None:
    pool = [candidate for candidate in candidates if candidate.kind == kind]
    if not pool:
        return None
    return max(pool, key=lambda candidate: candidate.score)


def _winner(
    label: str,
    best_acceptance: Candidate | None,
    best_non_goal: Candidate | None,
) -> Candidate | None:
    if label == "specified":
        return best_acceptance
    if label == "out_of_scope":
        return best_non_goal
    pair = [candidate for candidate in (best_acceptance, best_non_goal) if candidate]
    if not pair:
        return None
    return max(pair, key=lambda candidate: candidate.score)


def _handoff(
    item: Feedback,
    label: str,
    winner: Candidate | None,
    score: float,
    acceptance_score: float,
    non_goal_score: float,
    intent_score: float,
    considered_ids: list[str],
    prompt: str,
) -> Handoff:
    return Handoff(
        feedback_id=item.feedback_id,
        classification=label,  # type: ignore[arg-type]
        winning_spec_id=winner.spec.spec_id if winner else None,
        winning_kind=winner.kind if winner and winner.kind != "intent" else None,  # type: ignore[arg-type]
        winning_text=winner.text if winner else None,
        score=score,
        acceptance_score=acceptance_score,
        non_goal_score=non_goal_score,
        intent_score=intent_score,
        routed_to=ROUTES[label],  # type: ignore[index]
        prompt=prompt,
        considered_specs=considered_ids,
    )


def _prompt(
    item: Feedback,
    label: str,
    winner: Candidate | None,
    acceptance_score: float | None,
    non_goal_score: float | None,
) -> str:
    page = item.page_url or "unknown page"
    persona = item.persona or "unspecified"
    screenshot = item.screenshot or "none"
    if item.source == "agent":
        who = item.agent_id or "unspecified"
        lead = f"Feedback from agent {who} ({page}, persona {persona}): {item.description}"
    else:
        lead = f"Feedback ({page}, persona {persona}): {item.description}"
    header = f"{lead}\nScreenshot: {screenshot}"
    if item.context:
        header += f"\nContext: {item.context}"
    if label == "unspecified" and winner is None and not item.page_url:
        return (
            "Design gap. No active spec was available to score.\n"
            f"{header}\n"
            "Reconsider the spec. Do not patch the code as if this were a bug."
        )
    if label == "unspecified" and winner is None:
        return (
            f"Design gap. No active spec covers {page}.\n"
            f"{header}\n"
            "Reconsider the spec. Do not patch the code as if this were a bug."
        )
    spec_line = ""
    if winner is not None:
        spec_line = (
            f"Nearest spec {winner.spec.spec_id} ({winner.spec.feature}), "
            f"{winner.kind}: {winner.text}\n"
        )
    if label == "specified" and winner is not None:
        return (
            f"Bug against {winner.spec.spec_id} ({winner.spec.feature}).\n"
            f"The feedback matches this acceptance criterion:\n{winner.text}\n\n"
            f"{header}\n\n"
            "Fix the implementation so this criterion holds. "
            "Do not expand scope beyond the spec."
        )
    if label == "out_of_scope" and winner is not None:
        return (
            f"Out of scope for {winner.spec.spec_id} ({winner.spec.feature}).\n"
            f"The feedback matches this non-goal:\n{winner.text}\n\n"
            f"{header}\n\n"
            "Do not treat this as a bug or a design gap. "
            "The spec explicitly excludes it."
        )
    if label == "needs_review":
        return (
            "Low confidence. A human should review before any agent edits code or spec.\n"
            f"{spec_line}"
            f"acceptance {acceptance_score:.3f}, non-goal {non_goal_score:.3f}\n"
            f"{header}"
        )
    return (
        "Design gap. No acceptance criterion or non-goal covers this feedback.\n"
        f"{spec_line}"
        f"{header}\n\n"
        "Reconsider the spec. Do not patch the code as if this were a bug."
    )


def classify_feedback(
    item: Feedback,
    specs: list[Spec],
    embedder: Embedder,
    *,
    threshold: float = 0.72,
    review_band: float = 0.10,
    ambiguity_margin: float = 0.05,
) -> Handoff:
    matcher = Matcher(
        specs,
        embedder,
        threshold=threshold,
        review_band=review_band,
        ambiguity_margin=ambiguity_margin,
    )
    return matcher.classify(item)
