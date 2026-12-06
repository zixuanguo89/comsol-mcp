"""Catalog of COMSOL node types, extracted from COMSOL's own completion databases.

The JSON files under ``comsol_mcp/catalogs`` are generated offline from
``<COMSOL>/data/completion/*.xml`` (see ``tools/build_catalogs.py``) and contain:

* physics interfaces per geometry dimension (932 interfaces, COMSOL 6.4),
* physics feature types with their default tag prefixes and descriptions
  (7343 feature types), plus the exact allowed feature types per interface,
* geometry feature types per dimension, mesh sequence types, study step types,
  plot group types, numerical/dataset/export/function types, solver features.

These catalogs let an agent discover valid type names *before* touching COMSOL,
which makes generic ``node_create``-style tools reliable.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_DIR = Path(__file__).parent / "catalogs"

_DIM_KEYS = {
    "1": "S1D", "1d": "S1D", "s1d": "S1D",
    "2": "S2D", "2d": "S2D", "s2d": "S2D",
    "3": "S3D", "3d": "S3D", "s3d": "S3D",
    "2daxi": "S2DAxi", "2daxisymmetric": "S2DAxi", "axi": "S2DAxi", "s2daxi": "S2DAxi",
    "1daxi": "S1DAxi", "s1daxi": "S1DAxi",
    "global": "Global", "0": "Global", "0d": "Global",
}


def dim_key(dimension: Any) -> str | None:
    """Normalise a dimension (2, '2D', 'axi', 3) to a catalog key."""
    if dimension is None:
        return None
    text = str(dimension).strip().lower().replace(" ", "").replace("-", "").replace("_", "")
    return _DIM_KEYS.get(text)


@lru_cache(maxsize=None)
def _load(name: str) -> Any:
    path = CATALOG_DIR / f"{name}_catalog.json"
    if not path.exists():
        return {} if name in ("geom", "mesh", "physics") else []
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Physics
# ---------------------------------------------------------------------------

def physics_interfaces(dimension: Any = None, query: str | None = None,
                       limit: int = 400) -> list[dict]:
    catalog = _load("physics")
    interfaces = catalog.get("interfaces", {})
    keys = [dim_key(dimension)] if dimension is not None else list(interfaces)
    keys = [k for k in keys if k]
    out: list[dict] = []
    query_l = (query or "").lower()
    for key in keys:
        for item in interfaces.get(key, []):
            if query_l and query_l not in item["type"].lower() and \
               query_l not in (item.get("descr") or "").lower():
                continue
            out.append({
                "type": item["type"],
                "tag_prefix": item.get("id"),
                "description": item.get("descr"),
                "dimension": key,
                "license": item.get("license"),
                "feature_count": len(item.get("features", [])),
            })
            if len(out) >= limit:
                return out
    return out


def physics_interface(interface: str, dimension: Any = None) -> dict | None:
    """Find an interface by type name (e.g. 'HeatTransfer') or description."""
    interfaces = _load("physics").get("interfaces", {})
    keys = [dim_key(dimension)] if dimension is not None else list(interfaces)
    name_l = interface.lower()
    for key in [k for k in keys if k]:
        for item in interfaces.get(key, []):
            if item["type"].lower() == name_l or item.get("id") == interface:
                return {**item, "dimension": key}
    return None


def physics_features(interface: str, dimension: Any = None,
                     query: str | None = None, limit: int = 500) -> list[dict]:
    """Return the feature types allowed inside a physics interface."""
    item = physics_interface(interface, dimension)
    if item is None:
        return []
    features = item.get("features", [])
    registry = {f["name"]: f for f in _load("physics").get("features", [])}
    query_l = (query or "").lower()
    out = []
    for name in features:
        meta = registry.get(name, {})
        if query_l and query_l not in name.lower() and query_l not in (meta.get("descr") or "").lower():
            continue
        out.append({
            "type": name,
            "tag_prefix": meta.get("id"),
            "description": meta.get("descr"),
        })
        if len(out) >= limit:
            break
    return out


def physics_feature_types(query: str | None = None, limit: int = 500) -> list[dict]:
    """Search the global physics feature-type registry."""
    registry = _load("physics").get("features", [])
    query_l = (query or "").lower()
    out = []
    for item in registry:
        if query_l and query_l not in item["name"].lower() and \
           query_l not in (item.get("descr") or "").lower():
            continue
        out.append({"type": item["name"], "tag_prefix": item.get("id"),
                    "description": item.get("descr")})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Geometry / mesh / study / results
# ---------------------------------------------------------------------------

def geometry_features(dimension: Any = None, query: str | None = None) -> list[dict]:
    catalog = _load("geom")
    keys = [dim_key(dimension)] if dimension is not None else list(catalog)
    query_l = (query or "").lower()
    out = []
    for key in [k for k in keys if k]:
        for item in catalog.get(key, []):
            if query_l and query_l not in item["type"].lower() and \
               query_l not in (item.get("descr") or "").lower():
                continue
            out.append({"type": item["type"], "tag_prefix": item.get("id"),
                        "description": item.get("descr"), "dimension": key})
    return out


def mesh_features(dimension: Any = None, query: str | None = None) -> list[dict]:
    catalog = _load("mesh")
    keys = [dim_key(dimension)] if dimension is not None else list(catalog)
    query_l = (query or "").lower()
    out = []
    for key in [k for k in keys if k]:
        for item in catalog.get(key, []):
            if query_l and query_l not in item["type"].lower() and \
               query_l not in (item.get("descr") or "").lower():
                continue
            out.append({"type": item["type"], "tag_prefix": item.get("id"),
                        "description": item.get("descr"), "dimension": key})
    return out


def study_features(query: str | None = None) -> list[dict]:
    query_l = (query or "").lower()
    out = []
    for item in _load("study"):
        if query_l and query_l not in item["type"].lower() and \
           query_l not in (item.get("descr") or "").lower():
            continue
        out.append({"type": item["type"], "tag_prefix": item.get("id"),
                    "description": item.get("descr")})
    return out


def plot_groups() -> list[dict]:
    return [{"type": i["type"], "description": i.get("descr")} for i in _load("plot")]


def plot_features(query: str | None = None, kind: str | None = None) -> list[dict]:
    """Plot features (Surface/Volume/...) and attribute features (Color/Deform/...)."""
    query_l = (query or "").lower()
    out = []
    for item in _load("plot_feature"):
        if kind and item.get("kind") != kind:
            continue
        if query_l and query_l not in item["type"].lower() and \
           query_l not in (item.get("descr") or "").lower():
            continue
        out.append({"type": item["type"], "tag_prefix": item.get("id"),
                    "description": item.get("descr"), "kind": item.get("kind")})
    return out


def numerical_types() -> list[str]:
    return [i["type"] for i in _load("numerical")]


def dataset_types() -> list[str]:
    return [i["type"] for i in _load("dataset")]


def export_types() -> list[str]:
    return [i["type"] for i in _load("export")]


def function_types() -> list[str]:
    return [i["type"] for i in _load("func")]


def solver_features() -> list[str]:
    return [i["type"] for i in _load("sol")]


def common_features() -> list[str]:
    return [i["type"] for i in _load("common")]


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

def summary() -> dict:
    physics = _load("physics")
    interfaces = physics.get("interfaces", {})
    features = physics.get("features", [])
    geom = _load("geom")
    mesh = _load("mesh")
    return {
        "physics_interfaces": sum(len(v) for v in interfaces.values()),
        "physics_interfaces_by_dim": {k: len(v) for k, v in interfaces.items()},
        "physics_feature_types": len(features),
        "geometry_features_by_dim": {k: len(v) for k, v in geom.items()},
        "mesh_features_by_dim": {k: len(v) for k, v in mesh.items()},
        "study_features": len(_load("study")),
        "plot_groups": len(_load("plot")),
        "plot_features": len(_load("plot_feature")),
        "numerical_types": len(_load("numerical")),
        "dataset_types": len(_load("dataset")),
        "export_types": len(_load("export")),
        "function_types": len(_load("func")),
        "solver_features": len(_load("sol")),
    }
