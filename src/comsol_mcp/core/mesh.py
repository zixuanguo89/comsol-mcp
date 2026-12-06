"""Foundational meshing helpers for COMSOL's clientapi ``MeshSequence``.

A COMSOL model has one or more **mesh sequences** per component.  Each sequence
is a list of **mesh features** (``Size``, ``FreeTet``, ``Sweep``, ``BndLayer``,
...) that are built in order by ``mesh.run()``.  Some features own **child
features** (a ``BndLayer`` owns a ``BndLayerProp`` that carries the layer
thickness parameters).

Conventions discovered on live COMSOL 6.4 (clientapi, see
``research/api_docs/API_REFERENCE.md`` section 8):

* create a sequence: ``component.mesh().create("mesh1", "geom1")``;
* when ``mesh.automatic(False)``, COMSOL pre-creates ``size`` (MeshSizeDefault)
  plus the default domain feature (``ftet1`` / ``ftri1``); those can be removed
  or reordered with ``mesh.feature().remove()`` / ``move()``;
* **mesh selections need a geometric dimension** — unlike physics features the
  feature type does not carry it: call ``feature.selection().geom(geomTag, dim)``
  *before* ``set([...])`` / ``all()`` / ``named(...)`` or COMSOL raises
  "entity dimension not specified";
* selection dimensions: ``FreeTet``/``Sweep``/``BndLayer`` select **domains**
  (dimension 3 in 3D, 2 in 2D); ``FreeTri``/``Map`` select faces in 3D (dim 2)
  and domains in 2D; ``BndLayerProp`` selects faces in 3D (dim 2);
* boundary layers only appear when the ``BndLayerProp`` child has a face
  selection (COMSOL's default child selection is *empty*): a block meshed with
  ``FreeTet`` + ``BndLayer`` + ``BndLayerProp`` gives tetrahedra **and** prisms;
* statistics: ``getNumElem([type])``, ``getNumVertex()``, ``getMinQuality()``,
  ``getMeanQuality()``, ``getTypes()``, ``hasSecondOrderElements()``,
  ``getSDim()``, ``getVolume()``, ``getMaxVolume()``; per-element owner entities
  come from ``getElemEntity(type)`` (fan out with ``numpy.bincount``);
  ``getMaxQuality`` does **not** exist in the clientapi worker (only min/mean);
* mesh export is two-stage: ``mesh.export()`` returns a setting object
  (allowed ``type`` values are ``nativebin, nativeascii, 3mf, nastran, plybin,
  plyascii, sectionwise, stlbin, stlascii``; there is **no** ``vtu`` in 6.4),
  then ``mesh.export(filename)`` writes the file and returns its actual path
  (COMSOL may append an extension such as ``.nas``).

This module is tool-agnostic and returns small JSON-safe dictionaries; the MCP
tools live in :mod:`comsol_mcp.tools.mesh_tools`.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from ..errors import ComsolMCPError, ExportError, NodeNotFoundError, translate
from .. import catalog
from . import workspace
from .jutil import as_entity_list, jcast, jget, jprops, jset, jstr, label_of, tags_of, tag_of, type_of

#: Mesh export types accepted by MeshExport.set("type", ...) in COMSOL 6.4.
EXPORT_TYPES = ("nativebin", "nativeascii", "3mf", "nastran", "plybin",
                "plyascii", "sectionwise", "stlbin", "stlascii")

#: Friendly aliases -> canonical MeshExport type string.
EXPORT_ALIASES = {
    "stl": "stlbin",
    "stlbin": "stlbin",
    "stlascii": "stlascii",
    "stl_ascii": "stlascii",
    "stl_binary": "stlbin",
    "nastran": "nastran",
    "nas": "nastran",
    "3mf": "3mf",
    "ply": "plybin",
    "plybin": "plybin",
    "plyascii": "plyascii",
    "native": "nativebin",
    "nativebin": "nativebin",
    "nativeascii": "nativeascii",
    "mphtxt": "nativebin",
    "sectionwise": "sectionwise",
}

#: File extensions COMSOL (or we) use for each export type.
EXPORT_EXTENSIONS = {
    "stlbin": ".stl",
    "stlascii": ".stl",
    "nastran": ".nas",
    "3mf": ".3mf",
    "plybin": ".ply",
    "plyascii": ".ply",
    "nativebin": ".mphtxt",
    "nativeascii": ".mphtxt",
    "sectionwise": ".txt",
}

#: Default entity dimension for a mesh feature type relative to the mesh
#: geometric dimension (``sdim``); ``None`` = user must supply it.
_FEATURE_DIM_OFFSET: dict[str, int | None] = {
    "FreeTet": 0,
    "FreeTri": -1,   # faces in 3D, domains in 2D (clamped to >= 1)
    "FreeQuad": -1,
    "Map": -1,
    "Sweep": 0,
    "BndLayer": 0,
    "BndLayerProp": -1,
    "Size": 0,
    "SizeExpression": 0,
    "Distribution": 0,
    "Import": 0,
    "Refine": 0,
    "Adapt": 0,
    "Convert": 0,
    "Copy": 0,
    "CopyDomain": 0,
    "CopyFace": -1,
    "CopyEdge": -2,
    "CornerRefinement": -2,
    "Vertex": -3,
}

#: Feature types whose selection is "all entities" by default in the helper tools.
_ALL_DOMAIN_TYPES = {"FreeTet", "Sweep", "BndLayer", "FreeTri", "FreeQuad", "Map"}
_ALL_BOUNDARY_TYPES = {"FreeTri", "FreeQuad", "Map"}

#: Properties that are build metadata and should not be shown to the LLM.
_BUILD_PROPS = re.compile(r"^(build(time|info|note|details|output)|hashkey|nodefaultvalues)$", re.I)

_MESH_TAG = re.compile(r"^mesh\d+$")


# ---------------------------------------------------------------------------
# Model / node resolution
# ---------------------------------------------------------------------------

def _java(model: Any):
    """Return the COMSOL clientapi model for an MPh model or a Java model."""
    java = getattr(model, "java", None)
    return java if java is not None else model


def model_name(model: Any) -> str:
    try:
        return jstr(_java(model).name())
    except Exception:
        return "model"


def _component(model: Any, component: str | None = None):
    """Return a component node; ``None`` selects the only/first component."""
    java = _java(model)
    tags = [jstr(t) for t in java.component().tags()]
    if not tags:
        raise ComsolMCPError(
            "The model has no component; nothing can be meshed.",
            hint="Create a component + geometry first (model_create / geometry tools).",
            code="no_component",
        )
    if component is None:
        return java.component(tags[0])
    if component not in tags:
        raise ComsolMCPError(
            f"Component '{component}' does not exist.",
            hint=f"Components in this model: {tags}",
            code="component_not_found",
            details={"available": tags},
        )
    return java.component(component)


def _mesh_tags(component) -> list[str]:
    try:
        return [jstr(t) for t in component.mesh().tags()]
    except Exception:
        return []


def _geom_tags(component) -> list[str]:
    try:
        return [jstr(t) for t in component.geom().tags()]
    except Exception:
        return []


def _find_component_for_mesh(model: Any, mesh_tag: str | None,
                             component: str | None = None):
    """Locate the component that owns ``mesh_tag`` (or the first mesh sequence)."""
    java = _java(model)
    if component is not None:
        comp = _component(model, component)
        _mesh_tags(comp)  # validates component exists
        return comp
    candidates = []
    for comp_tag in [jstr(t) for t in java.component().tags()]:
        comp = java.component(comp_tag)
        tags = _mesh_tags(comp)
        if mesh_tag is None:
            if tags:
                candidates.append(comp)
        elif mesh_tag in tags:
            candidates.append(comp)
    if not candidates:
        if mesh_tag is None:
            raise ComsolMCPError(
                "The model has no mesh sequence.",
                hint="Create one with mesh_create_sequence(geometry='geom1').",
                code="no_mesh",
            )
        available = []
        for comp_tag in [jstr(t) for t in java.component().tags()]:
            available.extend(f"{comp_tag}/{tag}"
                             for tag in _mesh_tags(java.component(comp_tag)))
        raise ComsolMCPError(
            f"Mesh sequence '{mesh_tag}' was not found.",
            hint=f"Available mesh sequences: {available}. Use mesh_list to inspect.",
            code="mesh_not_found",
            details={"available": available},
        )
    if len(candidates) > 1 and mesh_tag is not None:
        names = [jstr(c.tag()) for c in candidates]
        raise ComsolMCPError(
            f"Mesh sequence tag '{mesh_tag}' is ambiguous across components {names}.",
            hint="Pass component='comp1' to select one.",
            code="ambiguous_mesh",
            details={"available": names},
        )
    return candidates[0]


def find_sequence(model: Any, mesh: str | None = None,
                  component: str | None = None):
    """Return ``(component_node, mesh_sequence)`` for a mesh tag (or the first)."""
    comp = _find_component_for_mesh(model, mesh, component)
    tags = _mesh_tags(comp)
    tag = mesh or (tags[0] if tags else None)
    if tag is None:
        raise ComsolMCPError("The model has no mesh sequence.", code="no_mesh")
    sequence = comp.mesh(tag)
    return comp, sequence


def _unique_tag(container, base: str) -> str:
    try:
        candidate = jstr(container.uniquetag(base))
        if candidate:
            return candidate
    except Exception:
        pass
    existing = {jstr(t) for t in container.tags()}
    index = 1
    while f"{base}{index}" in existing:
        index += 1
    return f"{base}{index}"


def _feature_tags(sequence) -> list[str]:
    try:
        return [jstr(t) for t in sequence.feature().tags()]
    except Exception:
        return []


def find_feature(sequence, feature: str | None):
    """Return one mesh feature (default: the last domain-meshing feature)."""
    tags = _feature_tags(sequence)
    if not tags:
        raise ComsolMCPError(
            "The mesh sequence has no features.",
            hint="Add one with mesh_free_tet / mesh_add_feature.",
            code="no_mesh_feature",
        )
    if feature is None:
        return sequence.feature().get(tags[-1])
    if feature not in tags:
        raise ComsolMCPError(
            f"Mesh feature '{feature}' does not exist in this sequence.",
            hint=f"Available features: {tags}. Use mesh_features to inspect.",
            code="mesh_feature_not_found",
            details={"available": tags},
        )
    return sequence.feature().get(feature)


# -- public helpers shared with the MCP tool layer -------------------------

def unique_feature_tag(sequence, base: str = "f") -> str:
    """Generate a unique mesh-feature tag inside a mesh sequence."""
    return _unique_tag(sequence.feature(), base)


def read_properties(feature, *, include_build: bool = False) -> dict[str, Any]:
    """Read the JSON-safe properties of a mesh feature (build metadata skipped)."""
    return _read_props(feature, include_build=include_build)


def selection_summary(feature) -> dict | None:
    """Read a mesh feature's geometric selection (entities/named/dim)."""
    return _selection_summary(feature)


def apply_selection(feature, geom_tag: str, dim: int | None, *,
                    entities: list[int] | None = None, named: str | None = None,
                    all_entities: bool = False) -> dict | None:
    """Assign a dimension-aware geometric selection to a mesh feature."""
    return _apply_selection(feature, geom_tag, dim, entities=entities,
                            named=named, all_entities=all_entities)



# ---------------------------------------------------------------------------
# Feature type catalog / validation
# ---------------------------------------------------------------------------

def available_feature_types(sdim: int = 3) -> list[str]:
    """Valid mesh feature type strings for a geometric dimension."""
    dimension = "3" if int(sdim or 3) >= 3 else ("2" if int(sdim) == 2 else "1")
    types = [item["type"] for item in catalog.mesh_features(dimension)]
    if not types:  # catalog missing: fall back to the mined list
        types = ["MeshSizeDefault", "Size", "SizeExpression", "Distribution",
                 "FreeTri", "FreeTet", "FreeQuad", "Map", "Edge", "Sweep",
                 "BndLayer", "BndLayerProp", "CornerRefinement", "CornerProp",
                 "Vertex", "Convert", "Refine", "Adapt", "Scale", "Import", "Copy",
                 "CopyFace", "CopyEdge", "CopyDomain", "IdenticalMesh", "Reference",
                 "Finalize", "DeleteEntities", "MergeEntities", "JoinEntities",
                 "RemeshDomains", "RemeshFaces"]
    return types


def validate_feature_type(feature_type: str, sdim: int = 3) -> str:
    """Validate/normalise a mesh feature type; actionable error when invalid."""
    text = (feature_type or "").strip()
    types = available_feature_types(sdim)
    for candidate in types:
        if candidate.lower() == text.lower():
            return candidate
    # A few types exist but are missing from the completion-DB catalog.
    extras = {"Finalize": "Finalize", "MeshSizeDefault": "MeshSizeDefault"}
    for candidate in extras:
        if candidate.lower() == text.lower():
            return extras[candidate]
    matches = [candidate for candidate in types if text.lower() in candidate.lower()]
    hint = f"Valid mesh features for {sdim}D: {types}"
    if matches:
        hint = f"Did you mean {matches}? Valid mesh features for {sdim}D: {types}"
    raise ComsolMCPError(
        f"Unknown mesh feature type '{feature_type}'.",
        hint=hint,
        code="unknown_mesh_feature",
        details={"available": types},
    )


def default_entity_dim(feature_type: str, sdim: int) -> int | None:
    """Default selection dimension for a mesh feature type (see module docs).

    * domain-meshing features (``FreeTet``, ``Sweep``, ``BndLayer``, ``Size``)
      select domains: dimension == geometric dimension;
    * surface features select faces in 3D but domains in 2D
      (``FreeTri``/``FreeQuad``/``Map``);
    * ``BndLayerProp`` selects faces in 3D (dimension 2) and edges in 2D
      (dimension 1), i.e. ``sdim - 1``.
    """
    sdim = int(sdim)
    if feature_type in ("FreeTri", "FreeQuad", "Map"):
        return sdim if sdim <= 2 else sdim - 1
    offset = _FEATURE_DIM_OFFSET.get(feature_type)
    if offset is None:
        return sdim
    return max(0, sdim + int(offset))


# ---------------------------------------------------------------------------
# Reading state
# ---------------------------------------------------------------------------

def _read_props(feature, *, include_build: bool = False) -> dict[str, Any]:
    props: dict[str, Any] = {}
    try:
        names = [jstr(name) for name in feature.properties()]
    except Exception:
        return props
    for name in names:
        if not include_build and _BUILD_PROPS.match(name):
            continue
        try:
            values = feature.getStringArray(name)
            items = [jstr(value) for value in values]
            props[name] = items[0] if len(items) == 1 else items
        except Exception:
            try:
                props[name] = jstr(feature.getString(name))
            except Exception:
                continue
    return props


def _selection_summary(feature) -> dict | None:
    try:
        selection = feature.selection()
    except Exception:
        return None
    info: dict[str, Any] = {}
    try:
        entities = as_entity_list(selection.entities())
        info["entities"] = entities[:200]
        if len(entities) > 200:
            info["entities_truncated"] = len(entities) - 200
    except Exception:
        pass
    try:
        named = jstr(selection.named())
        if named:
            info["named"] = named
    except Exception:
        pass
    try:
        if hasattr(selection, "isAll") and bool(selection.isAll()):
            info["all"] = True
    except Exception:
        pass
    try:
        info["dim"] = int(selection.dim())
    except Exception:
        pass
    try:
        info["geom"] = jstr(selection.geom())
    except Exception:
        pass
    return info


def _int_array(values) -> Any:
    """Cast a Python int sequence to a Java ``int[]`` (also for empty lists).

    ``mph``'s ``cast([])`` produces a ``String[]`` for empty lists (the element
    type cannot be inferred), which does not match COMSOL's ``set(int[])``
    overloads, so empty selections must be cast through a numpy int array.
    """
    import numpy as np

    return jcast(np.asarray([int(value) for value in values or []], dtype=np.int32))


def _apply_selection(feature, geom_tag: str, dim: int | None, *,
                     entities: list[int] | None = None, named: str | None = None,
                     all_entities: bool = False) -> dict | None:
    """Assign a geometric selection to a mesh feature (dimension-aware)."""
    if entities is None and not named and not all_entities:
        return _selection_summary(feature)
    try:
        selection = feature.selection()
    except Exception as exc:  # pragma: no cover
        raise ComsolMCPError(f"Mesh feature has no selection: {exc}",
                             code="selection_error") from exc
    if dim is not None:
        try:
            selection.geom(geom_tag, int(dim))
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not set selection dimension {dim} on this mesh feature: {exc}",
                hint="Pass entity_dim explicitly (3=domains, 2=boundaries, 1=edges, 0=points).",
                code="selection_error",
            ) from exc
    try:
        if all_entities:
            selection.all()
        elif named:
            selection.named(named)
        else:
            selection.set(_int_array(entities))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not assign the mesh selection: {str(exc).strip().splitlines()[0][:250]}",
            hint="Entity numbers depend on the geometry; check them with geometry/tree "
                 "entity tools and pass entity_dim (3=domains, 2=boundaries, ...).",
            code="selection_error",
        ) from exc
    return _selection_summary(feature)


def feature_overview(feature) -> dict:
    """JSON-safe overview of one mesh feature."""
    info: dict[str, Any] = {
        "tag": tag_of(feature),
        "label": label_of(feature),
        "type": jstr(type_of(feature)) or None,
    }
    try:
        info["active"] = bool(feature.isActive())
    except Exception:
        pass
    selection = _selection_summary(feature)
    if selection:
        info["selection"] = selection
    return info


def list_features(sequence) -> list[dict]:
    """List the features of a mesh sequence (children included, one level deep)."""
    out: list[dict] = []
    try:
        features = sequence.feature()
        tags = [jstr(t) for t in features.tags()]
    except Exception:
        return out
    for tag in tags:
        try:
            feature = features.get(tag)
        except Exception:
            continue
        item = feature_overview(feature)
        item["properties"] = _read_props(feature)
        children = []
        try:
            child_tags = [jstr(t) for t in feature.feature().tags()]
        except Exception:
            child_tags = []
        for child_tag in child_tags:
            try:
                child = feature.feature().get(child_tag)
            except Exception:
                continue
            child_item = feature_overview(child)
            child_item["properties"] = _read_props(child)
            children.append(child_item)
        if children:
            item["children"] = children
        out.append(item)
    return out


def sequence_info(component, sequence) -> dict:
    """Overview of one mesh sequence with basic statistics (cheap)."""
    info: dict[str, Any] = {
        "tag": tag_of(sequence),
        "label": label_of(sequence),
        "geom": jstr(sequence.geom()) or None,
        "component": jstr(component.tag()),
        "auto_mesh_size": None,
        "features": [tag_of(sequence.feature().get(tag))
                     for tag in _feature_tags(sequence)],
    }
    try:
        info["is_automatic"] = bool(sequence.isAutomatic())
    except Exception:
        pass
    try:
        info["is_complete"] = bool(sequence.isComplete())
        info["is_empty"] = bool(sequence.isEmpty())
    except Exception:
        pass
    try:
        info["n_elem"] = int(sequence.getNumElem())
    except Exception:
        pass
    return info


def list_sequences(model: Any, component: str | None = None) -> list[dict]:
    """List all mesh sequences of a model (all components unless ``component``)."""
    java = _java(model)
    out: list[dict] = []
    comp_tags = [jstr(t) for t in java.component().tags()]
    for comp_tag in comp_tags:
        if component is not None and comp_tag != component:
            continue
        comp = java.component(comp_tag)
        for tag in _mesh_tags(comp):
            try:
                out.append(sequence_info(comp, comp.mesh(tag)))
            except Exception:
                out.append({"tag": tag, "component": comp_tag, "error": "unreadable"})
    return out


def mesh_dimension_hint(model: Any) -> int | None:
    """Best-effort geometric dimension of the model (from meshes or geometries)."""
    java = _java(model)
    try:
        comp_tags = [jstr(t) for t in java.component().tags()]
    except Exception:
        return None
    for comp_tag in comp_tags:
        comp = java.component(comp_tag)
        for tag in _mesh_tags(comp):
            try:
                return int(comp.mesh(tag).getSDim())
            except Exception:
                continue
        for geom_tag in _geom_tags(comp):
            try:
                return int(comp.geom(geom_tag).getSDim())
            except Exception:
                continue
    return None


# ---------------------------------------------------------------------------
# Creating sequences and features
# ---------------------------------------------------------------------------

def create_sequence(model: Any, *, geometry: str | None = None,
                    tag: str | None = None, component: str | None = None,
                    auto_size: int | None = None,
                    automatic: bool | None = None,
                    model_ref: Any = None) -> dict:
    """Create a mesh sequence on a geometry (defaults: first component/geometry)."""
    if component is not None:
        comp = _component(model, component)
        geoms = _geom_tags(comp)
        if not geoms:
            raise ComsolMCPError(
                f"Component '{jstr(comp.tag())}' has no geometry to mesh.",
                hint="Create a geometry first (geometry tools / model_create).",
                code="no_geometry",
            )
        geom_tag = geometry or geoms[0]
        if geometry and geometry not in geoms:
            raise ComsolMCPError(
                f"Geometry '{geometry}' does not exist in component '{jstr(comp.tag())}'.",
                hint=f"Available geometries: {geoms}",
                code="geometry_not_found",
                details={"available": geoms},
            )
    else:
        comp = None
        geom_tag = geometry
        java = _java(model)
        for comp_tag in [jstr(t) for t in java.component().tags()]:
            candidate = java.component(comp_tag)
            geoms = _geom_tags(candidate)
            if geometry is not None and geometry in geoms:
                comp = candidate
                geom_tag = geometry
                break
            if geometry is None and geoms:
                comp = candidate
                geom_tag = geoms[0]
                break
        if comp is None:
            available = []
            for comp_tag in [jstr(t) for t in java.component().tags()]:
                available.extend(f"{comp_tag}/{g}"
                                 for g in _geom_tags(java.component(comp_tag)))
            raise ComsolMCPError(
                f"Geometry '{geometry}' was not found." if geometry else
                "The model has no geometry to mesh.",
                hint=f"Available geometries: {available}. Create one with geometry tools.",
                code="geometry_not_found" if geometry else "no_geometry",
                details={"available": available},
            )
    comp_tag = jstr(comp.tag())
    mesh_tag = tag or _unique_tag(comp.mesh(), "mesh")
    sequence = comp.mesh().create(mesh_tag, geom_tag)
    if auto_size is not None:
        auto_mesh_size(sequence, auto_size)
    if automatic is not None:
        sequence.automatic(bool(automatic))
    info = sequence_info(comp, sequence)
    info["created"] = True
    return info


def auto_mesh_size(sequence, size: int) -> dict:
    """Set the predefined mesh size level 1 (extremely fine) ... 9 (extremely coarse)."""
    try:
        level = int(size)
    except (TypeError, ValueError) as exc:
        raise ComsolMCPError(f"Mesh size level must be an integer, got {size!r}.",
                             hint="Use 1 (extremely fine) ... 9 (extremely coarse).",
                             code="invalid_argument") from exc
    if level < 1 or level > 9:
        raise ComsolMCPError(
            f"Mesh size level {level} is out of range.",
            hint="COMSOL predefines 1 (extremely fine) ... 9 (extremely coarse).",
            code="invalid_argument",
        )
    sequence.autoMeshSize(level)
    return {"auto_mesh_size": level}


def add_feature(sequence, feature_type: str, *, tag: str | None = None,
                properties: dict[str, Any] | None = None,
                selection: list[int] | None = None, named: str | None = None,
                all_entities: bool = False, entity_dim: int | None = None,
                parent: str | None = None, component=None) -> dict:
    """Create one mesh feature (optionally as a child of ``parent``) and configure it."""
    sdim = 3
    try:
        sdim = int(sequence.getSDim())
    except Exception:
        pass
    canonical = validate_feature_type(feature_type, sdim)
    geom_tag = jstr(sequence.geom())
    feature_tag = tag or _unique_tag(sequence.feature(), "f")
    problems: dict[str, str] = {}
    if parent:
        parent_feature = find_feature(sequence, parent)
        try:
            feature = parent_feature.feature().create(feature_tag, canonical)
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not create child mesh feature '{canonical}' under '{parent}': "
                f"{str(exc).strip().splitlines()[0][:250]}",
                hint="Only some mesh features have children (BndLayer -> BndLayerProp, "
                     "CornerRefinement -> CornerProp).",
                code="mesh_feature_create_failed",
            ) from exc
    else:
        try:
            feature = sequence.feature().create(feature_tag, canonical)
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not create mesh feature '{canonical}': "
                f"{str(exc).strip().splitlines()[0][:250]}",
                hint=f"Existing features: {_feature_tags(sequence)}. Some features need "
                     "a geometric selection or a source (Map/Sweep/Import).",
                code="mesh_feature_create_failed",
            ) from exc
    dim = entity_dim
    if dim is None:
        dim = default_entity_dim(canonical, sdim)
    selection_info = _apply_selection(
        feature, geom_tag, dim, entities=selection, named=named,
        all_entities=all_entities)
    if properties:
        selection_info = _selection_summary(feature)
        available: list[str] = []
        for name, value in properties.items():
            try:
                if isinstance(value, (list, tuple)):
                    feature.set(name, jcast([str(item) for item in value]))
                elif isinstance(value, bool):
                    feature.set(name, jcast(value))
                else:
                    feature.set(name, jcast(str(value)))
            except Exception as exc:  # noqa: BLE001 - collected per property
                problems[name] = str(exc).strip().splitlines()[0][:200]
        if problems:
            try:
                available = [jstr(name) for name in feature.properties()]
            except Exception:
                pass
            raise ComsolMCPError(
                f"Invalid properties for mesh feature '{canonical}': {sorted(problems)}",
                hint=f"Available properties: {available}",
                code="invalid_mesh_property",
                details={"failed": problems, "available": available},
            )
    result = feature_overview(feature)
    result["properties"] = _read_props(feature)
    result["selection"] = selection_info
    result["dimension"] = sdim
    return result


def set_properties(feature, properties: dict[str, Any]) -> dict:
    """Set several properties on an existing mesh feature; report failures."""
    applied: dict[str, Any] = {}
    failed: dict[str, str] = {}
    for name, value in properties.items():
        try:
            if isinstance(value, (list, tuple)):
                feature.set(name, jcast([str(item) for item in value]))
            elif isinstance(value, bool):
                feature.set(name, jcast(value))
            else:
                feature.set(name, jcast(str(value)))
            applied[name] = value
        except Exception as exc:  # noqa: BLE001
            failed[name] = str(exc).strip().splitlines()[0][:200]
    if failed:
        available: list[str] = []
        try:
            available = [jstr(name) for name in feature.properties()]
        except Exception:
            pass
        raise ComsolMCPError(
            f"Invalid mesh feature properties: {sorted(failed)}",
            hint=f"Available properties: {available}",
            code="invalid_mesh_property",
            details={"failed": failed, "available": available},
        )
    return {"applied": applied}


def _feature_property_names(feature) -> set[str]:
    try:
        return {jstr(name) for name in feature.properties()}
    except Exception:
        return set()


def set_size_properties(feature, values: dict[str, Any]) -> dict:
    """Set mesh size properties, activating them only if the feature supports it.

    The global default ``size`` feature (``MeshSizeDefault``) has *no*
    ``hmaxactive``-style flags, while an explicit ``Size`` feature does; blindly
    setting the flags on the default feature raises.  They are added only when
    the property exists.
    """
    properties = dict(values)
    available = _feature_property_names(feature)
    for key in ("hmax", "hmin", "hgrad", "hcurve", "hnarrow"):
        if key in properties and f"{key}active" in available:
            properties[f"{key}active"] = "on"
    return set_properties(feature, properties)


# ---------------------------------------------------------------------------
# Build / statistics
# ---------------------------------------------------------------------------

def run(sequence, feature: str | None = None) -> dict:
    """Build the mesh sequence (or re-run from the given feature tag)."""
    started = time.perf_counter()
    try:
        if feature:
            find_feature(sequence, feature)
            try:
                sequence.run(feature)
            except Exception:
                sequence.run()
        else:
            sequence.run()
    except Exception as exc:
        raise translate(exc, context="Building mesh") from exc
    elapsed = time.perf_counter() - started
    result = {"ran": True, "elapsed_s": round(elapsed, 2)}
    try:
        result.update(stats(sequence))
    except Exception:
        pass
    return result


def _safe_call(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _num_elem(sequence, mesh_type: str | None = None) -> int | None:
    value = _safe_call(lambda: sequence.getNumElem() if mesh_type is None
                       else sequence.getNumElem(str(mesh_type)))
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def stats(sequence) -> dict:
    """Element counts, qualities and status flags of a (built) mesh sequence."""
    types = _safe_call(lambda: [jstr(t) for t in sequence.getTypes()], [])
    per_type = {}
    for mesh_type in types:
        count = _num_elem(sequence, mesh_type)
        if count is not None:
            per_type[mesh_type] = count
    result: dict[str, Any] = {
        "mesh": tag_of(sequence),
        "types": types,
        "n_elem": _num_elem(sequence),
        "n_elem_by_type": per_type,
        "n_vertex": _safe_call(lambda: int(sequence.getNumVertex())),
        "min_quality": _safe_call(lambda: round(float(sequence.getMinQuality()), 6)),
        "mean_quality": _safe_call(lambda: round(float(sequence.getMeanQuality()), 6)),
        "has_second_order_elements": _safe_call(
            lambda: bool(sequence.hasSecondOrderElements())),
        "sdim": _safe_call(lambda: int(sequence.getSDim())),
        "is_complete": _safe_call(lambda: bool(sequence.isComplete())),
        "is_empty": _safe_call(lambda: bool(sequence.isEmpty())),
        "volume": _safe_call(lambda: round(float(sequence.getVolume()), 12)),
        "max_element_volume": _safe_call(lambda: float(sequence.getMaxVolume())),
        "max_growth_rate": _safe_call(lambda: float(sequence.getMaxGrowthRate())),
        "mean_growth_rate": _safe_call(lambda: float(sequence.getMeanGrowthRate())),
        "notes": ["COMSOL's clientapi exposes min/mean quality but not max quality."],
    }
    return result


def quality_info(sequence, *, bins: int = 10, mesh_type: str | None = None) -> dict:
    """Quality distribution histogram (bins) plus min/mean quality per element type."""
    types = _safe_call(lambda: [jstr(t) for t in sequence.getTypes()], [])
    target_types = [mesh_type] if mesh_type else types
    distributions: dict[str, Any] = {}
    for candidate in target_types:
        counts = _safe_call(lambda candidate=candidate: [
            int(value) for value in sequence.getQualityDistr(int(bins))])
        if counts:
            distributions[candidate] = {
                "bins": len(counts),
                "counts": counts,
                "min_quality": _safe_call(lambda: round(float(sequence.getMinQuality()), 6)),
                "mean_quality": _safe_call(
                    lambda: round(float(sequence.getMeanQuality()), 6)),
            }
    return {
        "mesh": tag_of(sequence),
        "quality_measure": "COMSOL default per element type (tet: volume/size measure)",
        "bins": int(bins),
        "distributions": distributions,
        "types": types,
    }


def element_counts(sequence, *, types: list[str] | None = None,
                   max_entities: int = 200) -> dict:
    """Per-geometric-entity element counts (domains for tets, boundaries for tris...)."""
    import numpy as np

    available = _safe_call(lambda: [jstr(t) for t in sequence.getTypes()], [])
    wanted = types or [mesh_type for mesh_type in available
                       if mesh_type in ("tet", "hex", "prism", "pyr", "tri",
                                        "quad", "edg", "vtx")]
    result: dict[str, Any] = {"mesh": tag_of(sequence), "types": {}, "available": available}
    for mesh_type in wanted:
        if mesh_type not in available:
            continue
        entities = _safe_call(lambda mesh_type=mesh_type: [
            int(value) for value in sequence.getElemEntity(str(mesh_type))])
        if not entities:
            continue
        values = np.asarray(entities, dtype=np.int64)
        unique, counts = np.unique(values, return_counts=True)
        counts_by_entity = {int(entity): int(count)
                            for entity, count in zip(unique.tolist(), counts.tolist())}
        truncated = len(counts_by_entity) > max_entities
        items = sorted(counts_by_entity.items())[:max_entities]
        result["types"][mesh_type] = {
            "n_elem": int(values.size),
            "n_entities": len(counts_by_entity),
            "per_entity": {str(entity): count for entity, count in items},
            "truncated": truncated,
        }
    return result


def mesh_problems(sequence) -> dict:
    """Mesh problems reported by COMSOL (empty list = healthy mesh)."""
    problems: list[str] = []
    value = _safe_call(lambda: sequence.problems())
    if value is not None:
        try:
            problems = [jstr(item) for item in value]
        except TypeError:
            problems = [jstr(value)] if value else []
    return {"mesh": tag_of(sequence),
            "has_problems": bool(_safe_call(lambda: sequence.hasProblems(), bool(problems))),
            "problems": problems[:20]}


# ---------------------------------------------------------------------------
# Export / import / cleanup
# ---------------------------------------------------------------------------

def canonical_export_type(export_type: str | None) -> str:
    """Map a user-supplied export format to COMSOL's MeshExport type string."""
    if not export_type:
        return "stlbin"
    text = str(export_type).strip().lower()
    if text in EXPORT_ALIASES:
        return EXPORT_ALIASES[text]
    raise ComsolMCPError(
        f"Unsupported mesh export type '{export_type}'.",
        hint=f"Use one of: {list(EXPORT_ALIASES)} (COMSOL 6.4 supports "
             f"{list(EXPORT_TYPES)}; there is no vtu mesh export).",
        code="unsupported_export_type",
        details={"available": list(EXPORT_TYPES)},
    )


def resolve_export_path(mesh_tag: str, export_type: str,
                        path: str | None) -> Path:
    """Resolve the target file path for a mesh export (with the right extension)."""
    extension = EXPORT_EXTENSIONS.get(export_type, ".txt")
    settings = workspace.global_settings()
    if path:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = Path(settings.artifact_root) / target
        if not target.suffix:
            target = target.with_suffix(extension)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    return workspace.unique_path(
        Path(settings.artifact_root) / "mesh", f"{mesh_tag}_mesh", extension)


def export(sequence, *, path: str | None = None, export_type: str | None = "stl",
           stl_format: str | None = None, selection: list[int] | None = None,
           entity_dim: int | None = None, component=None) -> dict:
    """Export a built mesh to file via COMSOL's MeshExport feature."""
    canonical = canonical_export_type(export_type)
    if not _safe_call(lambda: bool(sequence.isComplete()), False):
        raise ExportError(
            "The mesh is not built yet, so it cannot be exported.",
            hint="Call mesh_run / mesh_build first and verify mesh_stats.n_elem > 0.",
        )
    exporter = sequence.export()
    try:
        exporter.set("type", jcast(canonical))
    except Exception as exc:
        raise ExportError(
            f"Could not set mesh export type '{canonical}': {exc}",
            hint=f"COMSOL 6.4 supports: {list(EXPORT_TYPES)}",
        ) from exc
    if canonical.startswith("stl") and stl_format:
        stl = str(stl_format).strip().lower()
        if stl in ("binary", "bin"):
            exporter.set("stlformat", jcast("binary"))
        elif stl in ("text", "ascii"):
            exporter.set("stlformat", jcast("text"))
        else:
            raise ExportError(f"Invalid STL format '{stl_format}' (use 'binary' or 'text').")
    target = resolve_export_path(tag_of(sequence), canonical, path)
    if target.exists():
        target.unlink()
    try:
        written = jstr(sequence.export(str(target)))
    except Exception as exc:
        raise ExportError(
            f"Mesh export failed: {str(exc).strip().splitlines()[0][:250]}",
            hint="Make sure the mesh is built and the target directory is writable.",
        ) from exc
    final = Path(written) if written else target
    if not final.is_absolute():
        final = Path.cwd() / final
    exists = final.exists()
    if not exists and target.exists():
        final = target
        exists = True
    if not exists:
        raise ExportError(
            f"COMSOL did not write the mesh export file (returned {written!r}).",
            hint="Check the target directory permissions and the mesh export type.",
        )
    return {
        "export_type": canonical,
        "requested_path": str(target),
        "path": str(final),
        "size": final.stat().st_size,
        "format": EXPORT_EXTENSIONS.get(canonical),
        "n_elem": _num_elem(sequence),
    }


def import_mesh(sequence, *, source: str | None = None,
                properties: dict[str, Any] | None = None,
                tag: str | None = None,
                selection: list[int] | None = None,
                named: str | None = None, all_entities: bool = False,
                entity_dim: int | None = None) -> dict:
    """Create an ``Import`` mesh feature (import a mesh from another sequence/dataset).

    COMSOL's ``Import`` mesh feature reads a mesh from another mesh sequence, a
    geometry, or a result dataset — the source is configured through the
    feature properties (``source`` = ``sequence``/``geom``/``dataset`` plus the
    matching ``sequence``/``geom``/``dataset`` property).  Creating it may fail
    when no source exists in the model; the error explains what is required.
    """
    props = dict(properties or {})
    if source:
        props.setdefault("source", source)
    sdim = _safe_call(lambda: int(sequence.getSDim()), 3)
    tag = tag or _unique_tag(sequence.feature(), "imp")
    geom_tag = jstr(sequence.geom())
    try:
        feature = sequence.feature().create(tag, "Import")
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not create an Import mesh feature: "
            f"{str(exc).strip().splitlines()[0][:250]}",
            hint="Mesh import in COMSOL needs a source mesh/dataset in the same model "
                 "(another mesh sequence, a geometry, or a result dataset) and the "
                 "'source' property set. Use mesh_add_feature(feature_type='Import', "
                 "properties={'source': 'sequence', 'sequence': 'mesh1'}) if you know "
                 "the source, or open the source model and copy its mesh.",
            code="mesh_import_failed",
        ) from exc
    applied = set_properties(feature, props) if props else {"applied": {}}
    dim = entity_dim if entity_dim is not None else default_entity_dim("Import", sdim)
    selection_info = _apply_selection(feature, geom_tag, dim, entities=selection,
                                      named=named, all_entities=all_entities)
    result = feature_overview(feature)
    result["properties"] = _read_props(feature)
    result["selection"] = selection_info
    result["applied"] = applied["applied"]
    return result


def clear(sequence) -> dict:
    """Clear the built mesh data but keep the mesh sequence (features are kept)."""
    try:
        sequence.clearMesh()
    except Exception as exc:
        raise translate(exc, context="Clearing mesh") from exc
    return {"mesh": tag_of(sequence), "cleared": True,
            "is_empty": _safe_call(lambda: bool(sequence.isEmpty())),
            "features": _feature_tags(sequence)}


def remove_sequence(component, mesh_tag: str) -> dict:
    """Remove an entire mesh sequence from a component."""
    tags = _mesh_tags(component)
    if mesh_tag not in tags:
        raise ComsolMCPError(
            f"Mesh sequence '{mesh_tag}' was not found.",
            hint=f"Available mesh sequences: {tags}",
            code="mesh_not_found",
            details={"available": tags},
        )
    component.mesh().remove(mesh_tag)
    return {"removed": mesh_tag, "remaining": _mesh_tags(component)}


def remove_feature(sequence, feature_tag: str) -> dict:
    """Remove one mesh feature (and its children) from a sequence."""
    find_feature(sequence, feature_tag)
    sequence.feature().remove(feature_tag)
    return {"removed": feature_tag, "features": _feature_tags(sequence)}
