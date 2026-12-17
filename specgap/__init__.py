"""Match tester feedback against deposited specs and route a handoff."""

__version__ = "0.1.0"

from specgap.feedback_store import ingest_feedback, load_feedback
from specgap.matcher import classify_feedback
from specgap.registry import deposit_spec, load_specs, validate_registry

__all__ = [
    "classify_feedback",
    "deposit_spec",
    "ingest_feedback",
    "load_feedback",
    "load_specs",
    "validate_registry",
]
