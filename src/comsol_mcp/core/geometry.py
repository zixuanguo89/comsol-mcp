"""Helpers for building and inspecting COMSOL geometry sequences.

This module contains the reusable logic behind the ``geom_*`` MCP tools:

* resolving components / geometry sequences from a model,
* creating features with catalog validation and friendly errors,
* setting feature properties with the right Java types,
* building a sequence and reporting problems,
* counting entities / bounding boxes / per-entity information,
* measurements on the finalized geometry (``Component.measure()``),
* resolving geometry-sequence selection features to global entity numbers,
* geometry import / export.

Only ``jcast``/``jset`` are used for property writes, because COMSOL's
clientapi wrappers have ambiguous ``set`` overloads (e.g. ``int`` vs
``boolean``) that break when raw Python values are passed.
"""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Iterable

from .. import catalog
from ..errors import (
    ComsolMCPError,
    PropertyError,
    SelectionError,
    translate,
)
from .jutil import (
    jcast,
    jget,
    jset,
    jstr,
    jsonify,
)

#: Human readable names of geometry entity dimensions (0..3).
DIM_LABELS = {0: "points", 1: "edges", 2: "boundaries", 3: "domains"}

#: Automatic feature appended by COMSOL at the end of every geometry sequence.
_FINALIZE_TAGS = {"fin"}

#: Geometry export type aliases accepted by users -> COMSOL GeomExport type.
_EXPORT_TYPES = {
    "stl": "stlbin",
    "stlbin": "stlbin",
    "stl_bin": "stlbin",
    "stlbinary": "stlbin",
    "stlascii": "stlascii",
    "stltext": "stlascii",
    "step": "step",
    "stp": "step",
    "iges": "iges",
    "igs": "iges",
    "dxf": "dxf",
    "acis": "acisbin",
    "acisbin": "acisbin",
    "acisascii": "acisascii",
    "sat": "acisascii",
    "sab": "acisbin",
    "parasolid": "parasolidbin",
    "parasolidbin": "parasolidbin",
    "parasolidascii": "parasolidascii",
    "nativebin": "nativebin",
    "nativeascii": "nativeascii",
    "mphbin": "nativebin",
    "mphtxt": "nativeascii",
}

_EXPORT_EXTENSIONS = {
    "stlbin": ".stl",
    "stlascii": ".stl",
    "step": ".step",
    "iges": ".iges",
    "dxf": ".dxf",
    "acisbin": ".sab",
    "acisascii": ".sat",
    "parasolidbin": ".x_b",
    "parasolidascii": ".x_t",
    "nativebin": ".mphbin",
    "nativeascii": ".mphtxt",
}


# ---------------------------------------------------------------------------
# Resolution helpers
# ---------------------------------------------------------------------------

def model_of(app, model: str | None = None):
    """Return the MPh model for ``model`` (or the current model)."""
    return app.models.get(model)


def component_of(jm, component: str | None = None):
    """Resolve a component node of a clientapi model."""
    comps = jm.component()
    tags = [jstr(t) for t in comps.tags()]
    if not tags:
        raise ComsolMCPError(
            "The model has no components, so it has no geometry.",
            hint="Create one with model_create (it adds comp1/geom1).",
            code="no_component",
        )
    tag = component or tags[0]
    if tag not in tags:
        raise ComsolMCPError(
            f"Component '{tag}' was not found.",
            hint=f"Available components: {tags}.",
            code="component_not_found",
            details={"available": tags},
        )
    return comps.get(tag)


def geometry_tags(jm) -> list[dict]:
    """List ``{component, geometry}`` pairs for every geometry sequence."""
    out: list[dict] = []
    comps = jm.component()
    for ctag in [jstr(t) for t in comps.tags()]:
        comp = comps.get(ctag)
        try:
            gtags = [jstr(t) for t in comp.geom().tags()]
        except Exception:
            continue
        for gtag in gtags:
            out.append({"component": ctag, "geometry": gtag})
    return out


def resolve_geometry(app, model: str | None = None, geometry: str = "geom1",
                     component: str | None = None):
    """Resolve ``(model, java_model, component, geom, geom_tag)``.

    Raises an actionable error listing available geometry sequences when the
    tag does not exist.
    """
    m = model_of(app, model)
    jm = m.java
    pairs = geometry_tags(jm)
    available = [p["geometry"] for p in pairs]
    if not available:
        raise ComsolMCPError(
            "The model has no geometry sequence.",
            hint="Create one with geom_create (e.g. geometry='geom1', dimension=3).",
            code="no_geometry",
        )
    if geometry not in available:
        raise ComsolMCPError(
            f"Geometry sequence '{geometry}' was not found.",
            hint=f"Available geometry sequences: {available}. Use geom_create to add one.",
            code="geometry_not_found",
            details={"available": available},
        )
    comp_tag = component
    if comp_tag is None:
        for pair in pairs:
            if pair["geometry"] == geometry:
                comp_tag = pair["component"]
                break
    comp = component_of(jm, comp_tag)
    try:
        geom = jm.geom(geometry)
    except Exception:  # pragma: no cover - fallback for unusual component scoping
        geom = comp.geom(geometry)
    return m, jm, comp, geom, geometry


def create_geometry(app, model: str | None = None, component: str | None = None,
                    geometry: str = "geom1", dimension: Any = 3,
                    axisymmetric: bool = False) -> dict:
    """Create a new geometry sequence on a component."""
    m = model_of(app, model)
    jm = m.java
    comps = jm.component()
    comp_tags = [jstr(t) for t in comps.tags()]
    if not comp_tags:
        raise ComsolMCPError(
            "The model has no components; create one with model_create first.",
            code="no_component",
        )
    comp_tag = component or comp_tags[0]
    if comp_tag not in comp_tags:
        raise ComsolMCPError(
            f"Component '{comp_tag}' was not found.",
            hint=f"Available components: {comp_tags}.",
            code="component_not_found",
        )
    existing = [p["geometry"] for p in geometry_tags(jm)]
    if geometry in existing:
        raise ComsolMCPError(
            f"A geometry sequence with tag '{geometry}' already exists.",
            hint=f"Pick a unique tag, e.g. 'geom{len(existing) + 1}'. Existing: {existing}.",
            code="geometry_exists",
            details={"existing": existing},
        )
    text = str(dimension).strip().lower()
    dim = int(dimension) if str(dimension).strip().isdigit() else 3
    if "axi" in text:
        dim = 2
        axisymmetric = True
    if dim not in (1, 2, 3):
        raise ComsolMCPError(
            f"Unsupported geometry dimension '{dimension}'.",
            hint="Use 1, 2, 3, or '2Daxi' for an axisymmetric 2D geometry.",
            code="bad_dimension",
        )
    comp = comps.get(comp_tag)
    try:
        geom = comp.geom().create(geometry, jcast(int(dim)))
    except Exception as exc:
        raise translate(exc, context=f"Creating geometry '{geometry}' (dim {dim}) on {comp_tag}") from exc
    if axisymmetric:
        try:
            geom.axisymmetric(jcast(True))
        except Exception as exc:
            raise translate(exc, context="Enabling axisymmetric geometry") from exc
    return {
        "component": comp_tag,
        "geometry": geometry,
        "dimension": dim,
        "axisymmetric": bool(axisymmetric),
        "workspace": {"sdim": int(geom.getSDim())},
    }


# ---------------------------------------------------------------------------
# Feature helpers
# ---------------------------------------------------------------------------

def feature_tags(geom) -> list[str]:
    """All feature tags of a geometry sequence (including the Finalize feature)."""
    return [jstr(t) for t in geom.feature().tags()]


def user_feature_tags(geom) -> list[str]:
    """Feature tags without the automatic Finalize (``fin``) feature."""
    return [t for t in feature_tags(geom) if t not in _FINALIZE_TAGS]


def get_feature(geom, tag: str):
    """Return the geometry feature with ``tag`` or raise with available tags."""
    tags = feature_tags(geom)
    if tag not in tags:
        raise ComsolMCPError(
            f"Geometry feature '{tag}' was not found.",
            hint=f"Available features: {tags}. Use geom_list to inspect the sequence.",
            code="feature_not_found",
            details={"available": tags},
        )
    return geom.feature(tag)


def feature_info(feature) -> dict:
    """Small JSON-safe description of a geometry feature."""
    info: dict[str, Any] = {
        "tag": jstr(feature.tag()),
        "label": jstr(feature.label()),
    }
    for attr in ("getType", "type"):
        try:
            fn = getattr(feature, attr)
            value = fn() if callable(fn) else fn
            if value is not None:
                info["type"] = jstr(value)
                break
        except Exception:
            continue
    try:
        info["active"] = bool(feature.isActive())
    except Exception:
        info["active"] = None
    try:
        info["buildtime_ms"] = int(feature.getInt("buildtime"))
    except Exception:
        pass
    return info


def list_features(geom) -> list[dict]:
    """List user features of a geometry sequence in build order."""
    out: list[dict] = []
    for tag in feature_tags(geom):
        try:
            out.append(feature_info(get_feature(geom, tag)))
        except Exception:
            out.append({"tag": tag, "label": "", "type": None})
    return out


def _catalog_entries(dimension: int) -> list[dict]:
    return catalog.geometry_features(dimension)


def valid_feature_types(geom) -> list[dict]:
    """Catalog entries valid for this geometry's space dimension."""
    sdim = int(geom.getSDim())
    entries = _catalog_entries(sdim)
    entries = entries + [{"type": "CumulativeSelection", "tag_prefix": "csel",
                          "description": "Cumulative selection (not a feature; use geom_selection_actions)"}]
    return entries


def _canonical_type(geom, feature_type: str) -> tuple[str, dict | None]:
    """Match ``feature_type`` case-insensitively against the catalog."""
    text = (feature_type or "").strip()
    entries = _catalog_entries(int(geom.getSDim()))
    by_lower = {entry["type"].lower(): entry for entry in entries}
    if text.lower() in by_lower:
        entry = by_lower[text.lower()]
        return entry["type"], entry
    names = [entry["type"] for entry in entries]
    close = difflib.get_close_matches(text, names, n=8, cutoff=0.55)
    hint = (
        f"Valid geometry feature types for a {int(geom.getSDim())}D geometry "
        f"include: {names[:40]}{' ...' if len(names) > 40 else ''}."
    )
    if close:
        hint = f"Did you mean {close}? " + hint
    raise ComsolMCPError(
        f"Unknown geometry feature type '{feature_type}'.",
        hint=hint + " Use catalog_geometry_types to browse.",
        code="unknown_feature_type",
        details={"suggestions": close, "dimension": int(geom.getSDim())},
    )


def next_tag(geom, feature_type: str, prefix: str | None = None) -> str:
    """Propose a free feature tag (e.g. ``blk3``) based on the catalog prefix."""
    _, entry = _canonical_type(geom, feature_type)
    base = prefix or (entry or {}).get("tag_prefix") or feature_type.lower()[:4]
    existing = set(feature_tags(geom))
    index = 1
    while f"{base}{index}" in existing:
        index += 1
    return f"{base}{index}"


def create_feature(geom, feature_type: str, tag: str | None = None,
                   label: str | None = None):
    """Create a geometry feature with catalog validation."""
    canonical, _ = _canonical_type(geom, feature_type)
    use_tag = tag or next_tag(geom, canonical)
    if use_tag in feature_tags(geom):
        raise ComsolMCPError(
            f"A geometry feature with tag '{use_tag}' already exists.",
            hint="Use a different tag or inspect with geom_list / geom_get_properties.",
            code="feature_exists",
        )
    try:
        feature = geom.create(use_tag, canonical)
    except Exception as exc:
        raise translate(
            exc,
            context=(f"Creating {canonical} feature '{use_tag}' in geometry "
                     f"'{jstr(geom.tag())}'"),
        ) from exc
    if label:
        try:
            feature.label(label)
        except Exception:
            pass
    return feature, canonical


def _value_type(feature, name: str) -> str | None:
    try:
        return jstr(feature.getValueType(name))
    except Exception:
        return None


def coerce_property_value(feature, name: str, value: Any) -> Any:
    """Coerce a JSON value to the type COMSOL expects for property ``name``."""
    value_type = _value_type(feature, name)
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        items = list(value)
        if items and all(isinstance(item, bool) for item in items):
            return ["on" if item else "off" for item in items]
        return items
    if isinstance(value, bool):
        if value_type == "string":
            return "on" if value else "off"
        return value
    if value_type == "string":
        return value if isinstance(value, str) else str(value)
    if value_type == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if value_type == "boolean":
        return bool(value)
    return value


def apply_properties(feature, properties: dict[str, Any] | None) -> dict[str, Any]:
    """Set a dict of properties on a feature via :func:`jset`.

    Unknown property names raise an actionable error listing the available
    property names and close matches.
    """
    applied: dict[str, Any] = {}
    for name, raw in (properties or {}).items():
        if raw is None:
            continue
        value = coerce_property_value(feature, name, raw)
        try:
            jset(feature, name, value)
        except Exception as exc:
            available = _feature_property_names(feature)
            close = difflib.get_close_matches(str(name), available, n=6, cutoff=0.5)
            hint = f"Available properties include: {available[:60]}."
            if close:
                hint = f"Did you mean {close}? " + hint
            raise PropertyError(
                f"Could not set property '{name}' on feature '{jstr(feature.tag())}': "
                f"{str(exc).strip().splitlines()[0] if str(exc).strip() else exc}",
                path=f"geometry/{jstr(feature.tag())}",
                available=available,
            ) from exc
        applied[name] = jsonify(value)
    return applied


def _feature_property_names(feature) -> list[str]:
    try:
        return sorted(jstr(p) for p in feature.properties())
    except Exception:
        return []


def has_property(feature, name: str) -> bool:
    """Return True if the feature exposes a settable property ``name``."""
    try:
        feature.getValueType(name)
        return True
    except Exception:
        return False


def filter_supported_properties(feature, properties: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Split ``properties`` into (supported, skipped) based on the feature schema.

    Used for computed/convenience properties (e.g. ``displz`` does not exist in a
    2D geometry); user supplied property dicts are still validated strictly.
    """
    supported: dict[str, Any] = {}
    skipped: list[str] = []
    for name, value in properties.items():
        if value is None:
            continue
        if has_property(feature, name):
            supported[name] = value
        else:
            skipped.append(name)
    return supported, skipped


def set_object_selection(feature, selection_name: str, objects: Iterable[str]) -> list[str]:
    """Set a whole-object geometry selection on a feature (``selection.set(String[])``)."""
    names = [jstr(name) for name in objects]
    if not names:
        return []
    try:
        feature.selection(selection_name).set(jcast(names))
    except Exception as exc:
        raise SelectionError(
            f"Could not select objects {names} for selection '{selection_name}': "
            f"{_short_error(exc)}",
            hint="Object names come from geom_stats/objects; use the feature tags "
                 "(e.g. blk1, cyl1) or work plane tags (wp1).",
        ) from exc
    return names


# Backwards-compatible alias used by the tool layer.
_set_object_selection = set_object_selection


def get_feature_properties(feature, include_types: bool = True,
                           include_allowed: bool = False) -> dict[str, Any]:
    """Return all properties of a feature, optionally with value type/allowed values."""
    names = _feature_property_names(feature)
    out: dict[str, Any] = {}
    for name in names:
        try:
            value = jget(feature, name)
        except Exception:
            value = None
        if include_types:
            item: dict[str, Any] = {"value": value, "type": _value_type(feature, name)}
            if include_allowed:
                try:
                    allowed = [jstr(v) for v in feature.getAllowedPropertyValues(name)]
                except Exception:
                    allowed = []
                if allowed:
                    item["allowed"] = allowed
            out[name] = item
        else:
            out[name] = value
    return out


# ---------------------------------------------------------------------------
# Build / status helpers
# ---------------------------------------------------------------------------

def _short_error(exc: BaseException) -> str:
    text = " ".join(str(exc).strip().splitlines()[:3])
    return text[:600]


def problems(geom) -> list[str]:
    """Problems/warnings reported for a geometry sequence."""
    try:
        return [jstr(p) for p in geom.problems()]
    except Exception:
        return []


def build(geom, upto: str | None = None, *, context: str = "Geometry build") -> dict:
    """Build a geometry sequence (all features, or features up to ``upto``)."""
    try:
        if upto:
            geom.run(upto)
        else:
            geom.run()
    except Exception as exc:
        probs = problems(geom)
        hint = ("Fix the failing feature properties. Use geom_get_properties on the "
                "features listed in problems, or geom_validate for details.")
        if probs:
            hint = f"Problems: {probs}. " + hint
            raise ComsolMCPError(
                f"{context} failed: {_short_error(exc)}",
                hint=hint,
                code="geometry_build_failed",
                details={"problems": probs},
            ) from exc
        raise ComsolMCPError(
            f"{context} failed: {_short_error(exc)}",
            hint=hint,
            code="geometry_build_failed",
        ) from exc
    probs = problems(geom)
    return {"built": True, "upto": upto, "problems": probs,
            "n_problems": len(probs),
            "counts": counts(geom)}


def _safe_int(fn, default: int = 0) -> int:
    try:
        return int(fn())
    except Exception:
        return default


def counts(geom) -> dict:
    """Entity counts of the (finalized) geometry."""
    sdim = _safe_int(geom.getSDim, 0)
    try:
        nents = [int(v) for v in geom.getNEntities()]
    except Exception:
        nents = []
    per_dim = {str(i): nents[i] for i in range(len(nents))}

    def count(dim: int) -> int:
        return nents[dim] if 0 <= dim < len(nents) else 0

    if sdim == 3:
        boundaries = count(2)
    elif sdim == 2:
        boundaries = count(1)
    else:
        boundaries = count(0)
    return {
        "sdim": sdim,
        "counts_per_dim": per_dim,
        "n_vertices": count(0),
        "n_edges": count(1),
        "n_boundaries": boundaries,
        "n_domains": count(sdim),
    }


def bbox(geom) -> dict:
    """Bounding box of the (finalized) geometry.

    COMSOL returns ``[xmin, xmax, ymin, ymax(, zmin, zmax)]``.
    """
    try:
        values = [float(v) for v in geom.getBoundingBox()]
    except Exception as exc:
        raise ComsolMCPError(
            "Could not read the geometry bounding box. The sequence is probably "
            "empty or not built.",
            hint="Add features and call geom_build first.",
            code="geometry_not_built",
        ) from exc
    return _bbox_from_flat(values)


def _bbox_from_flat(values: list[float]) -> dict:
    if len(values) < 4:
        return {"raw": values}
    data: dict[str, Any] = {"raw": values}
    axes = "xyz"
    for i in range(len(values) // 2):
        data[f"{axes[i]}min"] = values[2 * i]
        data[f"{axes[i]}max"] = values[2 * i + 1]
    return data


def object_names(geom) -> list[str]:
    """Names of the geometry objects in the current build state."""
    try:
        return [jstr(n) for n in geom.objectNames()]
    except Exception:
        return []


def objects_info(geom) -> list[dict]:
    """Per-object information (type, local entity counts, bounding box)."""
    out: list[dict] = []
    for name in object_names(geom):
        item: dict[str, Any] = {"name": name}
        try:
            obj = geom.obj(name)
            item["type"] = jstr(obj.getType())
            for label, fn in (("n_domains", obj.getNDomains),
                              ("n_boundaries", obj.getNBoundaries),
                              ("n_edges", obj.getNEdges),
                              ("n_vertices", obj.getNVertices)):
                try:
                    item[label] = int(fn())
                except Exception:
                    pass
            try:
                item["bbox"] = _bbox_from_flat([float(v) for v in obj.getBoundingBox()])
            except Exception:
                pass
        except Exception:
            pass
        out.append(item)
    return out


def geometry_settings(geom) -> dict:
    """General settings of a geometry sequence."""
    data: dict[str, Any] = {}
    for key, fn in (("sdim", geom.getSDim), ("axisymmetric", geom.isAxisymmetric),
                    ("kernel", geom.geomRep), ("length_unit", geom.lengthUnit),
                    ("angular_unit", geom.angularUnit)):
        try:
            value = fn()
            data[key] = value if isinstance(value, bool) else jstr(value) if not isinstance(value, int) else int(value)
        except Exception:
            continue
    try:
        data["repair_tolerance"] = float(geom.repairTol())
    except Exception:
        pass
    try:
        data["abs_repair_tolerance"] = float(geom.absRepairTol())
    except Exception:
        pass
    return data


# ---------------------------------------------------------------------------
# Measurement helpers (operate on the finalized geometry)
# ---------------------------------------------------------------------------

#: Which measurement method is the primary one for (sdim, entity dim).
_PRIMARY_MEASURE = {
    (3, 3): ("volume", "getVolume"),
    (3, 2): ("area", "getArea"),
    (3, 1): ("length", "getLength"),
    (3, 0): ("vertex_coords", "getVtxCoord"),
    (2, 2): ("area", "getArea"),
    (2, 1): ("length", "getLength"),
    (2, 0): ("vertex_coords", "getVtxCoord"),
    (1, 1): ("length", "getLength"),
    (1, 0): ("vertex_coords", "getVtxCoord"),
}


def _measure_selection(meas, dim: int, entities: Iterable[int] | None = None):
    """Set the dimension and entity selection of a ``GeomMeasureFinal``."""
    sel = meas.selection()
    try:
        sel.geom(jcast(int(dim)))
    except Exception as exc:
        raise SelectionError(
            f"Could not select entity dimension {dim}: {_short_error(exc)}",
            hint="Entity dimensions: 3=domains, 2=boundaries, 1=edges, 0=points.",
        ) from exc
    if entities is None:
        try:
            sel.all()
        except Exception as exc:
            raise translate(exc, context=f"Selecting all entities of dimension {dim}") from exc
        return sel
    ints = [int(e) for e in entities]
    if not ints:
        raise SelectionError(
            "Empty entity list; pass entity numbers or omit 'entities' to select all.",
            hint="Use geom_entity_info to discover entity numbers.",
        )
    try:
        sel.set(jcast(ints))
    except Exception as exc:
        raise SelectionError(
            f"Could not select entities {ints[:20]} of dimension {dim}: {_short_error(exc)}",
            hint="Entity numbers must be 1-based and exist in the finalized geometry.",
        ) from exc
    return sel


def measure(comp, geom, dim: int, entities: Iterable[int] | None = None) -> dict:
    """Measure a selection of the finalized geometry.

    Returns the primary metric for the entity dimension (volume for domains in
    3D, area for faces / 2D domains, length for edges) plus bounding box and
    vertex coordinates where applicable.
    """
    sdim = _safe_int(geom.getSDim, 0)
    if dim < 0 or dim > sdim:
        raise SelectionError(
            f"Entity dimension {dim} is invalid for a {sdim}D geometry.",
            hint="Use 3=domains, 2=boundaries, 1=edges, 0=points in 3D; "
                 "2=domains, 1=boundaries, 0=points in 2D.",
        )
    meas = comp.measure()
    sel = _measure_selection(meas, dim, entities)
    result: dict[str, Any] = {"dim": dim, "sdim": sdim, "selection": "all" if entities is None else "explicit"}
    try:
        result["entities"] = [int(e) for e in sel.entities()]
    except Exception:
        if entities is not None:
            result["entities"] = [int(e) for e in entities]
    primary = _PRIMARY_MEASURE.get((sdim, dim))
    if primary:
        name, method = primary
        try:
            value = getattr(meas, method)()
            if name == "vertex_coords":
                result[name] = [float(v) for v in value]
            else:
                result[name] = float(value)
                result["measure"] = float(value)
                result["measure_kind"] = name
            # Uniform "value" key makes downstream code simpler.
            if name != "vertex_coords":
                result["value"] = result[name]
        except Exception as exc:
            result["error"] = f"measurement failed: {_short_error(exc)}"
    # extra diagnostics that are cheap and usually available
    for label, method in (("perimeter", "getPerimeter"),
                          ("boundary_area", "getBoundaryArea"),
                          ("boundary_volume", "getBoundaryVolume")):
        if dim in (1, 2):
            try:
                result[label] = float(getattr(meas, method)())
            except Exception:
                continue
    if dim >= 1:
        try:
            result["bbox"] = _bbox_from_flat([float(v) for v in meas.getBoundingBox()])
        except Exception:
            pass
    if dim == 0:
        try:
            result["vertex_coords"] = [float(v) for v in meas.getVtxCoord()]
        except Exception:
            pass
    try:
        result["n_entities_selected"] = int(sum(meas.getNEntities()))
    except Exception:
        pass
    return result


def _vertices(geom) -> list[list[float]] | None:
    """Vertex coordinates as a list of ``[x, y(, z)]`` (1-based index-1)."""
    try:
        matrix = geom.getVertexCoord()
    except Exception:
        return None
    try:
        rows = [list(row) for row in matrix]
    except Exception:
        return None
    if not rows:
        return None
    n = len(rows[0])
    return [[float(rows[k][i]) for k in range(len(rows))] for i in range(n)]


def _start_end(geom) -> list[list[list[int]]] | None:
    try:
        matrix = [list(row) for row in geom.getStartEnd()]
    except Exception:
        return None
    if len(matrix) < 2:
        return None
    return matrix


def _up_down(geom) -> list[list[int]] | None:
    try:
        matrix = [list(row) for row in geom.getUpDown()]
    except Exception:
        return None
    if len(matrix) < 2:
        return None
    return matrix


def _bbox_match(entity_bbox: dict, filter_bbox: list, condition: str,
                tol: float) -> bool:
    """Test an entity bbox against a filter bbox (None entries = unbounded)."""
    axes = [axis for axis in ("x", "y", "z")
            if f"{axis}min" in entity_bbox or f"{axis}max" in entity_bbox]
    if len(filter_bbox) not in (4, 6):
        raise ComsolMCPError(
            "filter bbox must contain 4 or 6 values ([xmin,xmax,ymin,ymax(,zmin,zmax)]).",
            hint="Use null for unbounded sides, e.g. [null,null,null,null,0.019,0.021].",
            code="bad_bbox_filter",
        )
    inside = True
    intersects = True
    center_inside = True
    for index, axis in enumerate(axes):
        lo = filter_bbox[2 * index] if 2 * index < len(filter_bbox) else None
        hi = filter_bbox[2 * index + 1] if 2 * index + 1 < len(filter_bbox) else None
        emin = entity_bbox.get(f"{axis}min")
        emax = entity_bbox.get(f"{axis}max")
        if emin is None or emax is None:
            continue
        if lo is not None:
            lo = float(lo)
            if emax < lo - tol:
                intersects = False
                inside = False
                center_inside = False
            if emin < lo - tol:
                inside = False
        if hi is not None:
            hi = float(hi)
            if emin > hi + tol:
                intersects = False
                inside = False
                center_inside = False
            if emax > hi + tol:
                inside = False
        if lo is not None and hi is not None:
            center = 0.5 * (emin + emax)
            if center < lo - tol or center > hi + tol:
                center_inside = False
    condition = (condition or "inside").lower()
    if condition == "inside":
        return inside
    if condition == "intersects":
        return intersects
    if condition == "center":
        return center_inside
    raise ComsolMCPError(
        f"Unknown filter condition '{condition}'.",
        hint="Use 'inside', 'intersects' or 'center'.",
        code="bad_filter_condition",
    )


def entity_info(comp, geom, dim: int, *, filter_bbox: list | None = None,
                condition: str = "inside", tol: float = 1e-9,
                limit: int = 100) -> dict:
    """Enumerate entities of one dimension with geometric information.

    Uses ``geom.getNEntities()`` for the counts, ``getVertexCoord`` /
    ``getStartEnd`` / ``getUpDown`` for topology and the component measure tool
    for per-entity bounding boxes, areas, volumes and lengths.
    """
    sdim = _safe_int(geom.getSDim, 0)
    if dim < 0 or dim > sdim:
        raise SelectionError(
            f"Entity dimension {dim} is invalid for a {sdim}D geometry.",
            hint="3=domains, 2=boundaries, 1=edges, 0=points (subtract 1 for a 2D geometry).",
        )
    try:
        nents = [int(v) for v in geom.getNEntities()]
    except Exception as exc:
        raise ComsolMCPError(
            "Could not read entity counts; build the geometry first.",
            hint="Call geom_build.",
            code="geometry_not_built",
        ) from exc
    total = nents[dim] if dim < len(nents) else 0
    limit = max(1, min(int(limit), 500))
    vertices = _vertices(geom)
    start_end = _start_end(geom) if dim == 1 else None
    up_down = _up_down(geom) if (sdim == 3 and dim == 2) else None
    meas = comp.measure()
    sel = meas.selection()
    items: list[dict] = []
    scan_limit = total if filter_bbox else min(total, limit)
    truncated = False
    for index in range(1, min(scan_limit, total) + 1):
        item: dict[str, Any] = {"id": index}
        try:
            sel.geom(jcast(int(dim)))
            sel.set(jcast([index]))
        except Exception as exc:
            item["error"] = _short_error(exc)
            items.append(item)
            continue
        entity_bbox: dict[str, Any] | None = None
        if dim >= 1:
            try:
                entity_bbox = _bbox_from_flat([float(v) for v in meas.getBoundingBox()])
            except Exception:
                entity_bbox = None
        primary = _PRIMARY_MEASURE.get((sdim, dim))
        if primary:
            name, method = primary
            if name != "vertex_coords":
                try:
                    item[name] = float(getattr(meas, method)())
                except Exception:
                    pass
        if dim == 0 and vertices and index - 1 < len(vertices):
            coord = vertices[index - 1]
            item["center"] = coord
            point_bbox: dict[str, float] = {}
            for k, axis in enumerate("xyz"):
                if k < len(coord):
                    point_bbox[f"{axis}min"] = coord[k]
                    point_bbox[f"{axis}max"] = coord[k]
            item["bbox"] = point_bbox
        elif entity_bbox:
            item["bbox"] = entity_bbox
            axes = [axis for axis in "xyz" if f"{axis}min" in entity_bbox]
            item["center"] = [
                0.5 * (entity_bbox[f"{axis}min"] + entity_bbox[f"{axis}max"]) for axis in axes
            ]
        if dim == 1 and start_end and vertices:
            try:
                start = int(start_end[0][index - 1])
                end = int(start_end[1][index - 1])
                if 0 < start <= len(vertices) and 0 < end <= len(vertices):
                    p0, p1 = vertices[start - 1], vertices[end - 1]
                    item["vertices"] = [start, end]
                    item["start"] = p0
                    item["end"] = p1
                    item["center"] = [(a + b) / 2.0 for a, b in zip(p0, p1)]
            except Exception:
                pass
        if dim == 2 and up_down:
            try:
                item["up_domain"] = int(up_down[0][index - 1])
                item["down_domain"] = int(up_down[1][index - 1])
            except Exception:
                pass
        if filter_bbox and item.get("bbox") is not None:
            try:
                keep = _bbox_match(item["bbox"], filter_bbox, condition, tol)
            except Exception:
                keep = True
            if not keep:
                continue
        items.append(item)
        if len(items) >= limit:
            truncated = index < total or bool(filter_bbox)
            break
    return {
        "dim": dim,
        "dim_label": DIM_LABELS.get(dim, str(dim)),
        "sdim": sdim,
        "total": total,
        "returned": len(items),
        "truncated": truncated,
        "entities": items,
    }


# ---------------------------------------------------------------------------
# Selection features (inside the geometry sequence)
# ---------------------------------------------------------------------------

#: Geometry selection feature types that can be created in a sequence.
SELECTION_TYPES = (
    "ExplicitSelection", "BoxSelection", "BallSelection", "CylinderSelection",
    "DiskSelection", "AdjacentSelection", "UnionSelection", "IntersectionSelection",
    "DifferenceSelection", "ComplementSelection", "LogicalExpressionSelection",
)


def ensure_built(geom) -> tuple[bool, str | None]:
    """Best-effort build before adding selection features (they need objects)."""
    if not user_feature_tags(geom):
        return False, "The geometry sequence has no features yet."
    try:
        geom.run()
        return True, None
    except Exception as exc:
        return False, _short_error(exc)


def create_selection_feature(geom, selection_type: str, tag: str | None = None,
                             entity_dim: int | None = 2,
                             properties: dict[str, Any] | None = None,
                             explicit: dict[str, list[int]] | None = None,
                             label: str | None = None):
    """Create a selection feature inside the geometry sequence."""
    canonical, _ = _canonical_type(geom, selection_type)
    if canonical not in SELECTION_TYPES:
        raise ComsolMCPError(
            f"'{selection_type}' is not a geometry selection feature.",
            hint=f"Valid selection types: {list(SELECTION_TYPES)}.",
            code="not_a_selection_type",
        )
    _, build_error = ensure_built(geom)
    feature, _ = create_feature(geom, canonical, tag=tag, label=label)
    props: dict[str, Any] = dict(properties or {})
    if explicit is not None:
        # ExplicitSelection uses an entity selection named "selection".
        sel = feature.selection("selection")
        dim = 0 if entity_dim is None else int(entity_dim)
        sel.init(jcast(dim))
        for object_name, entities in explicit.items():
            sel.set(jstr(object_name), jcast([int(e) for e in entities]))
    elif entity_dim is not None:
        # Most selection features expose a property "entitydim" (-1 = objects).
        if "entitydim" not in props:
            try:
                jset(feature, "entitydim", jcast(int(entity_dim)))
            except Exception:
                pass
    apply_properties(feature, props)
    build(geom, context=f"Building selection feature '{jstr(feature.tag())}'")
    return feature


def resolve_selection(model_java, geom, geom_tag: str, selection_tag: str,
                      entity_dim: int) -> dict:
    """Resolve a geometry selection feature to (global) entity numbers.

    COMSOL exposes geometry sequence selections as model-level selections named
    ``<geometryTag>_<selectionTag>``; ``entities(dim)`` on those returns global
    (finalized geometry) entity numbers, which are exactly the numbers physics
    boundary conditions use.
    """
    if entity_dim is None or entity_dim < 0:
        try:
            obj_sel = geom.selection(selection_tag)
            names = [jstr(n) for n in obj_sel.objects()]
        except Exception as exc:
            raise SelectionError(
                f"Could not resolve object selection '{selection_tag}': {_short_error(exc)}",
            ) from exc
        return {"objects": names, "entities": None,
                "entity_dim": -1, "source": "geometry objects"}
    dim = int(entity_dim)
    name = f"{geom_tag}_{selection_tag}"
    try:
        tags = [jstr(t) for t in model_java.selection().tags()]
    except Exception:
        tags = []
    if name not in tags:
        raise SelectionError(
            f"COMSOL did not expose the geometry selection as model selection '{name}'.",
            hint="Make sure the selection feature was built and 'selshow' is 'on'.",
            details={"available": tags},
        )
    try:
        entities = [int(e) for e in model_java.selection(name).entities(dim)]
    except Exception as exc:
        raise SelectionError(
            f"Could not read entities of selection '{name}' (dim {dim}): {_short_error(exc)}",
        ) from exc
    return {"entities": entities, "entity_dim": dim, "source": name,
            "n_entities": len(entities)}


# ---------------------------------------------------------------------------
# Import / export
# ---------------------------------------------------------------------------

def normalize_export_type(export_type: str) -> str:
    """Map a user-facing export type (``stl``, ``step``, ...) to COMSOL's."""
    text = (export_type or "").strip().lower()
    if text in _EXPORT_TYPES:
        return _EXPORT_TYPES[text]
    raise ComsolMCPError(
        f"Unknown geometry export type '{export_type}'.",
        hint=("Use one of: stl/stlbin, stlascii, step, iges, dxf, acisbin, acisascii, "
              "parasolidbin, parasolidascii, nativebin, nativeascii. "
              "Note: VTK/3MF are not supported by COMSOL geometry export."),
        code="bad_export_type",
        details={"supported": sorted(set(_EXPORT_TYPES))},
    )


def export_extension(export_type: str) -> str:
    return _EXPORT_EXTENSIONS.get(normalize_export_type(export_type), ".dat")


def export_geometry(geom, path: str, export_type: str = "stl",
                    objects: Iterable[str] | None = None) -> dict:
    """Export the current geometry objects to a file."""
    canonical = normalize_export_type(export_type)
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        exporter = geom.export()
        exporter.setType(jcast(canonical))
        if objects:
            selected = [jstr(name) for name in objects]
            exporter.selection().set(jcast(selected))
        geom.export(str(target))
    except Exception as exc:
        raise translate(exc, context=f"Exporting geometry to '{target}' ({canonical})") from exc
    exists = target.exists()
    return {
        "path": str(target),
        "exists": exists,
        "size": target.stat().st_size if exists else 0,
        "format": canonical,
        "objects": [jstr(name) for name in export_objects(geom, objects)],
        "suffix": target.suffix,
    }


def export_objects(geom, objects: Iterable[str] | None) -> list[str]:
    if objects:
        return [jstr(name) for name in objects]
    try:
        return [jstr(name) for name in geom.export().selection().objects()]
    except Exception:
        return object_names(geom)


def import_geometry(geom, path: str, tag: str | None = None,
                    properties: dict[str, Any] | None = None,
                    label: str | None = None) -> dict:
    """Create an Import feature for a CAD/mesh file and build it."""
    file_path = Path(path).expanduser()
    if not file_path.exists():
        raise ComsolMCPError(
            f"Import file does not exist: '{file_path}'.",
            hint="Use an absolute path to an existing STL/STEP/IGES/DXF/mphbin file.",
            code="file_not_found",
        )
    feature, canonical = create_feature(geom, "Import", tag=tag, label=label)
    try:
        jset(feature, "filename", str(file_path))
    except Exception as exc:
        raise translate(exc, context=f"Setting import filename '{file_path}'") from exc
    apply_properties(feature, properties)
    build(geom, context=f"Importing geometry from '{file_path}'")
    return {"tag": jstr(feature.tag()), "type": canonical, "path": str(file_path),
            "file": describe_file(file_path), "objects": object_names(geom),
            "counts": counts(geom)}


def describe_file(path: str | Path) -> dict:
    p = Path(path)
    item = {"path": str(p), "exists": p.exists()}
    if p.exists():
        item["size"] = p.stat().st_size
        item["suffix"] = p.suffix
    return item


# ---------------------------------------------------------------------------
# Small numeric helpers used by tools
# ---------------------------------------------------------------------------

def relative_error(actual: float, expected: float) -> float | None:
    if expected == 0:
        return None
    return abs(actual - expected) / abs(expected)


def flat_bbox(values: Iterable[float]) -> dict:
    return _bbox_from_flat([float(v) for v in values])
