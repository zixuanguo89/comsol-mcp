"""Low-level helpers for talking to COMSOL's Java clientapi through JPype.

COMSOL in client–server mode exposes ``com.comsol.clientapi.impl.*Client`` wrapper
objects instead of the direct ``com.comsol.model.*`` interfaces.  Those wrappers
have JPype overload ambiguities (notably ``set(String, int)`` vs ``set(String,
boolean)``), so every property write must go through :func:`jset`, which uses
MPh's battle-tested type casting helper.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

try:  # MPh provides robust Python -> Java and Java -> Python conversions.
    from mph.node import cast as _cast, get as _get
except Exception:  # pragma: no cover - only when mph is missing (server can still boot)
    _cast = None
    _get = None


# ---------------------------------------------------------------------------
# Java value conversion
# ---------------------------------------------------------------------------

def jcast(value: Any):
    """Cast a Python value to the right Java type (avoids overload ambiguity)."""
    if _cast is not None:
        return _cast(value)
    return value


def jset(java_node: Any, name: str, value: Any) -> None:
    """Set a property on a Java/COMSOL node with proper type casting."""
    java_node.set(name, jcast(value))


def jget(java_node: Any, name: str, default: Any = None) -> Any:
    """Get a property from a COMSOL node, returning JSON-safe Python values."""
    try:
        if _get is not None:
            return jsonify(_get(java_node, name))
        value = java_node.getString(name)
        return str(value)
    except Exception:
        if default is not None:
            return default
        raise


def try_jget(java_node: Any, name: str, default: Any = None) -> Any:
    try:
        return jget(java_node, name, default)
    except Exception:
        return default


def jprops(java_node: Any, sort: bool = True) -> dict[str, Any]:
    """Return all properties of a node as a JSON-safe dict (skip unreadable ones)."""
    if not hasattr(java_node, "properties"):
        return {}
    try:
        names = [str(n) for n in java_node.properties()]
    except Exception:
        return {}
    if sort:
        names.sort()
    out: dict[str, Any] = {}
    for name in names:
        try:
            out[name] = jget(java_node, name)
        except Exception:
            continue
    return out


def jcall(java_obj: Any, method: str, *args: Any) -> Any:
    """Call a Java method with automatic argument casting."""
    fn = getattr(java_obj, method)
    return fn(*[jcast(a) for a in args])


def jarray(values: Iterable[Any]) -> Any:
    return jcast(list(values))


def jstr(value: Any) -> str:
    """Safely render a Java string object as a Python str."""
    if value is None:
        return ""
    try:
        return str(value)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# JSON normalisation
# ---------------------------------------------------------------------------

def jsonify(value: Any, *, max_items: int = 10_000) -> Any:
    """Convert COMSOL/Java/numpy values into JSON-serialisable Python objects."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return _jsonify_array(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        v = float(value)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(value, (complex,)):
        return {"re": value.real, "im": value.imag}
    if isinstance(value, (list, tuple)):
        return [jsonify(v) for v in value[:max_items]]
    if isinstance(value, dict):
        return {str(k): jsonify(v) for k, v in value.items()}
    # Java objects
    cls = value.__class__
    module = getattr(cls, "__module__", "")
    name = getattr(cls, "__name__", "")
    if "jpype" in module or "java" in module or "com.comsol" in str(cls):
        text = jstr(value)
        return text if text else None
    try:
        if hasattr(value, "tolist"):
            return jsonify(value.tolist())
    except Exception:
        pass
    return jstr(value)


def _jsonify_array(value: np.ndarray) -> Any:
    value = np.asarray(value)
    if value.dtype.kind == "c":
        return [{"re": float(v.real), "im": float(v.imag)} for v in value.ravel()]
    if value.dtype.kind in "biuf":
        if value.ndim == 1:
            return [None if (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else float(x) if value.dtype.kind == "f" else int(x)
                    for x in value.tolist()]
        return [[None if (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else float(x) if value.dtype.kind == "f" else int(x)
                 for x in row] for row in value.tolist()]
    return [[jsonify(x) for x in row] for row in value.tolist()] if value.ndim > 1 else [jsonify(x) for x in value.tolist()]


# ---------------------------------------------------------------------------
# COMSOL entity helpers
# ---------------------------------------------------------------------------

def tags_of(list_obj: Any) -> list[str]:
    """Return the tags of a COMSOL clientapi list object or MPh Node container."""
    try:
        return [jstr(t) for t in list_obj.tags()]
    except Exception:
        pass
    try:  # MPh Node
        return [node.tag() for node in list_obj.children() if node.tag()]
    except Exception:
        return []


def label_of(java_node: Any) -> str:
    try:
        return jstr(java_node.label())
    except Exception:
        return ""


def tag_of(java_node: Any) -> str:
    try:
        return jstr(java_node.tag())
    except Exception:
        return ""


def type_of(java_node: Any) -> str:
    for attr in ("getType", "type"):
        try:
            fn = getattr(java_node, attr)
            return jstr(fn() if callable(fn) else fn)
        except Exception:
            continue
    return ""


def exists(java_list: Any, tag: str) -> bool:
    try:
        return tag in [jstr(t) for t in java_list.tags()]
    except Exception:
        return False


def as_entity_list(value: Any) -> list[int]:
    """Coerce an entity selection into a plain list of ints."""
    if value is None:
        return []
    if isinstance(value, (int, np.integer)):
        return [int(value)]
    try:
        return [int(x) for x in value]
    except Exception:
        return []


def entity_list_of(selected: Any) -> list[int] | None:
    """Best-effort extraction of explicit entity numbers from a selection object."""
    if selected is None:
        return None
    return as_entity_list(selected)


def bbox_of(geom_sequence: Any) -> dict | None:
    try:
        bbox = geom_sequence.getBoundingBox()
        values = [float(bbox[i]) for i in range(6)] if hasattr(bbox, "__getitem__") else None
        if values:
            return {
                "xmin": values[0], "ymin": values[1], "zmin": values[2],
                "xmax": values[3], "ymax": values[4], "zmax": values[5],
            }
    except Exception:
        pass
    return None
