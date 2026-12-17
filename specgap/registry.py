"""Load, validate, and deposit immutable YAML specs."""

import hashlib
import json
from pathlib import Path

import yaml
from pydantic import ValidationError

from specgap.models import Spec

MANIFEST_NAME = "manifest.json"


class RegistryError(Exception):
    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("\n".join(errors))


def spec_paths(directory: Path) -> list[Path]:
    paths = [
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix in {".yaml", ".yml"}
    ]
    return sorted(paths, key=lambda path: path.name)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_manifest(directory: Path) -> dict[str, dict[str, str]]:
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        return {}
    try:
        raw = json.loads(manifest_path.read_text())
    except json.JSONDecodeError as exc:
        raise RegistryError([f"{MANIFEST_NAME} is not valid JSON"]) from exc
    specs = raw.get("specs", {})
    if not isinstance(specs, dict):
        raise RegistryError([f"{MANIFEST_NAME} field 'specs' must be an object"])
    return specs


def _write_manifest(directory: Path, specs: dict[str, dict[str, str]]) -> None:
    payload = {"specs": dict(sorted(specs.items()))}
    text = json.dumps(payload, indent=2) + "\n"
    (directory / MANIFEST_NAME).write_text(text)


def load_specs(directory: Path) -> list[Spec]:
    """Return deposited specs. Fails if a file was edited after deposit."""
    errors = validate_registry(directory)
    if errors:
        raise RegistryError(errors)
    specs: list[Spec] = []
    if not directory.is_dir():
        return specs
    for path in spec_paths(directory):
        specs.append(_parse_spec(path))
    return specs


def _parse_spec(path: Path) -> Spec:
    raw = yaml.safe_load(path.read_text())
    if not isinstance(raw, dict):
        raise RegistryError([f"{path.name} must be a YAML mapping"])
    try:
        return Spec.model_validate(raw)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        )
        raise RegistryError([f"{path.name}: {details}"]) from exc


def active_specs(specs: list[Spec]) -> list[Spec]:
    superseded = {spec.supersedes for spec in specs if spec.supersedes}
    return sorted(
        (spec for spec in specs if spec.spec_id not in superseded),
        key=lambda spec: spec.spec_id,
    )


def validate_registry(directory: Path) -> list[str]:
    """Schema, links, and immutability errors. Empty means the registry is usable."""
    if not directory.is_dir():
        return [f"spec directory does not exist: {directory}"]
    errors: list[str] = []
    parsed: list[tuple[Path, Spec]] = []
    for path in spec_paths(directory):
        try:
            spec = _parse_spec(path)
        except RegistryError as exc:
            errors.extend(exc.errors)
            continue
        if path.stem != spec.spec_id:
            errors.append(
                f"{path.name} declares spec_id {spec.spec_id}; the file name must match"
            )
        parsed.append((path, spec))

    if not parsed:
        manifest_path = directory / MANIFEST_NAME
        if (
            not spec_paths(directory)
            and manifest_path.is_file()
            and _read_manifest(directory)
        ):
            errors.append(f"{MANIFEST_NAME} lists specs but no spec files are present")
        return errors

    by_id: dict[str, Spec] = {}
    for path, spec in parsed:
        if spec.spec_id in by_id:
            errors.append(f"duplicate spec_id {spec.spec_id} ({path.name})")
        by_id[spec.spec_id] = spec

    superseded_by: dict[str, str] = {}
    for spec in by_id.values():
        if not spec.supersedes:
            continue
        if spec.supersedes not in by_id:
            errors.append(f"{spec.spec_id} supersedes missing spec {spec.supersedes}")
            continue
        prior = superseded_by.get(spec.supersedes)
        if prior:
            errors.append(
                f"{spec.spec_id} and {prior} both supersede {spec.supersedes}"
            )
        superseded_by[spec.supersedes] = spec.spec_id

    for spec in by_id.values():
        seen: set[str] = set()
        current: Spec | None = spec
        while current is not None and current.supersedes:
            if current.spec_id in seen:
                errors.append(f"supersedes cycle includes {current.spec_id}")
                break
            seen.add(current.spec_id)
            current = by_id.get(current.supersedes)

    if parsed:
        manifest = _read_manifest(directory)
        if not manifest and (directory / MANIFEST_NAME).is_file():
            errors.append(f"{MANIFEST_NAME} has no specs")
        seen_files = {path.name for path, _ in parsed}
        for path, spec in parsed:
            entry = manifest.get(spec.spec_id)
            digest = _sha256(path)
            if entry is None:
                errors.append(
                    f"{spec.spec_id} is not deposited. Run specgap deposit {path.name}"
                )
            elif entry.get("sha256") != digest or entry.get("file") != path.name:
                errors.append(
                    f"{spec.spec_id} changed after deposit. Specs are immutable; "
                    f"create a new spec_id with supersedes set to {spec.spec_id}"
                )
        for spec_id, entry in manifest.items():
            if entry.get("file") not in seen_files:
                errors.append(
                    f"manifest entry {spec_id} points at missing file {entry.get('file')}"
                )
    return list(dict.fromkeys(errors))


def deposit_spec(directory: Path, spec: Spec) -> Path:
    """Write a new spec. Refuses to overwrite an id that was already deposited."""
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{spec.spec_id}.yaml"
    manifest = _read_manifest(directory) if (directory / MANIFEST_NAME).is_file() else {}
    if spec.spec_id in manifest or destination.exists():
        raise RegistryError(
            [
                f"{spec.spec_id} is already deposited. "
                "Create a new spec_id and set supersedes."
            ]
        )
    if spec.supersedes:
        if spec.supersedes not in manifest:
            raise RegistryError(
                [f"{spec.spec_id} supersedes {spec.supersedes}, which is not deposited"]
            )
    body = yaml.safe_dump(
        spec.model_dump(mode="json", exclude_none=True),
        sort_keys=False,
        allow_unicode=True,
    )
    destination.write_text(body)
    manifest[spec.spec_id] = {"file": destination.name, "sha256": _sha256(destination)}
    _write_manifest(directory, manifest)
    errors = validate_registry(directory)
    if errors:
        destination.unlink(missing_ok=True)
        manifest.pop(spec.spec_id, None)
        if manifest:
            _write_manifest(directory, manifest)
        elif (directory / MANIFEST_NAME).exists():
            (directory / MANIFEST_NAME).unlink()
        raise RegistryError(errors)
    return destination
