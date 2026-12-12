"""Foundational plotting / image-export helpers for COMSOL results features.

This module is deliberately **tool-agnostic**: it only deals with the COMSOL
clientapi "Results" tree (plot groups, plot/attribute features, image exports)
and with local files.  It is imported by:

* :mod:`comsol_mcp.tools.plot_tools` — the ``plot_*`` MCP tools.
* :mod:`comsol_mcp.tools.export_tools` — image export used by ``export_*``.
* the animation module — which renders one PNG/JPEG frame at a time and then
  assembles videos, so the functions here accept plain ``model`` + ``plotgroup``
  tag arguments and always return small JSON-friendly dicts.

Every function accepts ``model`` as either an MPh ``Model`` (anything exposing
``.java``) or the raw COMSOL clientapi Java model, so it can be used both from
the MCP server (MPh wrapper) and from bare-JPype scripts.

Naming conventions used by COMSOL (COMSOL 6.4 clientapi):

* a *plot group* is a result feature of type ``PlotGroup1D`` / ``PlotGroup2D`` /
  ``PlotGroup3D`` / ``PolarGroup`` / ``SmithGroup`` (created at the results
  root: ``model.result().create("pg1", "PlotGroup3D")``);
* a *plot feature* is a child of a plot group (``Surface``, ``Volume``,
  ``Slice``, ``Isosurface``, ``Contour``, ``ArrowSurface``, ``LineGraph``,
  ``Global``, ...) and carries the ``expr``/``colortable`` properties;
* plot *attributes* (``Color``, ``Filter``, ``Deform``, ``Height``,
  ``Transparency``, ...) are children of a plot feature.  Pass ``parent=<tag>``
  to :func:`add_plot_feature` to create those;
* an *image export* is a result export feature of type ``Image`` whose
  properties are ``plotgroup``, ``imagetype``, ``<type>filename``, ``width``,
  ``height``, ``unit``, ``size``, ``resolution``, ``background``,
  ``antialias``, ... (see ``research/api_docs/API_REFERENCE.md`` section 11).

Instance tags: when ``tag`` is omitted a unique tag is generated from the
feature type with the COMSOL syntax prefix (``surf1``, ``iso1``, ``img1``...).
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Iterable

from ..errors import ComsolMCPError, ExportError, NodeNotFoundError, PropertyError, translate
from . import workspace
from .jutil import jcast, jget, jprops, jset, jstr, label_of, tags_of, type_of

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Plot group type strings accepted by ``Results.create(tag, type)``.
PLOT_GROUP_TYPES: tuple[str, ...] = (
    "PlotGroup1D",
    "PlotGroup2D",
    "PlotGroup3D",
    "PolarGroup",
    "SmithGroup",
)

#: Plot / attribute feature types known to work through the clientapi.
#: ``Surface``/``Volume``/``Slice``/``Isosurface``/``Contour``/``Arrow*``/
#: ``Streamline``/``Line``/``Point``/``Mesh``/``Deform``/``Height`` are for
#: 3D groups, ``LineGraph``/``PointGraph``/``Global`` for 1D groups; most work
#: in 2D groups as well.  ``Color``/``Filter``/``Transparency``/``Deform``/
#: ``Height`` are *attributes* created under a parent plot feature.
PLOT_FEATURE_TYPES: tuple[str, ...] = (
    "Surface", "Volume", "Slice", "Multislice", "Isosurface", "Contour",
    "ArrowSurface", "ArrowVolume", "ArrowLine", "ArrowPoint", "Streamline",
    "StreamlineMultislice", "StreamlineSurface", "Line", "Point", "Mesh",
    "Deform", "Height", "Color", "Filter", "Transparency", "Annotation",
    "MaterialAppearance", "LineSegments", "SurfaceData", "LineData",
    "LineGraph", "PointGraph", "Global", "Table", "TableSurface",
    "TableContour", "TableArrow", "TableColor", "TableHeight", "TablePoint",
    "TableAnnotation", "Polarization", "RadiationPattern", "SolutionArray",
    "Function", "Histogram", "Image", "ImageOverlay",
)

#: Feature types that must be created below another plot feature.
ATTRIBUTE_FEATURE_TYPES: tuple[str, ...] = (
    "Color", "Filter", "Transparency", "Annotation", "MaterialAppearance",
    "Deform", "Height", "Selection",
)

#: ``imagetype`` -> the property that receives the output file name.
IMAGE_FILENAME_PROPERTIES: dict[str, str] = {
    "png": "pngfilename",
    "jpeg": "jpegfilename",
    "jpg": "jpegfilename",
    "bmp": "bmpfilename",
    "eps": "epsfilename",
    "gltf": "gltffilename",
}

#: Output file suffix per image type.
IMAGE_SUFFIXES: dict[str, str] = {
    "png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "bmp": ".bmp",
    "eps": ".eps", "gltf": ".gltf",
}

#: Default per-type tag prefixes (COMSOL GUI convention).
_TAG_PREFIXES: dict[str, str] = {
    "PlotGroup1D": "pg", "PlotGroup2D": "pg", "PlotGroup3D": "pg",
    "PolarGroup": "pg", "SmithGroup": "pg", "Image": "img",
    "Surface": "surf", "Volume": "vol", "Slice": "slice", "Multislice": "mslc",
    "Isosurface": "iso", "Contour": "con", "ArrowSurface": "arws",
    "ArrowVolume": "arwv", "ArrowLine": "arwl", "ArrowPoint": "arwp",
    "Streamline": "str", "StreamlineMultislice": "strms",
    "StreamlineSurface": "strsurf", "Line": "line", "Point": "pt",
    "Mesh": "mesh", "Deform": "def", "Height": "height", "Color": "col",
    "Filter": "filt", "Transparency": "transp", "Annotation": "ann",
    "MaterialAppearance": "mat", "LineGraph": "lngr", "PointGraph": "ptgr",
    "Global": "glob", "Table": "tbl", "Polarization": "pol",
    "RadiationPattern": "radp", "SolutionArray": "solarr", "Function": "func",
    "Histogram": "hist", "Export": "exp",
}

_RASTER_IMAGE_TYPES = {"png", "jpeg", "jpg", "bmp"}


# ---------------------------------------------------------------------------
# Small object accessors (accept MPh models or raw Java models)
# ---------------------------------------------------------------------------

def java_model(model: Any) -> Any:
    """Return the COMSOL clientapi Java model for an MPh ``Model`` or Java model."""
    return getattr(model, "java", model)


def model_name(model: Any) -> str:
    """Best-effort user-facing model name (used for artifact directories)."""
    try:
        name = model.name()
        if name:
            return str(name)
    except Exception:
        pass
    try:
        return str(java_model(model).name())
    except Exception:
        return "model"


def results(model: Any) -> Any:
    """Return ``model.result()`` (the COMSOL Results object)."""
    try:
        return java_model(model).result()
    except Exception as exc:  # pragma: no cover - defensive
        raise translate(exc, context="Accessing model.result()") from exc


def _get_any(container: Any, tag: str) -> Any:
    """Get a child node by tag from a clientapi list container (``get`` or call)."""
    for accessor in (lambda: container.get(tag), lambda: container(tag)):
        try:
            return accessor()
        except Exception:
            continue
    return None


def _unique_tag(container: Any, prefix: str) -> str:
    """Return ``prefix1``, ``prefix2``, ... not already used in ``container``."""
    used = set(tags_of(container))
    index = 1
    while f"{prefix}{index}" in used:
        index += 1
    return f"{prefix}{index}"


def _tag_prefix(feature_type: str) -> str:
    prefix = _TAG_PREFIXES.get(feature_type)
    if prefix:
        return prefix
    letters = re.sub(r"[^a-zA-Z]", "", feature_type).lower()[:4] or "feat"
    return letters


def _node_path(*parts: Any) -> str:
    return "/".join(str(p) for p in parts if p)


def _safe_int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Plot groups
# ---------------------------------------------------------------------------

def list_plot_groups(model: Any) -> list[dict]:
    """List all plot groups in the model (tag, label, type, active flag).

    Returns:
        ``[{"tag": "pg1", "label": "Temperature (ht)", "type": "PlotGroup3D",
        "active": True}, ...]``
    """
    res = results(model)
    out: list[dict] = []
    for tag in tags_of(res):
        node = _get_any(res, tag)
        if node is None:
            continue
        item: dict[str, Any] = {"tag": tag, "label": label_of(node), "type": type_of(node)}
        try:
            item["active"] = bool(node.isActive())
        except Exception:
            pass
        try:
            item["dataset"] = jstr(node.getString("data")) if hasattr(node, "getString") else None
        except Exception:
            pass
        out.append(item)
    return out


def get_plot_group(model: Any, plotgroup: str) -> Any:
    """Return the Java plot group node for ``plotgroup`` or raise NodeNotFoundError."""
    res = results(model)
    node = _get_any(res, plotgroup)
    if node is None:
        available = tags_of(res)
        raise NodeNotFoundError(
            f"plots/{plotgroup}",
            hint=f"Plot groups in this model: {available}. Use plot_list to inspect.",
        )
    return node


def create_plot_group(model: Any, plotgroup_type: str = "PlotGroup3D", *,
                      tag: str | None = None, dataset: str | None = None,
                      title: str | None = None,
                      properties: dict[str, Any] | None = None,
                      activate: bool = True) -> dict:
    """Create a new plot group at the results root.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup_type: one of :data:`PLOT_GROUP_TYPES`, e.g. ``"PlotGroup3D"``.
        tag: explicit tag (e.g. ``"pg1"``); auto-generated (``pg1``, ``pg2``...)
            when omitted.
        dataset: dataset tag the group renders (e.g. ``"dset1"``); COMSOL's
            default dataset is used when omitted.
        title: plot group title shown in the image/report.
        properties: extra properties to ``set`` on the group (e.g.
            ``{"showlegends": "on"}``).
        activate: make the group the active plot when possible.

    Returns:
        ``{"tag", "label", "type", "dataset", "properties"}``.
    """
    ptype = _canonical_group_type(plotgroup_type)
    res = results(model)
    new_tag = tag or _unique_tag(res, _TAG_PREFIXES.get(ptype, "pg"))
    try:
        node = res.create(new_tag, ptype)
    except Exception as exc:
        raise translate(exc, context=f"Creating plot group '{new_tag}' ({ptype})") from exc
    if dataset:
        attach_dataset(model, new_tag, dataset)
    if title:
        jset(node, "title", title)
    if properties:
        set_plot_properties(model, new_tag, properties)
    group = get_plot_group(model, new_tag)
    return {
        "tag": new_tag,
        "label": label_of(group),
        "type": type_of(group),
        "dataset": _plotgroup_dataset(group),
        "properties": jprops(group),
    }


def _canonical_group_type(plotgroup_type: str | int) -> str:
    """Normalize a plot-group type argument (accepts dimension numbers 1/2/3)."""
    if isinstance(plotgroup_type, int):
        return {1: "PlotGroup1D", 2: "PlotGroup2D", 3: "PlotGroup3D"}[int(plotgroup_type)]
    text = str(plotgroup_type).strip()
    for ptype in PLOT_GROUP_TYPES:
        if text.lower() == ptype.lower():
            return ptype
    aliases = {"1d": "PlotGroup1D", "2d": "PlotGroup2D", "3d": "PlotGroup3D",
               "1": "PlotGroup1D", "2": "PlotGroup2D", "3": "PlotGroup3D",
               "polar": "PolarGroup", "smith": "SmithGroup"}
    if text.lower() in aliases:
        return aliases[text.lower()]
    raise ComsolMCPError(
        f"Unknown plot group type '{plotgroup_type}'.",
        hint=f"Valid plot group types: {', '.join(PLOT_GROUP_TYPES)}.",
        code="invalid_plot_group_type",
    )


def _plotgroup_dataset(group: Any) -> str | None:
    for prop in ("data", "dataset"):
        try:
            value = jstr(group.getString(prop))
            if value:
                return value
        except Exception:
            continue
    return None


def attach_dataset(model: Any, plotgroup: str, dataset: str) -> dict:
    """Point a plot group at a dataset (e.g. a solution or cut-plane dataset).

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag, e.g. ``"pg1"``.
        dataset: dataset tag, e.g. ``"dset1"``, ``"cpl1"``, ``"cln1"``.

    Returns:
        ``{"plotgroup", "dataset"}``.
    """
    group = get_plot_group(model, plotgroup)
    try:
        jset(group, "data", dataset)
    except Exception as exc:
        available = _dataset_tags(model)
        raise PropertyError(
            f"Could not attach dataset '{dataset}' to plot group '{plotgroup}': {exc}",
            path=f"plots/{plotgroup}",
            available=available,
        ) from exc
    return {"plotgroup": plotgroup, "dataset": dataset}


def _dataset_tags(model: Any) -> list[str]:
    try:
        return tags_of(results(model).dataset())
    except Exception:
        return []


def remove_plot_group(model: Any, plotgroup: str) -> dict:
    """Remove a plot group (and its features) from the results tree."""
    try:
        results(model).remove(plotgroup)
    except Exception as exc:
        raise translate(exc, context=f"Removing plot group '{plotgroup}'") from exc
    return {"removed": plotgroup}


# ---------------------------------------------------------------------------
# Plot / attribute features
# ---------------------------------------------------------------------------

def list_plot_features(model: Any, plotgroup: str) -> list[dict]:
    """List the direct child features of a plot group.

    Returns child nodes with an extra ``features`` list for attributes that are
    nested one level deeper (e.g. ``Color`` below a ``Surface``).
    """
    group = get_plot_group(model, plotgroup)
    out: list[dict] = []
    try:
        feature_list = group.feature()
        child_tags = tags_of(feature_list)
    except Exception:
        child_tags = []
    for tag in child_tags:
        node = _get_any(feature_list, tag)
        if node is None:
            continue
        item: dict[str, Any] = {"tag": tag, "label": label_of(node), "type": type_of(node)}
        subs: list[dict] = []
        try:
            sub_list = node.feature()
            for sub_tag in tags_of(sub_list):
                sub = _get_any(sub_list, sub_tag)
                if sub is None:
                    continue
                subs.append({"tag": sub_tag, "label": label_of(sub), "type": type_of(sub)})
        except Exception:
            pass
        if subs:
            item["features"] = subs
        out.append(item)
    return out


def get_plot_feature(model: Any, plotgroup: str, feature: str) -> Any:
    """Return the Java node of a plot feature (or nested attribute path)."""
    group = get_plot_group(model, plotgroup)
    node: Any = group
    for part in str(feature).split("/"):
        if not part:
            continue
        try:
            container = node.feature()
        except Exception:
            raise NodeNotFoundError(
                _node_path("plots", plotgroup, feature),
                hint=f"Node '{part}' has no child features.",
            ) from None
        child = _get_any(container, part)
        if child is None:
            names = tags_of(container)
            raise NodeNotFoundError(
                _node_path("plots", plotgroup, feature),
                hint=f"Available features here: {names}. Use plot_features to list.",
            )
        node = child
    return node


def add_plot_feature(model: Any, plotgroup: str, feature_type: str, *,
                     tag: str | None = None, parent: str | None = None,
                     expression: str | None = None,
                     properties: dict[str, Any] | None = None,
                     label: str | None = None) -> dict:
    """Create a plot feature or plot attribute inside a plot group.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: target plot group tag, e.g. ``"pg1"``.
        feature_type: COMSOL plot type, e.g. ``"Surface"``, ``"Volume"``,
            ``"Slice"``, ``"Isosurface"``, ``"Contour"``, ``"ArrowSurface"``,
            ``"Streamline"``, ``"LineGraph"``, ``"Global"``, ``"Deform"``.
            For attributes such as ``"Color"``/``"Filter"`` pass ``parent``.
        tag: explicit feature tag; auto-generated (``surf1``, ``iso1``...).
        parent: parent plot-feature tag for attributes (e.g. ``"surf1"``).
            Attributes are created under that feature instead of the group.
        expression: convenience shorthand for ``properties["expr"]``.
        properties: plot/attribute properties to set after creation
            (``colortable``, ``unit``, ``description``, ``colorlegend``,
            ``rangecoloractive``, ``colorrangemin``, ``smooth``, ...).
        label: human-readable feature label.

    Returns:
        ``{"tag", "label", "type", "plotgroup", "parent", "expr", "properties"}``.
    """
    group = get_plot_group(model, plotgroup)
    if parent:
        container = get_plot_feature(model, plotgroup, parent)
        actual_parent: str | None = parent
    else:
        container = group
        actual_parent = None
    try:
        feature_list = container.feature()
    except Exception as exc:
        raise translate(exc, context=f"Listing features of '{actual_parent or plotgroup}'") from exc
    new_tag = tag or _unique_tag(feature_list, _tag_prefix(feature_type))
    try:
        node = feature_list.create(new_tag, feature_type)
    except Exception as exc:
        names = tags_of(feature_list)
        hint = (f"'{feature_type}' is not a valid child of "
                f"'{actual_parent or plotgroup}'. Existing children: {names}. "
                f"Known plot feature types: {', '.join(PLOT_FEATURE_TYPES[:20])}, ...")
        err = translate(exc, context=f"Creating plot feature '{new_tag}' ({feature_type})")
        err.hint = hint or err.hint
        raise err from exc
    props: dict[str, Any] = dict(properties or {})
    if label:
        try:
            node.label(str(label))
        except Exception:
            pass
    if expression is not None:
        _set_expression(node, expression)
    if props:
        set_plot_properties(model, plotgroup, props, feature=_node_path(actual_parent, new_tag))
    return {
        "tag": new_tag,
        "label": label_of(node),
        "type": type_of(node) or feature_type,
        "plotgroup": plotgroup,
        "parent": actual_parent,
        "expr": _try_property(node, "expr"),
        "properties": jprops(node),
    }


def set_plot_selection(model: Any, plotgroup: str, feature: str, *,
                       entities: Any = None, named: str | None = None,
                       all_entities: bool = False) -> dict:
    """Restrict a plot feature to a set of geometric entities.

    Plot features default to "all entities", which makes an outer surface hide
    everything inside it.  Setting the selection explicitly is what lets a 3D
    plot show, e.g., only the funnel wall while the surrounding volume stays
    semi-transparent.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag.
        feature: plot feature tag inside the group.
        entities: explicit entity numbers (1-based).
        named: tag of a component-level named selection.
        all_entities: select every entity (COMSOL default).

    Returns:
        ``{"plotgroup", "feature", "selection", "named", "all"}``.
    """
    from .jutil import jcast

    node = get_plot_feature(model, plotgroup, feature)
    try:
        selection = node.selection()
    except Exception as exc:
        raise translate(exc, context=f"Reading selection of plot feature '{feature}'") from exc
    applied: dict[str, Any] = {"plotgroup": plotgroup, "feature": feature,
                               "selection": None, "named": named,
                               "all": bool(all_entities)}
    if all_entities:
        try:
            selection.all()
            applied["selection"] = "all"
            return applied
        except Exception as exc:
            raise translate(exc, context=f"Selecting all entities of '{feature}'") from exc
    if named:
        for call in (lambda: selection.named(str(named)),
                     lambda: selection.set(str(named))):
            try:
                call()
                applied["selection"] = "named"
                return applied
            except Exception:
                continue
        raise ComsolMCPError(
            f"Could not apply named selection '{named}' to plot feature '{feature}'.",
            hint="Create it with selection_create, then pass its tag.",
            code="selection_error")
    if entities is not None:
        ids = [int(e) for e in entities]
        if not ids:
            raise ComsolMCPError(
                "Empty entity list for a plot selection.",
                hint="Pass at least one entity number (geom_entity_info lists them).",
                code="empty_selection")
        try:
            selection.set(jcast(ids))
            applied["selection"] = ids
            return applied
        except Exception as exc:
            raise translate(exc, context=f"Setting selection of plot feature '{feature}'") from exc
    return applied


def remove_plot_feature(model: Any, plotgroup: str, feature: str) -> dict:
    """Remove one plot feature (or nested attribute) from a plot group."""
    group = get_plot_group(model, plotgroup)
    parts = [p for p in str(feature).split("/") if p]
    if not parts:
        raise ComsolMCPError("A feature tag is required.", code="invalid_argument")
    node: Any = group
    for index, part in enumerate(parts):
        container = node.feature() if hasattr(node, "feature") else node
        child = _get_any(container, part)
        if child is None:
            raise NodeNotFoundError(_node_path("plots", plotgroup, feature))
        if index == len(parts) - 1:
            try:
                child.remove()
            except Exception as exc:
                raise translate(exc, context=f"Removing plot feature '{feature}'") from exc
        node = child
    return {"removed": feature, "plotgroup": plotgroup}


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------

def set_plot_properties(model: Any, plotgroup: str, properties: dict[str, Any], *,
                        feature: str | None = None) -> dict:
    """Set one or more properties on a plot group or on a plot feature.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag.
        properties: property name -> value mapping.  Values are plain Python
            values; strings are used for COMSOL expressions and enum switches
            (e.g. ``"on"``/``"off"``, ``"ThermalLight"``).  Expression strings
            may include units: ``"T"``, ``"ht.T"``, ``"300[K]"``.
        feature: plot feature tag (``"surf1"``) or nested path ``"surf1/col1"``;
            when omitted the properties are set on the plot group itself.

    Returns:
        ``{"plotgroup", "feature", "updated": [...], "properties": {...}}``.

    Raises:
        PropertyError: when a property name is invalid.  The error lists the
            available property names read live from the node.
    """
    node = get_plot_group(model, plotgroup) if not feature else \
        get_plot_feature(model, plotgroup, feature)
    applied: list[str] = []
    for name, value in dict(properties or {}).items():
        try:
            jset(node, name, value)
            applied.append(name)
        except Exception as exc:
            available: list[str] = []
            try:
                available = sorted(str(p) for p in node.properties())
            except Exception:
                pass
            raise PropertyError(
                f"Could not set property '{name}' on "
                f"{'plots/' + plotgroup + '/' + feature if feature else 'plots/' + plotgroup}: {exc}",
                path=f"plots/{plotgroup}" + (f"/{feature}" if feature else ""),
                available=available,
            ) from exc
    return {
        "plotgroup": plotgroup,
        "feature": feature,
        "updated": applied,
        "properties": jprops(node),
    }


def get_plot_properties(model: Any, plotgroup: str, feature: str | None = None) -> dict:
    """Read all properties of a plot group or plot feature (JSON-friendly)."""
    node = get_plot_group(model, plotgroup) if not feature else \
        get_plot_feature(model, plotgroup, feature)
    return {
        "plotgroup": plotgroup,
        "feature": feature,
        "tag": _try_property(node, "tag") or "",
        "label": label_of(node),
        "type": type_of(node),
        "properties": jprops(node),
    }


def _set_property_quiet(node: Any, name: str, value: Any) -> bool:
    try:
        jset(node, name, value)
        return True
    except Exception:
        return False


def _set_first_property(node: Any, names: Iterable[str], value: Any) -> str | None:
    for name in names:
        if _set_property_quiet(node, name, value):
            return name
    return None


def _split_expression(expression: str) -> list[str]:
    """Split ``"u,v,w"`` into components without breaking ``f(a,b)`` calls."""
    parts: list[str] = []
    depth = 0
    token = ""
    for char in expression:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(0, depth - 1)
        if char == "," and depth == 0:
            parts.append(token.strip())
            token = ""
            continue
        token += char
    parts.append(token.strip())
    return [p for p in parts if p]


def _set_expression(node: Any, expression: Any) -> str:
    """Set a plot feature ``expr`` property, handling scalar and vector cases.

    COMSOL plot features such as ``Surface``/``Volume`` take a scalar string
    expression, while ``ArrowSurface``/``Streamline`` take a ``String[]`` of
    components.  A comma-separated string (``"u,v,w"``) is first tried as a
    scalar; on failure it is split into a component list.
    """
    if isinstance(expression, (list, tuple)):
        jset(node, "expr", [str(part) for part in expression])
        return "expr"
    text = str(expression)
    try:
        jset(node, "expr", text)
        return "expr"
    except Exception as first_error:
        parts = _split_expression(text)
        if len(parts) > 1:
            try:
                jset(node, "expr", parts)
                return "expr"
            except Exception:
                pass
        available = []
        try:
            available = sorted(str(p) for p in node.properties())
        except Exception:
            pass
        raise PropertyError(
            f"Could not set expression '{text}': {first_error}",
            path=label_of(node) or "plot feature",
            available=available,
        ) from first_error


def _try_property(node: Any, name: str) -> Any:
    try:
        return jget(node, name)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def run_plot(model: Any, plotgroup: str, feature: str | None = None) -> dict:
    """Render a plot group (or re-run one plot feature) so it can be exported.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag.
        feature: optional feature tag to run instead of the whole group.

    Returns:
        ``{"plotgroup", "feature", "ran": True, "elapsed_ms"}``.
    """
    start = time.perf_counter()
    target = get_plot_group(model, plotgroup)
    if feature:
        target = get_plot_feature(model, plotgroup, feature)
    try:
        target.run()
    except Exception as exc:
        raise translate(exc, context=f"Rendering plot '{plotgroup}"
                                     f"{'/' + feature if feature else ''}'") from exc
    return {"plotgroup": plotgroup, "feature": feature, "ran": True,
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 1)}


# ---------------------------------------------------------------------------
# Image export
# ---------------------------------------------------------------------------

def create_image_export(model: Any, plotgroup: str, *, tag: str | None = None,
                        imagetype: str = "png",
                        properties: dict[str, Any] | None = None) -> dict:
    """Create an ``Image`` export feature bound to a plot group.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group to export.
        tag: export feature tag (auto ``img1``, ``img2``...).
        imagetype: ``png`` | ``jpeg`` | ``bmp`` | ``eps`` | ``gltf``.
        properties: extra Image export properties.

    Returns:
        ``{"tag", "plotgroup", "imagetype", "properties"}``.
    """
    fmt = _normalize_imagetype(imagetype)
    res = results(model)
    exports = res.export()
    new_tag = tag or _unique_tag(exports, "img")
    try:
        node = exports.create(new_tag, "Image")
    except Exception as exc:
        raise translate(exc, context=f"Creating image export '{new_tag}'") from exc
    jset(node, "plotgroup", plotgroup)
    jset(node, "imagetype", fmt)
    for name, value in dict(properties or {}).items():
        try:
            jset(node, name, value)
        except Exception as exc:
            raise PropertyError(
                f"Could not set image export property '{name}': {exc}",
                path=f"exports/{new_tag}",
            ) from exc
    return {"tag": new_tag, "plotgroup": plotgroup, "imagetype": fmt,
            "properties": jprops(node)}


def _normalize_imagetype(imagetype: str) -> str:
    fmt = str(imagetype or "png").strip().lower().lstrip(".")
    if fmt == "jpg":
        fmt = "jpeg"
    if fmt not in IMAGE_FILENAME_PROPERTIES:
        raise ComsolMCPError(
            f"Unsupported image type '{imagetype}'.",
            hint=f"Choose one of: {', '.join(sorted(set(IMAGE_FILENAME_PROPERTIES)))}. "
                 "Note: eps is 1D-only, gltf is 3D-only in COMSOL.",
            code="invalid_image_type",
        )
    return fmt


def export_plot_image(model: Any, plotgroup: str, path: str | Path | None = None, *,
                      width: int | None = None, height: int | None = None,
                      unit: str = "px", dpi: int | None = None,
                      imagetype: str = "png", size: str | None = None,
                      background: str | None = None, antialias: str | None = None,
                      extra_properties: dict[str, Any] | None = None,
                      tag: str | None = None, verify: bool = True,
                      directory: str | Path | None = None) -> dict:
    """Render a plot group and write it to an image file (PNG by default).

    Exact COMSOL 6.4 properties used (``API_REFERENCE.md`` §11):
    ``plotgroup``, ``imagetype``, ``<type>filename`` (``pngfilename`` ...),
    ``width``/``height`` (strings; px when ``unit="px"``), ``unit``,
    ``size``, ``resolution`` (dpi), ``background``, ``antialias``.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag to export.
        path: output file path.  When omitted a unique path is generated under
            ``<artifact_root>/<model>/<timestamp>_plots/``.
        width: image width in ``unit`` units (default 1200).
        height: image height (default 900).
        unit: ``px`` (default) | ``mm`` | ``in``.
        dpi: optional ``resolution`` property (e.g. 150).
        imagetype: ``png`` (default) | ``jpeg`` | ``bmp`` | ``eps`` | ``gltf``.
        size: COMSOL size preset: ``manualprint`` | ``manualweb`` | ``current``
            | ``presentation``.  Leave ``None`` for manual width/height.
        background: ``current`` | ``color`` | ``transparent``.
        antialias: ``on`` | ``off``.
        extra_properties: any additional Image export properties.
        tag: explicit export feature tag.
        verify: validate the written file (Pillow dimensions for raster types).
        directory: directory for the generated path when ``path`` is None.

    Returns:
        ``{"path", "plotgroup", "imagetype", "size", "width", "height",
        "format", "valid", "export_tag", "elapsed_ms"}``.
    """
    fmt = _normalize_imagetype(imagetype)
    if path is None:
        directory = Path(directory) if directory else \
            workspace.run_dir(model_name(model), "plots")
        stem = f"{plotgroup}_{time.strftime('%H%M%S')}"
        path = workspace.unique_path(directory, stem, IMAGE_SUFFIXES[fmt])
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    target.parent.mkdir(parents=True, exist_ok=True)

    props: dict[str, Any] = {
        "plotgroup": plotgroup,
        "imagetype": fmt,
        IMAGE_FILENAME_PROPERTIES[fmt]: str(target),
        "width": str(int(width if width is not None else 1200)),
        "height": str(int(height if height is not None else 900)),
        "unit": str(unit or "px"),
    }
    if size:
        props["size"] = size
    if dpi is not None:
        props["resolution"] = str(int(dpi))
    if background:
        props["background"] = background
    if antialias:
        props["antialias"] = antialias
    props.update(extra_properties or {})

    start = time.perf_counter()
    export = create_image_export(model, plotgroup, tag=tag, imagetype=fmt,
                                 properties=props)
    try:
        node = results(model).export(export["tag"])
        node.run()
    except Exception as exc:
        raise ExportError(
            f"Image export of plot group '{plotgroup}' failed: {exc}",
            hint="Check that the plot group renders (plot_run) and that the dataset "
                 "attached to it has a solution. For eps use a 1D group; gltf requires 3D.",
        ) from exc
    info = describe_image_file(target, verify=verify)
    if not info.get("exists") or not info.get("size"):
        # COMSOL may append a format-specific suffix (notably gltf -> .glb).
        for candidate in (Path(str(target) + ".glb"), Path(str(target) + ".gltf")):
            candidate_info = describe_image_file(candidate, verify=verify)
            if candidate_info.get("exists") and candidate_info.get("size"):
                info = candidate_info
                info["resolved_from"] = str(target)
                break
        else:
            matches = sorted(target.parent.glob(target.name + "*"))
            if matches:
                info = describe_image_file(matches[0], verify=verify)
                info["resolved_from"] = str(target)
    if not info.get("exists") or not info.get("size"):
        raise ExportError(
            f"COMSOL did not write the image file {target} "
            f"(plotgroup '{plotgroup}', imagetype '{fmt}').",
            hint="This can happen for unsupported formats (e.g. gltf in headless "
                 "COMSOL 6.4); use png/jpeg/bmp for raster images or eps for 1D "
                 "plot groups.",
        )
    info.update({
        "plotgroup": plotgroup,
        "imagetype": fmt,
        "export_tag": export["tag"],
        "requested_width": _safe_int(props["width"]),
        "requested_height": _safe_int(props["height"]),
        "elapsed_ms": round((time.perf_counter() - start) * 1000, 1),
    })
    return info


def export_plot_images(model: Any, plotgroups: Iterable[str],
                       directory: str | Path | None = None, **kwargs: Any) -> list[dict]:
    """Export several plot groups in one call (one image file per group)."""
    directory = Path(directory) if directory else \
        workspace.run_dir(model_name(model), "plots")
    images: list[dict] = []
    for index, plotgroup in enumerate(plotgroups, 1):
        images.append(export_plot_image(model, plotgroup, directory=directory,
                                        **kwargs))
    return images


def describe_image_file(path: str | Path, *, verify: bool = True) -> dict:
    """Describe an image file and (for raster formats) validate it with Pillow.

    Returns ``{"path", "exists", "size", "suffix", "width", "height",
    "format", "valid", "error"?}``.  ``width``/``height`` are the *actual*
    pixel dimensions read back by Pillow, not the requested ones.
    """
    target = Path(path)
    data: dict[str, Any] = {
        "path": str(target),
        "exists": target.exists(),
        "size": target.stat().st_size if target.exists() else None,
        "suffix": target.suffix,
        "width": None,
        "height": None,
        "format": None,
        "valid": False,
    }
    if not target.exists():
        data["error"] = "file was not created"
        return data
    if not verify:
        data["valid"] = data["size"] > 0
        return data
    if target.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp", ".gif"):
        data["valid"] = data["size"] > 0
        data["format"] = target.suffix.lstrip(".").lower()
        return data
    try:
        from PIL import Image as PILImage

        with PILImage.open(target) as image:
            image.load()
            data["width"], data["height"] = image.size
            data["format"] = image.format
            data["mode"] = image.mode
        data["valid"] = bool(data["width"] and data["height"] and data["size"] > 0)
    except Exception as exc:  # pragma: no cover - Pillow is a hard dependency
        data["error"] = f"Pillow could not open the image: {exc}"
        data["valid"] = False
    return data


# ---------------------------------------------------------------------------
# Plot data extraction
# ---------------------------------------------------------------------------

def get_plot_data(model: Any, plotgroup: str, *, feature: str | None = None,
                  render_index: int = 0, max_points: int = 20000) -> dict:
    """Extract the raw data vectors a rendered plot feature holds.

    COMSOL exposes rendered plot data through
    ``ResultFeature.getData(renderIndex, groupIndex, dataType)``; the available
    data-type names come from ``getDataTypes(renderIndex)`` and the number of
    groups from ``getGroups(renderIndex)``.  In COMSOL 6.4 a ``LineGraph``
    typically has one data type ``"Height"`` (the y-values in parameter order),
    a 3D ``Surface`` has ``"Color"`` (the expression values).  The plot group
    must be rendered (``plot_run``) first — this function runs it automatically
    when needed.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag.
        feature: plot feature tag to read (defaults to the first feature).
        render_index: render type index (usually 0; see ``getRenderGroups()``).
        max_points: cap per returned array.

    Returns:
        ``{"plotgroup", "feature", "render_index", "data_types": [...],
        "arrays": [[...], ...], "labels": [...], "n_arrays", "n_points",
        "truncated"}``.
    """
    from .jutil import jsonify

    group = get_plot_group(model, plotgroup)
    if feature is None:
        features = list_plot_features(model, plotgroup)
        if not features:
            raise ComsolMCPError(
                f"Plot group '{plotgroup}' has no plot features to extract data from.",
                hint="Add a feature with plot_add_feature (e.g. LineGraph) first.",
                code="no_plot_features",
            )
        feature = features[0]["tag"]
    node = get_plot_feature(model, plotgroup, feature)
    try:  # make sure the render data exists
        group.run()
    except Exception:
        pass

    data_types: list[str] = []
    try:
        data_types = [jstr(t) for t in node.getDataTypes(int(render_index))]
    except Exception:
        pass
    if not data_types:
        # Fallback for features whose data types are only exposed after a run.
        try:
            node.run()
        except Exception:
            pass
        try:
            data_types = [jstr(t) for t in node.getDataTypes(int(render_index))]
        except Exception:
            data_types = []
    if not data_types:
        raise ComsolMCPError(
            f"Plot feature '{plotgroup}/{feature}' exposes no render data types.",
            hint="Run the plot first (plot_run) and check it renders without warnings. "
                 "Raw-data extraction is only supported for features COMSOL renders.",
            code="plot_data_error",
        )
    arrays: list[list[float]] = []
    labels: list[str] = []
    for data_type in data_types:
        n_groups = 1
        try:
            n_groups = max(1, int(node.getGroups(int(render_index))))
        except Exception:
            pass
        for group_index in range(n_groups):
            try:
                raw = node.getData(int(render_index), int(group_index), data_type)
            except Exception:
                continue
            values = _floats(raw)
            if values:
                arrays.append(values)
                suffix = f"[{group_index}]" if n_groups > 1 else ""
                labels.append(f"{data_type}{suffix}")
    if not arrays:
        raise ComsolMCPError(
            f"Could not extract plot data from '{plotgroup}/{feature}'.",
            hint="The feature returned no data vectors. Render it with plot_run first.",
            code="plot_data_error",
        )
    truncated = any(len(a) > max_points for a in arrays)
    cropped = [a[:max_points] for a in arrays]
    return {
        "plotgroup": plotgroup,
        "feature": feature,
        "render_index": int(render_index),
        "data_types": data_types,
        "labels": labels,
        "arrays": [jsonify(a) for a in cropped],
        "n_arrays": len(arrays),
        "n_points": max(len(a) for a in arrays),
        "truncated": truncated,
    }


def _floats(raw: Any) -> list[float]:
    """Convert a Java float[] (or nested list) into a flat Python float list."""
    if raw is None:
        return []
    try:
        if hasattr(raw, "__len__") and len(raw) and hasattr(raw[0], "__len__"):
            return [float(x) for row in raw for x in row]
    except Exception:
        pass
    try:
        return [float(x) for x in raw]
    except Exception:
        return []


def export_plot_data_csv(model: Any, plotgroup: str, path: str | Path | None = None, *,
                         feature: str | None = None,
                         headers: Iterable[str] | None = None,
                         directory: str | Path | None = None,
                         max_points: int = 20000) -> dict:
    """Write the raw rendered data of a plot feature to a CSV file.

    Typical use: a ``LineGraph`` (1D plot group) exports its y-values ("Height"
    data type) as CSV columns; a 3D ``Surface`` exports its "Color" values.
    The plot group is rendered first if needed.

    Returns:
        ``{"path", "size", "rows", "columns", "headers", "feature"}``.
    """
    data = get_plot_data(model, plotgroup, feature=feature, max_points=max_points)
    arrays: list[list[Any]] = data["arrays"]
    n_rows = max((len(a) for a in arrays), default=0)
    names = list(headers) if headers else list(data["labels"])
    if path is None:
        directory = Path(directory) if directory else \
            workspace.run_dir(model_name(model), "plotdata")
        path = workspace.unique_path(directory, f"{plotgroup}_data", ".csv")
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(",".join(names) + "\n")
        for row in range(n_rows):
            values = []
            for array in arrays:
                value = array[row] if row < len(array) else ""
                values.append(str(value))
            handle.write(",".join(values) + "\n")
    return {
        "path": str(target),
        "size": target.stat().st_size,
        "rows": n_rows,
        "columns": len(arrays),
        "headers": names,
        "feature": data["feature"],
        "data_types": data["data_types"],
    }


# ---------------------------------------------------------------------------
# Convenience: one-call plot
# ---------------------------------------------------------------------------

#: plot_quick ``plot_type`` aliases -> (plot group type, feature type)
_QUICK_TYPES: dict[str, tuple[str, str]] = {
    "surface": ("PlotGroup3D", "Surface"),
    "volume": ("PlotGroup3D", "Volume"),
    "slice": ("PlotGroup3D", "Slice"),
    "isosurface": ("PlotGroup3D", "Isosurface"),
    "contour": ("PlotGroup3D", "Contour"),
    "arrow_surface": ("PlotGroup3D", "ArrowSurface"),
    "arrow_volume": ("PlotGroup3D", "ArrowVolume"),
    "arrow_line": ("PlotGroup3D", "ArrowLine"),
    "streamline": ("PlotGroup3D", "Streamline"),
    "line": ("PlotGroup1D", "LineGraph"),
    "linegraph": ("PlotGroup1D", "LineGraph"),
    "point": ("PlotGroup1D", "PointGraph"),
    "global": ("PlotGroup1D", "Global"),
    "surface2d": ("PlotGroup2D", "Surface"),
    "contour2d": ("PlotGroup2D", "Contour"),
    "arrow2d": ("PlotGroup2D", "ArrowSurface"),
    "streamline2d": ("PlotGroup2D", "Streamline"),
}

#: Dimension-agnostic aliases that are remapped for 2D / 1D models.
_QUICK_DIM_AWARE: dict[str, dict[int, str]] = {
    "surface": {2: "surface2d", 1: "line"},
    "contour": {2: "contour2d"},
    "arrow_surface": {2: "arrow2d"},
    "streamline": {2: "streamline2d"},
    "volume": {2: "surface2d"},
    "slice": {2: "surface2d"},
    "isosurface": {2: "contour2d"},
}


def model_space_dim(model: Any) -> int:
    """Return the space dimension (1/2/3) of a model's first component geometry."""
    try:
        jm = java_model(model)
        comps = jm.component()
        for ctag in [str(t) for t in comps.tags()]:
            comp = comps.get(ctag)
            geoms = comp.geom()
            for gtag in [str(t) for t in geoms.tags()]:
                return int(geoms.get(gtag).getSDim())
    except Exception:
        pass
    return 3


def plot_quick(model: Any, expression: str, *, plot_type: str = "surface",
               dataset: str | None = None, width: int = 1200, height: int = 900,
               imagetype: str = "png", colortable: str | None = None,
               title: str | None = None, plotgroup: str | None = None,
               path: str | Path | None = None, unit: str = "px",
               directory: str | Path | None = None,
               extra_feature_properties: dict[str, Any] | None = None,
               extra_image_properties: dict[str, Any] | None = None) -> dict:
    """Create (or reuse) a plot group, render it and export one image.

    One-call ergonomics for agents::

        plot_quick(model, "T", plot_type="surface", dataset="dset1")

    Args:
        model: MPh model or raw COMSOL Java model.
        expression: COMSOL expression to plot, e.g. ``"T"``, ``"ht.T"``,
            ``"sqrt(u^2+v^2)"``.  Vector expressions for arrows/streamlines are
            comma-separated, e.g. ``"u,v,w"``.
        plot_type: ``surface`` (3D, default) | ``volume`` | ``slice`` |
            ``isosurface`` | ``contour`` | ``arrow_surface`` | ``arrow_volume``
            | ``arrow_line`` | ``streamline`` | ``line``/``linegraph`` |
            ``point`` | ``global`` | ``surface2d`` | ``contour2d`` | ``arrow2d``.
        dataset: dataset tag; COMSOL's default dataset is used when omitted.
        width: image width px (default 1200).
        height: image height px (default 900).
        imagetype: ``png`` (default) | ``jpeg`` | ``bmp``.
        colortable: COMSOL color table name (e.g. ``"ThermalLight"``, ``"Rainbow"``,
            ``"GrayScale"``).
        title: plot group title.
        plotgroup: reuse/create this plot group tag; a fresh group is created
            when omitted.
        path: output file path; auto-generated under the artifact root otherwise.
        unit: image size unit (``px`` default).
        directory: directory for the auto-generated path when ``path`` is None.
        extra_feature_properties: extra properties for the plot feature.
        extra_image_properties: extra properties for the Image export.

    Returns:
        ``{"plotgroup", "feature", "path", "size", "width", "height",
        "format", "valid", ...}``.
    """
    key = str(plot_type).strip().lower().replace(" ", "_").replace("-", "_")
    if key not in _QUICK_TYPES:
        raise ComsolMCPError(
            f"Unknown plot_type '{plot_type}'.",
            hint=f"Valid plot types: {', '.join(sorted(_QUICK_TYPES))}.",
            code="invalid_plot_type",
        )
    sdim = model_space_dim(model)
    if key in _QUICK_DIM_AWARE and sdim in _QUICK_DIM_AWARE[key]:
        key = _QUICK_DIM_AWARE[key][sdim]
    group_type, feature_type = _QUICK_TYPES[key]
    group_config: dict[str, Any] = {}
    if title:
        group_config["title"] = title
    if plotgroup:
        # Reuse existing group when it exists, otherwise create it.
        try:
            get_plot_group(model, plotgroup)
            if dataset:
                attach_dataset(model, plotgroup, dataset)
            group = {"tag": plotgroup}
        except NodeNotFoundError:
            group = create_plot_group(model, group_type, tag=plotgroup,
                                      dataset=dataset, **group_config)
    else:
        group = create_plot_group(model, group_type, dataset=dataset, **group_config)
    feature_props: dict[str, Any] = dict(extra_feature_properties or {})
    if colortable:
        feature_props["colortable"] = colortable
    feature = add_plot_feature(model, group["tag"], feature_type,
                               expression=expression, properties=feature_props or None)
    run_plot(model, group["tag"])
    image = export_plot_image(model, group["tag"], path, width=width, height=height,
                              unit=unit, imagetype=imagetype, directory=directory,
                              extra_properties=extra_image_properties)
    image.update({"plotgroup": group["tag"], "feature": feature["tag"],
                  "plot_type": key})
    return image
