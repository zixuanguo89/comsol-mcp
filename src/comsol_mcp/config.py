"""Configuration for the COMSOL MCP server.

All settings can be supplied through environment variables (prefix ``COMSOL_MCP_``)
or through a JSON settings file whose path is given by ``COMSOL_MCP_CONFIG``.
Sensible defaults are derived from the local COMSOL installation through MPh.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


def _env(name: str, default: Any = None) -> Any:
    value = os.environ.get(name)
    return default if value is None or value == "" else value


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError, TypeError):
        return default


def detect_comsol_root() -> str | None:
    """Best-effort discovery of the COMSOL installation root."""
    env = os.environ.get("COMSOL_MCP_COMSOL_ROOT") or os.environ.get("COMSOL_ROOT")
    if env and Path(env).exists():
        return env
    try:  # MPh knows how to find installed COMSOL versions.
        from mph import discovery
        backend = discovery.backend()
        return str(Path(backend["root"]).parent.parent)
    except Exception:
        pass
    candidates = [
        Path(r"C:\Program Files\COMSOL\COMSOL64"),
        Path(r"C:\Program Files\COMSOL\COMSOL63"),
        Path(r"C:\Program Files\COMSOL\COMSOL62"),
        Path(r"C:\Program Files\COMSOL\COMSOL61"),
        Path(r"C:\Program Files\COMSOL\COMSOL60"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


@dataclass
class Settings:
    """Runtime settings for the MCP server."""

    # --- COMSOL / MPh -----------------------------------------------------
    comsol_root: str | None = None
    version: str | None = None          # e.g. "6.4"; None = latest installed
    cores: int = 0                      # 0 = all cores
    session_mode: str = "client-server"  # client-server | stand-alone
    server_port: int = 0                 # 0 = random free port
    server_multi: bool = False
    start_timeout: int = 180             # seconds to wait for COMSOL start-up
    connect_host: str = "localhost"
    autostart: bool = True               # start COMSOL on first tool use
    keep_alive: bool = False             # keep COMSOL server after MCP exits (default: clean up)

    # --- Workspace --------------------------------------------------------
    workdir: str = ""                    # default: <cwd>/comsol_workspace
    artifact_root: str = ""              # default: <workdir>/artifacts
    model_root: str = ""                 # default: <workdir>/models
    scratch_root: str = ""               # default: <workdir>/.scratch
    max_output_items: int = 400          # cap for long lists returned to LLM
    snapshot_before_mutate: bool = False  # auto snapshot before destructive ops

    # --- Behaviour --------------------------------------------------------
    log_level: str = "INFO"
    log_file: str = ""                   # default: <workdir>/logs/comsol_mcp.log
    solve_timeout: int = 0               # 0 = no timeout for study solves
    default_plot_dpi: int = 150
    default_image_width: int = 1200
    default_image_height: int = 900
    animation_fps: int = 12
    ffmpeg_path: str = ""
    tool_profile: str = "full"           # full | compact | minimal | custom
    tool_allow: list = field(default_factory=list)  # custom profile: exact names or prefixes
    tool_deny: list = field(default_factory=list)

    # --- misc -------------------------------------------------------------
    extra: dict = field(default_factory=dict)

    # -- derived paths -----------------------------------------------------
    def resolve_paths(self) -> "Settings":
        if not self.workdir:
            env_work = _env("COMSOL_MCP_WORKDIR")
            self.workdir = env_work or str(Path.cwd() / "comsol_workspace")
        work = Path(self.workdir).expanduser().resolve()
        self.workdir = str(work)
        self.artifact_root = str(Path(self.artifact_root or work / "artifacts").resolve())
        self.model_root = str(Path(self.model_root or work / "models").resolve())
        self.scratch_root = str(Path(self.scratch_root or work / ".scratch").resolve())
        self.log_file = str(Path(self.log_file or work / "logs" / "comsol_mcp.log").resolve())
        for directory in (self.artifact_root, self.model_root, self.scratch_root, str(Path(self.log_file).parent)):
            Path(directory).mkdir(parents=True, exist_ok=True)
        if not self.comsol_root:
            self.comsol_root = detect_comsol_root()
        if not self.ffmpeg_path:
            self.ffmpeg_path = shutil.which("ffmpeg") or ""
        return self

    def to_dict(self) -> dict:
        data = asdict(self)
        return data


def load_settings(path: str | Path | None = None) -> Settings:
    """Load settings from a JSON file (if given) merged with environment values."""
    settings = Settings()
    config_path = path or _env("COMSOL_MCP_CONFIG")
    if config_path and Path(config_path).exists():
        try:
            data = json.loads(Path(config_path).read_text(encoding="utf-8"))
            for key, value in data.items():
                if hasattr(settings, key):
                    setattr(settings, key, value)
                else:
                    settings.extra[key] = value
        except Exception as exc:  # pragma: no cover - defensive
            print(f"[comsol-mcp] failed to read config {config_path}: {exc}", file=sys.stderr)

    # environment overrides
    env_map = {
        "comsol_root": ("COMSOL_MCP_COMSOL_ROOT", str),
        "version": ("COMSOL_MCP_VERSION", str),
        "cores": ("COMSOL_MCP_CORES", int),
        "session_mode": ("COMSOL_MCP_SESSION_MODE", str),
        "server_port": ("COMSOL_MCP_SERVER_PORT", int),
        "connect_host": ("COMSOL_MCP_CONNECT_HOST", str),
        "workdir": ("COMSOL_MCP_WORKDIR", str),
        "artifact_root": ("COMSOL_MCP_ARTIFACT_ROOT", str),
        "model_root": ("COMSOL_MCP_MODEL_ROOT", str),
        "log_level": ("COMSOL_MCP_LOG_LEVEL", str),
        "log_file": ("COMSOL_MCP_LOG_FILE", str),
        "ffmpeg_path": ("COMSOL_MCP_FFMPEG", str),
        "start_timeout": ("COMSOL_MCP_START_TIMEOUT", int),
        "solve_timeout": ("COMSOL_MCP_SOLVE_TIMEOUT", int),
        "max_output_items": ("COMSOL_MCP_MAX_OUTPUT_ITEMS", int),
    }
    for attr, (env_name, caster) in env_map.items():
        raw = os.environ.get(env_name)
        if raw:
            try:
                setattr(settings, attr, caster(raw))
            except (TypeError, ValueError):
                pass
    bool_map = {
        "autostart": "COMSOL_MCP_AUTOSTART",
        "keep_alive": "COMSOL_MCP_KEEP_ALIVE",
        "server_multi": "COMSOL_MCP_SERVER_MULTI",
        "snapshot_before_mutate": "COMSOL_MCP_SNAPSHOT_BEFORE_MUTATE",
    }
    for attr, env_name in bool_map.items():
        if env_name in os.environ:
            setattr(settings, attr, _env_bool(env_name, getattr(settings, attr)))
    if os.environ.get("COMSOL_MCP_TOOL_PROFILE"):
        settings.tool_profile = os.environ["COMSOL_MCP_TOOL_PROFILE"].strip().lower()
    for env_name, attr in (("COMSOL_MCP_TOOL_ALLOW", "tool_allow"),
                           ("COMSOL_MCP_TOOL_DENY", "tool_deny")):
        raw = os.environ.get(env_name)
        if raw:
            setattr(settings, attr, [part.strip() for part in raw.split(",") if part.strip()])
    return settings.resolve_paths()


SETTINGS: Settings | None = None


def settings() -> Settings:
    """Return the process-wide settings singleton."""
    global SETTINGS
    if SETTINGS is None:
        SETTINGS = load_settings()
    return SETTINGS


def temp_dir(prefix: str = "comsol_mcp_") -> Path:
    """Create a temporary directory inside the configured scratch root."""
    base = Path(settings().scratch_root)
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base))
