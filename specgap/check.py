"""Fail CI when product code changes without a spec link."""

import re
import subprocess
from pathlib import Path

_MARKER = re.compile(r"Spec-Id:\s*([A-Za-z][A-Za-z0-9._-]*)")

# Feedback, specs, docs, and the widget are not product code.
_DENY_PREFIXES = (
    "specs/",
    "feedback/",
    "tests/",
    "docs/",
    ".github/",
    ".venv/",
    ".pytest_cache/",
    ".mypy_cache/",
    "dist/",
    "build/",
    "specgap/static/",
)
_DENY_NAMES = {
    "README.md",
    "SPEC_SCHEMA.md",
    "specgap.yaml",
    "pyproject.toml",
    "LICENSE",
    ".gitignore",
}


class CheckError(Exception):
    """The git workspace could not be inspected."""


def is_code(path: str, code_paths: list[str]) -> bool:
    norm = path.replace("\\", "/").lstrip("./")
    if norm.startswith(_DENY_PREFIXES) or ".egg-info" in norm:
        return False
    name = norm.rsplit("/", 1)[-1]
    if name in _DENY_NAMES or name.endswith(".pyc"):
        return False
    if not code_paths:
        return True
    return any(norm == prefix or norm.startswith(prefix + "/") for prefix in _prefixes(code_paths))


def is_spec_change(path: str) -> bool:
    norm = path.replace("\\", "/").lstrip("./")
    return norm.startswith("specs/") and norm.endswith((".yaml", ".yml"))


def check_linked_specs(
    root: Path,
    *,
    base: str | None,
    code_paths: list[str],
    spec_ids: set[str],
) -> list[str]:
    """Return human-readable failures. An empty list means the diff is linked."""
    names, blob = _changes(root, base)
    code = sorted(path for path in names if is_code(path, code_paths))
    if not code:
        return []
    if any(is_spec_change(path) for path in names):
        return []
    marked = set(_MARKER.findall(blob))
    if marked & spec_ids:
        return []
    if marked:
        unknown = ", ".join(sorted(marked - spec_ids))
        return [f"Spec-Id marker does not match a deposited spec: {unknown}"]
    listed = ", ".join(code)
    return [
        "code changed without a linked spec: "
        f"{listed}. Deposit or update a spec in the same change, "
        "or add Spec-Id: <existing-id> to the diff."
    ]


def git_root(start: Path) -> Path:
    try:
        output = _git(start, "rev-parse", "--show-toplevel")
    except CheckError:
        raise
    except FileNotFoundError as exc:
        raise CheckError("git is not installed") from exc
    return Path(output.strip())


def _prefixes(code_paths: list[str]) -> list[str]:
    return [path.strip("/").replace("\\", "/") for path in code_paths if path.strip("/")]


def _changes(root: Path, base: str | None) -> tuple[set[str], str]:
    names: set[str] = set()
    blobs: list[str] = []
    if base:
        names.update(_names(_git(root, "diff", "--name-only", f"{base}...HEAD")))
        blobs.append(_git(root, "diff", f"{base}...HEAD"))
        blobs.append(_git(root, "log", f"{base}..HEAD", "--format=%B"))
    status = _git(root, "status", "--porcelain", "-uall")
    for line in status.splitlines():
        path = _porcelain_path(line)
        if path:
            names.add(path)
            full = root / path
            if line.startswith("??") and full.is_file() and full.stat().st_size < 1_000_000:
                blobs.append(full.read_text(errors="replace"))
    blobs.append(_git(root, "diff", "HEAD"))
    return names, "\n".join(blobs)


def _names(output: str) -> list[str]:
    return [line.strip() for line in output.splitlines() if line.strip()]


def _porcelain_path(line: str) -> str | None:
    if len(line) < 4:
        return None
    path = line[3:].strip()
    if " -> " in path:
        path = path.split(" -> ", 1)[1].strip()
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        path = path[1:-1]
    return path or None


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise CheckError("git is not installed") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "failed"
        raise CheckError(f"git {' '.join(args)}: {detail}")
    return result.stdout
