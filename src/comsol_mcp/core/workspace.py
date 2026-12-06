"""Artifact workspace helpers: run directories, unique file names, path safety."""

from __future__ import annotations

import re
import time
from pathlib import Path

from ..config import settings as global_settings

_SAFE = re.compile(r"[^A-Za-z0-9_.\-]+")


def sanitize(name: str, default: str = "item", max_length: int = 60) -> str:
    """Turn arbitrary text into a filesystem-safe stem."""
    stem = _SAFE.sub("_", (name or "").strip()).strip("._-")
    return (stem or default)[:max_length]


def run_dir(model: str | None = None, kind: str = "run") -> Path:
    """Create (and return) a timestamped artifact directory for one operation."""
    settings = global_settings()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = Path(settings.artifact_root)
    if model:
        base = base / sanitize(model)
    stem = f"{stamp}_{sanitize(kind)}"
    path = base / stem
    base.mkdir(parents=True, exist_ok=True)
    counter = 1
    while path.exists():
        path = base / f"{stem}_{counter}"
        counter += 1
        if counter > 10_000:  # pragma: no cover - absurd guard
            raise RuntimeError(f"Could not allocate a unique run directory in {base}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def unique_path(directory: str | Path, stem: str, ext: str = "") -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    ext = ext if not ext or ext.startswith(".") else f".{ext}"
    candidate = directory / f"{sanitize(stem)}{ext}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{sanitize(stem)}_{counter}{ext}"
        counter += 1
    return candidate


def resolve_output(path: str | None, *, directory: str | Path | None, stem: str, ext: str) -> Path:
    """Resolve a user-supplied output path or generate one inside ``directory``."""
    if path:
        target = Path(path).expanduser()
        if not target.is_absolute():
            base = Path(directory) if directory else Path(global_settings().artifact_root)
            target = base / target
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    base = Path(directory) if directory else Path(global_settings().artifact_root)
    return unique_path(base, stem, ext)


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def describe_file(path: str | Path) -> dict:
    p = Path(path)
    data = {"path": str(p), "exists": p.exists()}
    if p.exists():
        data["size"] = p.stat().st_size
        data["suffix"] = p.suffix
    return data
