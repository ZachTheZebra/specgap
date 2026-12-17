"""Score feedback against acceptance criteria and non-goals."""

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from specgap.embedder import Embedder, cosine
from specgap.models import ROUTES, AttachedLine, Feedback, Handoff, Spec, SpecLine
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
    raw = url.strip()
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        path = parts.path or "/"
    else:
        path = parts.path or raw
    path = path.split(",")[0].strip()
    path = re.sub(r"\s*\([^)]*\)\s*$", "", path).strip()
    path = re.sub(r"\[[^/\]]+\]", "*", path)
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        path = path.rstrip("/")
    return path or "/"


def covers(spec: Spec, page_url: str | None) -> bool:
    if page_url is None or not page_url.strip():
        return False
    path = page_path(page_url)
    patterns = list(spec.pages)
    for line in (*spec.acceptance_criteria, *spec.non_goals):
        if line.pages:
            patterns.extend(line.pages)
    return any(_page_match(page, path) for page in patterns)


def _page_match(page: str, path: str) -> bool:
    page = re.sub(r"\[[^/\]]+\]", "*", page)
    if "*" not in page:
        return path == page or path.startswith(page + "/")
    return _glob_regex(page).match(path) is not None


def _pages_match(pages: list[str], path: str) -> bool:
    return any(_page_match(page, path) for page in pages)


def _is_global(page: str) -> bool:
    return all(_page_match(page, sample) for sample in ("/", "/a", "/a/b"))


def _page_specific(pages: list[str], path: str) -> bool:
    return any(_page_match(page, path) and not _is_global(page) for page in pages)


def _line_pages(spec: Spec, line: SpecLine) -> list[str]:
    return line.pages if line.pages else spec.pages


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


_STOPWORDS = frozenset(
    "a an the of to for and or on in is are was were be been being "
    "it this that these those with from by as at its into".split()
)
_NEGATION = frozenset(
    "not no never cannot without dont doesnt isnt arent wasnt werent wont cant "
    "didnt hasnt havent hadnt wouldnt shouldnt couldnt".split()
)


def denies_exclusion(feedback: str, non_goal: str) -> bool:
    """True when the note denies this exclusion, so the line cannot win.

    shortcut: at least half the content words, and at least two, after a negation cue in the same clause. Upgrade if a real denial is split across sentences.
    """
    content = [token for token in _words(non_goal) if token not in _STOPWORDS]
    if len(content) < 2:
        return False
    needed = max(2, (len(content) + 1) // 2)
    for clause in re.split(r"[.;!?]", feedback):
        words = _words(clause)
        for index, word in enumerate(words):
            if word not in _NEGATION:
                continue
            window = words[index + 1 :]
            if sum(1 for token in content if token in window) >= needed:
                return True
    return False


def _signed_out_door(text: str) -> bool:
    lowered = text.lower()
    redirect = "307" in lowered or "redirect" in lowered
    door = "/login" in lowered or "to login" in lowered or "sign-in" in lowered or "signin" in lowered
    return redirect and door


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))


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
    pages: list[str]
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
        meta: list[tuple[Spec, Kind, str, list[str]]] = []
        for spec in self.specs:
            for criterion in spec.acceptance_criteria:
                meta.append((spec, "acceptance", criterion.text, _line_pages(spec, criterion)))
                texts.append(criterion.text)
            for non_goal in spec.non_goals:
                meta.append((spec, "non_goal", non_goal.text, _line_pages(spec, non_goal)))
                texts.append(non_goal.text)
            intent = spec.intent.strip()
            meta.append((spec, "intent", intent, spec.pages))
            texts.append(intent)
        vectors = embedder.embed(texts) if texts else []
        self.candidates = [
            Candidate(spec, kind, text, vector, pages)
            for (spec, kind, text, pages), vector in zip(meta, vectors)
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
        if item.page_url is None or not item.page_url.strip():
            handoff = _handoff(
                item,
                "needs_review",
                None,
                0.0,
                0.0,
                0.0,
                0.0,
                [],
                _prompt(item, "needs_review", None, 0.0, 0.0, False, None),
            )
            return Explanation(handoff, [], [])

        path = page_path(item.page_url)
        note = feedback_text(item)
        matched: list[Candidate] = []
        considered_ids: list[str] = []
        for candidate in self.candidates:
            if candidate.kind == "intent" or not _pages_match(candidate.pages, path):
                continue
            if candidate.kind == "non_goal" and denies_exclusion(note, candidate.text):
                continue
            matched.append(candidate)
            if candidate.spec.spec_id not in considered_ids:
                considered_ids.append(candidate.spec.spec_id)
        for candidate in self.candidates:
            if candidate.kind == "intent" and candidate.spec.spec_id in considered_ids:
                matched.append(candidate)
        for candidate in matched:
            candidate.score = cosine(vector, candidate.vector)

        page_specific = [
            candidate
            for candidate in matched
            if candidate.kind != "intent" and _page_specific(candidate.pages, path)
        ]
        if _signed_out_door(note) and not page_specific:
            handoff = _handoff(
                item,
                "unspecified",
                None,
                0.0,
                0.0,
                0.0,
                0.0,
                [],
                _prompt(item, "unspecified", None, None, None, False, None),
            )
            return Explanation(handoff, [], [])

        if not matched:
            handoff = _handoff(
                item,
                "unspecified",
                None,
                0.0,
                0.0,
                0.0,
                0.0,
                considered_ids,
                _prompt(item, "unspecified", None, None, None, False, None),
            )
            return Explanation(handoff, [], [])

        attached_pair = _mixed(matched, path, self.threshold, self.threshold - self.review_band)
        if attached_pair is not None:
            pool = matched
        else:
            pool = _prefer_specific(matched, path, self.ambiguity_margin)
        best_acceptance = _best(pool, "acceptance")
        best_non_goal = _best(pool, "non_goal")
        best_intent = _best(pool, "intent")
        acceptance_score = best_acceptance.score if best_acceptance else 0.0
        non_goal_score = best_non_goal.score if best_non_goal else 0.0
        intent_score = best_intent.score if best_intent else 0.0
        attached: AttachedLine | None = None
        if attached_pair is not None:
            exclusion, other = attached_pair
            label = "out_of_scope"
            winner = exclusion
            attached = AttachedLine(
                spec_id=other.spec.spec_id,
                kind="acceptance",
                text=other.text,
                score=other.score,
            )
        else:
            label = decide(
                acceptance_score,
                non_goal_score,
                threshold=self.threshold,
                review_band=self.review_band,
                ambiguity_margin=self.ambiguity_margin,
            )
            winner = _winner(
                label,
                best_acceptance,
                best_non_goal,
                threshold=self.threshold,
                margin=self.ambiguity_margin,
            )
        score = winner.score if winner else max(acceptance_score, non_goal_score)
        nearest = winner is not None and score < self.threshold
        handoff = _handoff(
            item,
            label,
            winner,
            score,
            acceptance_score,
            non_goal_score,
            intent_score,
            considered_ids,
            _prompt(item, label, winner, acceptance_score, non_goal_score, nearest, attached),
            attached,
        )
        return Explanation(
            handoff,
            _ranked(pool, "acceptance"),
            _ranked(pool, "non_goal"),
        )


def _prefer_specific(
    candidates: list[Candidate],
    path: str,
    margin: float,
) -> list[Candidate]:
    sentences = [candidate for candidate in candidates if candidate.kind != "intent"]
    specific = [candidate for candidate in sentences if _page_specific(candidate.pages, path)]
    if not specific:
        return candidates
    best_specific = max(candidate.score for candidate in specific)
    globals_ = [candidate for candidate in sentences if not _page_specific(candidate.pages, path)]
    if not globals_:
        return candidates
    best_global = max(candidate.score for candidate in globals_)
    if best_global - best_specific > margin:
        return candidates
    kept = {id(candidate) for candidate in specific}
    kept_specs = {candidate.spec.spec_id for candidate in specific}
    return [
        candidate
        for candidate in candidates
        if id(candidate) in kept
        or (candidate.kind == "intent" and candidate.spec.spec_id in kept_specs)
    ]


def _mixed(
    candidates: list[Candidate],
    path: str,
    threshold: float,
    floor: float,
) -> tuple[Candidate, Candidate] | None:
    non_goals = [
        candidate
        for candidate in candidates
        if candidate.kind == "non_goal" and candidate.score >= threshold
    ]
    specific = [
        candidate
        for candidate in candidates
        if candidate.kind == "acceptance"
        and candidate.score >= floor
        and _page_specific(candidate.pages, path)
    ]
    if not non_goals or not specific:
        return None
    exclusion = max(non_goals, key=lambda candidate: candidate.score)
    other = max(specific, key=lambda candidate: candidate.score)
    return exclusion, other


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
    *,
    threshold: float,
    margin: float,
) -> Candidate | None:
    if label == "specified":
        return best_acceptance
    if label == "out_of_scope":
        return best_non_goal
    if (
        best_acceptance is not None
        and best_non_goal is not None
        and best_non_goal.score < threshold
        and best_non_goal.score - best_acceptance.score <= margin
    ):
        return best_acceptance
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
    attached: AttachedLine | None = None,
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
        attached=attached,
    )


def _prompt(
    item: Feedback,
    label: str,
    winner: Candidate | None,
    acceptance_score: float | None,
    non_goal_score: float | None,
    nearest: bool,
    attached: AttachedLine | None,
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
    if label == "needs_review" and winner is None:
        return (
            "Low confidence. A human should review before any agent edits code or spec.\n"
            "No page URL was provided, so no sentence was scored.\n"
            f"{header}"
        )
    if label == "unspecified" and winner is None and _signed_out_door(feedback_text(item)):
        return (
            f"Signed-out door. No active spec covers {page}.\n"
            f"{header}\n"
            "The note describes a redirect to login. "
            "Do not write a spec for it, and do not patch the code as if this were a bug."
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
    if nearest:
        spec_line = "Nearest sentence, not a decision.\n" + spec_line
    if label == "specified" and winner is not None:
        if winner.spec.implemented:
            job = (
                f"Bug against {winner.spec.spec_id} ({winner.spec.feature}).\n"
                f"The feedback matches this acceptance criterion:\n{winner.text}\n\n"
                f"{header}\n\n"
                "Fix the implementation so this criterion holds. "
                "Do not expand scope beyond the spec."
            )
        else:
            job = (
                f"Specified but not built for {winner.spec.spec_id} ({winner.spec.feature}).\n"
                f"The feedback matches this acceptance criterion:\n{winner.text}\n\n"
                f"{header}\n\n"
                "This behavior is specified and not built yet. Implement the criterion. "
                "Leave the current code alone until this slice exists, "
                "and do not expand scope beyond the spec."
            )
        return job
    if label == "out_of_scope" and winner is not None:
        extra = ""
        if attached is not None:
            extra = (
                f"\nAlso matches {attached.spec_id} ({attached.kind}): {attached.text}.\n"
                "That is a separate slice. Do not treat the excluded part as a bug."
            )
        return (
            f"Out of scope for {winner.spec.spec_id} ({winner.spec.feature}).\n"
            f"The feedback matches this non-goal:\n{winner.text}\n\n"
            f"{header}\n\n"
            "Do not treat this as a bug or a design gap. "
            "The spec explicitly excludes it."
            f"{extra}"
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
