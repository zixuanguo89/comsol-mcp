"""Shared application context and helpers for all tool modules."""

from __future__ import annotations

import json
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import Settings, settings as load_settings
from ..errors import ComsolMCPError, translate
from ..core.executor import ComsolExecutor, Job, JobManager
from ..core.models import ModelManager
from ..core.session import SessionManager


@dataclass
class App:
    """Holds the process-wide COMSOL session, model registry, executor and jobs."""

    settings: Settings
    session: SessionManager
    executor: ComsolExecutor
    jobs: JobManager
    models: ModelManager
    started: float = field(default_factory=time.time)

    @classmethod
    def create(cls, settings: Settings | None = None) -> "App":
        settings = settings or load_settings()
        session = SessionManager(settings)
        executor = ComsolExecutor()
        return cls(
            settings=settings,
            session=session,
            executor=executor,
            jobs=JobManager(executor),
            models=ModelManager(session),
        )


APP: App | None = None


def init_app(settings: Settings | None = None) -> App:
    global APP
    APP = App.create(settings)
    return APP


def app() -> App:
    global APP
    if APP is None:
        APP = App.create()
    return APP


# ---------------------------------------------------------------------------
# Response helpers
# ---------------------------------------------------------------------------

def _json_default(value: Any):
    from pathlib import Path
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "tolist"):
        try:
            return value.tolist()
        except Exception:
            pass
    return str(value)


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=_json_default, separators=(",", ":"))


def ok(data: Any = None, **extra: Any) -> str:
    payload: dict[str, Any] = {"ok": True}
    if isinstance(data, dict):
        payload.update(data)
    elif data is not None:
        payload["result"] = data
    payload.update(extra)
    return dumps(payload)


def error(exc: BaseException, *, context: str = "") -> str:
    err = translate(exc, context=context)
    return dumps(err.to_dict())


def run_tool(fn: Callable[[], Any], *, context: str = "", include_elapsed: bool = True) -> str:
    """Execute ``fn`` (on the COMSOL thread) and return a JSON response string."""
    import time as _time
    t0 = _time.perf_counter()
    try:
        data = app().executor.call(fn)
        payload: dict[str, Any] = {"ok": True}
        if isinstance(data, dict):
            payload.update(data)
        elif data is not None:
            payload["result"] = data
        if include_elapsed:
            payload["elapsed_ms"] = round((_time.perf_counter() - t0) * 1000, 1)
        return dumps(payload)
    except BaseException as exc:  # noqa: BLE001 - converted to structured error
        payload = translate(exc, context=context).to_dict()
        if include_elapsed:
            payload["elapsed_ms"] = round((_time.perf_counter() - t0) * 1000, 1)
        return dumps(payload)


def run_collect(fn: Callable[[], Any]) -> Any:
    """Execute on the COMSOL thread and return the raw Python value."""
    return app().executor.call(fn)


def require_session() -> "Any":
    return app().session.ensure()


def model_of(ref: str | None = None):
    """Return the MPh model for ``ref`` (or the current model)."""
    return app().models.get(ref)


def try_call(fn: Callable[[], Any], default: Any = None) -> Any:
    try:
        return fn()
    except Exception:
        return default


def short_exc(exc: BaseException, limit: int = 400) -> str:
    text = str(exc).strip()
    return text[:limit] if len(text) > limit else text


# ---------------------------------------------------------------------------
# Tool registration helper
# ---------------------------------------------------------------------------

def add_tool(server: Any, fn: Callable[..., Any], *, name: str | None = None,
             description: str | None = None, title: str | None = None) -> None:
    """Register a sync function as an MCP tool with text-JSON output."""
    doc = description or (fn.__doc__ or "").strip()
    server.add_tool(fn, name=name or fn.__name__, title=title, description=doc,
                    structured_output=False)


def register_module(server: Any, module_register: Callable[..., None], *args: Any) -> None:
    module_register(server, *args)
