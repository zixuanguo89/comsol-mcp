"""Error types and helpers for the COMSOL MCP server."""

from __future__ import annotations

import re
import traceback
from typing import Any


class ComsolMCPError(RuntimeError):
    """Base error for all failures surfaced to the MCP client."""

    def __init__(self, message: str, *, hint: str = "", code: str = "error", details: Any = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code
        self.details = details

    def to_dict(self) -> dict:
        data: dict[str, Any] = {"ok": False, "code": self.code, "error": self.message}
        if self.hint:
            data["hint"] = self.hint
        if self.details is not None:
            data["details"] = self.details
        return data


class NotStartedError(ComsolMCPError):
    def __init__(self, message: str = "COMSOL session is not running."):
        super().__init__(
            message,
            hint="Call session_start first (or enable autostart).",
            code="session_not_started",
        )


class ModelNotFoundError(ComsolMCPError):
    def __init__(self, ref: str, available: list[str] | None = None):
        super().__init__(
            f"Model '{ref}' was not found.",
            hint=f"Loaded models: {available}. Use model_list to inspect.",
            code="model_not_found",
            details={"available": available or []},
        )


class NodeNotFoundError(ComsolMCPError):
    def __init__(self, path: str, hint: str = ""):
        super().__init__(
            f"Model tree node '{path}' does not exist.",
            hint=hint or "Use tree_children / tree_find to browse the model tree.",
            code="node_not_found",
            details={"path": path},
        )


class PropertyError(ComsolMCPError):
    def __init__(self, message: str, *, path: str = "", available: list[str] | None = None):
        hint = "Call tree_properties on the node to see valid property names."
        if available:
            hint += f" Some properties here: {available[:40]}"
        super().__init__(message, hint=hint, code="property_error",
                         details={"path": path, "available": available or []})


class SelectionError(ComsolMCPError):
    def __init__(self, message: str, *, hint: str = ""):
        super().__init__(
            message,
            hint=hint or "Check entity numbers with geometry_entity_info / selection tools.",
            code="selection_error",
        )


class SolveError(ComsolMCPError):
    def __init__(self, message: str, *, hint: str = ""):
        super().__init__(
            message,
            hint=hint or "Check model problems with model_problems; inspect solver log with study_log.",
            code="solve_error",
        )


class ExportError(ComsolMCPError):
    def __init__(self, message: str, *, hint: str = ""):
        super().__init__(message, hint=hint, code="export_error")


_ERROR_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"No matching overloads", re.I),
     "JPype could not pick a Java overload. Pass a string for expressions "
     "(e.g. '300[K]'), an int for entity dimensions, and a list for arrays."),
    (re.compile(r"实体没有选择|no selection|Entity has no selection", re.I),
     "The feature has no selected entities. Use a named selection or an explicit entity list "
     "(geometry_entities can enumerate boundaries/domains)."),
    (re.compile(r"已存在具有给定名称的对象|already exists", re.I),
     "A node with that tag already exists. Use a different/unique tag, or inspect existing "
     "nodes with the matching *_list / tree_children tool."),
    (re.compile(r"服务器已被其他客户端使用|Server is in use by another client", re.I),
     "The COMSOL server already has a client connected. Do not share one COMSOL server "
     "between clients; start your own session (session_start) instead."),
    (re.compile(r"does not exist|不存在|未定义|ndefined", re.I),
     "Check tags/labels with the corresponding *_list tool. Tags and labels are different."),
    (re.compile(r"license|Licens|许可证|许可", re.I),
     "A required COMSOL module license may be missing. capabilities lists licensed products."),
    (re.compile(r"mesh.*fail|网格|Mesh.*error", re.I),
     "Mesh generation failed; check geometry validity (geom_validate/problems) and mesh sizes."),
    (re.compile(r"Singular matrix|singular|奇异", re.I),
     "The model may be under-constrained or have invalid material properties / boundary conditions."),
    (re.compile(r"Out of memory|内存不足|memory", re.I),
     "Memory exhausted; reduce mesh size / use fewer cores / enable out-of-core solver."),
    (re.compile(r"Unknown.*type|Unknown_physics|Operation_cannot_be_created|未知|无法识别|无效", re.I),
     "The requested feature/interface type is not valid for this context/dimension. "
     "Query *_catalog tools for valid type names."),
    (re.compile(r"收敛|converg|Failed to find|不收敛", re.I),
     "The solver did not converge. Try a coarser mesh, better initial values, ramping/continuation, "
     "or check that boundary conditions and material properties are physical."),
    (re.compile(r"无法创建|cannot be created|not.*valid.*context", re.I),
     "The feature cannot be created at this node/geometry dimension. Check the parent node "
     "(e.g. physics interface, geometry sequence) and the entity dimension."),
]


def friendly_hint(exc: BaseException) -> str:
    """Derive an actionable hint from a COMSOL/Java exception message."""
    text = str(exc)
    for pattern, hint in _ERROR_HINTS:
        if pattern.search(text):
            return hint
    return ""


def translate(exc: BaseException, *, context: str = "") -> ComsolMCPError:
    """Wrap an arbitrary exception into a ComsolMCPError with hint and short traceback."""
    if isinstance(exc, ComsolMCPError):
        return exc
    message = str(exc).strip() or exc.__class__.__name__
    # Strip Java stack noise: keep the first few meaningful lines.
    lines = [line for line in message.splitlines() if line.strip()]
    if len(lines) > 8:
        message = "\n".join(lines[:8]) + "\n..."
    hint = friendly_hint(exc)
    data = {
        "exception": exc.__class__.__name__,
        "traceback": traceback.format_exc(limit=8),
    }
    if context:
        message = f"{context}: {message}"
        data["context"] = context
    err = ComsolMCPError(message, hint=hint, code="comsol_error", details=data)
    return err
