"""Typed specs, feedback, and the handoff an agent graph consumes."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

Classification = Literal["specified", "unspecified", "out_of_scope", "needs_review"]
Route = Literal["coding-agent", "design-agent", "human-review", "none"]
FeedbackStatus = Literal["new", "triaged", "resolved"]
FeedbackSource = Literal["human", "agent"]

ROUTES: dict[Classification, Route] = {
    "specified": "coding-agent",
    "unspecified": "design-agent",
    "out_of_scope": "none",
    "needs_review": "human-review",
}


def _normalize_pages(pages: list[str]) -> list[str]:
    cleaned = [page.strip() for page in pages]
    if any(not page for page in cleaned):
        raise ValueError("items must not be blank")
    normalized: list[str] = []
    for page in cleaned:
        if not page.startswith("/"):
            raise ValueError(f"page {page!r} must start with /")
        normalized.append(page if page == "/" else page.rstrip("/"))
    return normalized


class SpecLine(BaseModel):
    """One acceptance criterion or non-goal. A string in YAML uses the spec's pages."""

    text: str = Field(min_length=1)
    pages: list[str] | None = None

    @field_validator("text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("pages")
    @classmethod
    def line_pages(cls, pages: list[str] | None) -> list[str] | None:
        if pages is None:
            return None
        if not pages:
            raise ValueError("pages must not be empty")
        return _normalize_pages(pages)

    @model_serializer(mode="plain")
    def dump(self) -> str | dict[str, object]:
        if not self.pages:
            return self.text
        return {"text": self.text, "pages": self.pages}


def _as_line(value: object) -> object:
    if isinstance(value, SpecLine):
        return value
    if isinstance(value, str):
        return {"text": value}
    if isinstance(value, dict):
        return value
    raise ValueError("a line must be a string or a {text, pages} mapping")


class Spec(BaseModel):
    spec_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9._-]*$", min_length=1)
    agent: str = Field(min_length=1)
    feature: str = Field(min_length=1)
    intent: str = Field(min_length=1)
    acceptance_criteria: list[SpecLine] = Field(min_length=1)
    non_goals: list[SpecLine] = Field(min_length=1)
    source_files: list[str] = Field(default_factory=list)
    pages: list[str] = Field(min_length=1)
    implemented: bool | None = None
    created_at: datetime
    updated_at: datetime
    supersedes: str | None = None

    @field_validator("intent", "agent", "feature")
    @classmethod
    def strip_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("acceptance_criteria", "non_goals", mode="before")
    @classmethod
    def coerce_lines(cls, items: object) -> object:
        if not isinstance(items, list):
            return items
        return [_as_line(item) for item in items]

    @field_validator("source_files")
    @classmethod
    def strip_items(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip() for item in items]
        if any(not item for item in cleaned):
            raise ValueError("items must not be blank")
        return cleaned

    @field_validator("pages")
    @classmethod
    def page_prefixes(cls, pages: list[str]) -> list[str]:
        return _normalize_pages(pages)

    @field_validator("supersedes")
    @classmethod
    def strip_supersedes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def dates_in_order(self) -> "Spec":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at is earlier than created_at")
        if self.supersedes == self.spec_id:
            raise ValueError("a spec cannot supersede itself")
        if self.implemented is None:
            self.implemented = bool(self.source_files)
        return self


class AttachedLine(BaseModel):
    """The other slice of a note that also hit an exclusion."""

    spec_id: str
    kind: Literal["acceptance", "non_goal"]
    text: str
    score: float


class Handoff(BaseModel):
    feedback_id: str
    classification: Classification
    winning_spec_id: str | None = None
    winning_kind: Literal["acceptance", "non_goal"] | None = None
    winning_text: str | None = None
    score: float
    acceptance_score: float
    non_goal_score: float
    intent_score: float
    routed_to: Route
    prompt: str
    considered_specs: list[str] = Field(default_factory=list)
    attached: AttachedLine | None = None


class Feedback(BaseModel):
    feedback_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    screenshot: str | None = None
    page_url: str | None = None
    viewport: str | None = None
    persona: str | None = None
    context: str | None = None
    source: FeedbackSource = "human"
    agent_id: str | None = None
    probe_type: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    timestamp: datetime
    status: FeedbackStatus = "new"
    handoff: Handoff | None = None

    @field_validator("feedback_id")
    @classmethod
    def safe_id(cls, value: str) -> str:
        if value in {".", ".."} or "/" in value or "\\" in value:
            raise ValueError("feedback_id must be a single path segment")
        return value

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("description is required")
        return value

    @field_validator("context", "agent_id", "probe_type")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class RegistryConfig(BaseModel):
    path: str = "./specs"


class FeedbackConfig(BaseModel):
    path: str = "./feedback"


class EmbeddingConfig(BaseModel):
    provider: Literal["fastembed", "openai", "lexical"] = "fastembed"
    model: str = "BAAI/bge-small-en-v1.5"
    dimensions: int = 256


class CiConfig(BaseModel):
    """code_paths empty means every changed file outside the denylist is code."""

    code_paths: list[str] = Field(default_factory=list)


class AppConfig(BaseModel):
    registry: RegistryConfig = Field(default_factory=RegistryConfig)
    feedback: FeedbackConfig = Field(default_factory=FeedbackConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    threshold: float = 0.72
    review_band: float = 0.10
    ambiguity_margin: float = 0.05
    ci: CiConfig = Field(default_factory=CiConfig)

    @model_validator(mode="after")
    def bounds(self) -> "AppConfig":
        if not 0 < self.threshold < 1:
            raise ValueError("threshold must be between 0 and 1")
        if self.review_band < 0 or self.threshold - self.review_band < 0:
            raise ValueError("review_band must fit under the threshold")
        if self.ambiguity_margin < 0:
            raise ValueError("ambiguity_margin must be >= 0")
        if self.embedding.dimensions < 8:
            raise ValueError("embedding.dimensions must be >= 8")
        return self
