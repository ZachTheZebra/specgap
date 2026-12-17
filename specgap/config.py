"""Find specgap.yaml and resolve paths against the directory that holds it."""

from pathlib import Path

import yaml

from specgap.models import AppConfig


def load_app_config(start: Path, config_file: Path | None = None) -> tuple[AppConfig, Path]:
    if config_file is not None:
        raw = _read_yaml(config_file)
        return AppConfig.model_validate(raw), config_file.parent.resolve()
    start = start.resolve()
    for directory in [start, *start.parents]:
        candidate = directory / "specgap.yaml"
        if candidate.is_file():
            return AppConfig.model_validate(_read_yaml(candidate)), directory
    return AppConfig(), start


def resolve_path(base: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return path


def _read_yaml(path: Path) -> dict:
    raw = yaml.safe_load(path.read_text()) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must be a YAML mapping")
    return raw
