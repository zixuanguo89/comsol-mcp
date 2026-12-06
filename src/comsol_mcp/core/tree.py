"""Generic model-tree navigation and editing.

This module is the universal "escape hatch" that makes the MCP server cover the
*entire* COMSOL model tree (functions, variables, couplings, coordinate systems,
datasets, plot groups, exports, solver sequences, ...), not only the curated
high-level tools.  Paths are written either with node labels or with tags::

    physics/ht/temp1
    geometry/geom1/blk1
    results/pg1/surf1

Resolution is case-insensitive and falls back to substring matching so that
agents can refer to nodes the way they appear in the COMSOL GUI.
"""

from __future__ import annotations

import re
from typing import Any

from ..errors import ComsolMCPError, NodeNotFoundError, PropertyError, SelectionError, translate
from .jutil import (
    as_entity_list,
    jcast,
    jget,
    jprops,
    jset,
    jstr,
    jsonify,
    label_of,
    tag_of,
    type_of,
)

#: Mapping of model root groups to accessors on the Java model object.
GROUPS: dict[str, str] = {
    "parameters": "param().group()",
    "functions": "func()",
    "components": "component()",
    "geometries": "geom()",
    "views": "view()",
    "selections": "selection()",
    "coordinates": "coordSystem()",
    "variables": "variable()",
    "couplings": "cpl()",
    "physics": "physics()",
    "multiphysics": "multiphysics()",
    "materials": "material()",
    "meshes": "mesh()",
    "studies": "study()",
    "solutions": "sol()",
    "batches": "batch()",
    "datasets": "result().dataset()",
    "evaluations": "result().numerical()",
    "tables": "result().table()",
    "plots": "result()",
    "exports": "result().export()",
}

ALIASES: dict[str, str] = {
    "parameter": "parameters", "function": "functions", "component": "components",
    "geometry": "geometries", "geom": "geometries", "view": "views",
    "selection": "selections", "coordinate": "coordinates", "coordinatesystem": "coordinates",
    "variable": "variables", "coupling": "couplings", "material": "materials",
    "mesh": "meshes", "study": "studies", "solution": "solutions", "batch": "batches",
    "dataset": "datasets", "evaluation": "evaluations", "table": "tables",
    "plot": "plots", "result": "plots", "results": "plots", "export": "exports",
    "parameter_group": "parameters",
}

_ESCAPE = "//"


def split_path(path: str | None) -> list[str]:
    if not path:
        return []
    parts: list[str] = []
    token = ""
    i = 0
    while i < len(path):
        if path.startswith(_ESCAPE, i):
            token += "/"
            i += 2
            continue
        char = path[i]
        if char in "/.":
            if token:
                parts.append(token)
                token = ""
            i += 1
            continue
        token += char
        i += 1
    if token:
        parts.append(token)
    return parts


def normalize_group(name: str) -> str | None:
    key = re.sub(r"[\s_\-]", "", name.strip().lower())
    if key in GROUPS:
        return key
    return ALIASES.get(key)


def group_java(model, group: str):
    return eval(f"model.java.{GROUPS[group]}")  # noqa: S307 - fixed safe table above


def _list_children(container) -> list[tuple[str, str, Any]]:
    """Return (tag, label, java_object) triples for a COMSOL list container."""
    out: list[tuple[str, str, Any]] = []
    try:
        tags = [jstr(t) for t in container.tags()]
    except Exception:
        return out
    for tag in tags:
        try:
            obj = container.get(tag)
        except Exception:
            continue
        out.append((tag, label_of(obj), obj))
    return out


def resolve_java(model, path: str | None):
    """Resolve a model-tree path to the raw Java node object."""
    parts = split_path(path)
    java = model.java
    container = None
    for index, token in enumerate(parts):
        if index == 0:
            group = normalize_group(token)
            if group is not None:
                container = group_java(model, group)
                java = container
                continue
            try:  # allow addressing a component directly: "comp1/physics/..."
                comps = model.java.component()
                if any(jstr(t) == token for t in comps.tags()):
                    java = comps.get(token)
                    container = None
                    continue
            except Exception:
                pass
        if container is not None:
            children = [{"tag": t, "name": l, "java": o} for t, l, o in _list_children(container)]
        elif hasattr(java, "geom") and hasattr(java, "mesh"):
            group = normalize_group(token)
            if group in ("geometries", "meshes", "materials", "selections", "views"):
                accessor = {"geometries": "geom", "meshes": "mesh",
                            "materials": "material", "selections": "selection",
                            "views": "view"}[group]
                java = getattr(java, accessor)()
                container = java
                continue
            children = []
        elif hasattr(java, "feature"):
            children = [{"tag": t, "name": l, "java": o} for t, l, o in _list_children(java.feature())]
        elif hasattr(java, "propertyGroup"):
            children = [{"tag": t, "name": l, "java": o}
                        for t, l, o in _list_children(java.propertyGroup())]
        else:
            children = []
        match = _match(children, token)
        if match is None:
            prefix = "/".join(parts[:index]) or "model root"
            raise NodeNotFoundError(
                path or "",
                hint=f"Could not find '{token}' under '{prefix}'. Use tree_children to inspect.",
            )
        java = match["java"]
        container = java if hasattr(java, "tags") else None
    return java


def _match(children: list[dict], token: str) -> dict | None:
    token_l = token.lower()
    for child in children:
        if child.get("tag") == token or child.get("name") == token:
            return child
    for child in children:
        if (child.get("tag") or "").lower() == token_l or (child.get("name") or "").lower() == token_l:
            return child
    for child in children:
        if token_l in (child.get("name") or "").lower() or token_l in (child.get("tag") or "").lower():
            return child
    return None


def children_of(model, path: str | None) -> list[dict]:
    """List child nodes of the node at ``path`` with tag/label/type."""
    parts = split_path(path)
    if not parts:
        return [{"name": g, "path": g, "type": "group", "is_group": True,
                 "count": len(_list_children(group_java(model, g)))} for g in GROUPS]
    java = resolve_java(model, path)
    result: list[dict] = []
    if hasattr(java, "propertyGroup"):
        for tag, label, obj in _list_children(java.propertyGroup()):
            result.append({"tag": tag, "name": label, "type": type_of(obj),
                           "is_group": hasattr(obj, "propertyGroup")})
        return result
    if hasattr(java, "feature"):
        for tag, label, obj in _list_children(java.feature()):
            result.append({"tag": tag, "name": label, "type": type_of(obj),
                           "is_group": hasattr(obj, "feature")})
        return result
    if hasattr(java, "geom") and hasattr(java, "mesh"):  # a component node
        for group, accessor in (
            ("geometry", "geom()"), ("mesh", "mesh()"), ("physics", "physics()"),
            ("multiphysics", "multiphysics()"), ("materials", "material()"),
            ("selections", "selection()"), ("views", "view()"),
        ):
            try:
                container = eval(f"java.{accessor}")  # noqa: S307
            except Exception:
                continue
            entries = _list_children(container)
            if entries:
                result.append({"name": group, "path": f"{path}/{group}", "type": "group",
                               "is_group": True, "count": len(entries)})
        return result
    # Generic list container (e.g. physics/ht already handled above)
    for tag, label, obj in _list_children(java):
        result.append({"tag": tag, "name": label, "type": type_of(obj),
                       "is_group": hasattr(obj, "feature") or hasattr(obj, "propertyGroup")})
    return result


def node_info(model, path: str | None, *, include_properties: bool = False,
              include_children: bool = False) -> dict:
    java = resolve_java(model, path)
    info: dict[str, Any] = {
        "path": path or "/",
        "tag": tag_of(java),
        "label": label_of(java),
        "type": type_of(java),
        "class": str(java.getClass().getName()) if hasattr(java, "getClass") else None,
    }
    if hasattr(java, "isActive"):
        try:
            info["active"] = bool(java.isActive())
        except Exception:
            pass
    if hasattr(java, "selection"):
        try:
            sel = java.selection()
            named = None
            try:
                named = jstr(sel.named()) or None
            except Exception:
                pass
            entities = None
            try:
                entities = as_entity_list(sel.entities())
            except Exception:
                pass
            info["selection"] = {"named": named, "entities": entities}
        except Exception:
            pass
    if include_properties:
        info["properties"] = jprops(java)
    if include_children:
        info["children"] = children_of(model, path)
    return info


def set_property(model, path: str | None, name: str, value: Any) -> dict:
    java = resolve_java(model, path)
    try:
        jset(java, name, value)
    except Exception as exc:
        available: list[str] = []
        try:
            available = sorted(str(p) for p in java.properties())
        except Exception:
            pass
        raise PropertyError(f"Could not set property '{name}' on '{path}': {exc}",
                            path=path or "/", available=available) from exc
    return {"ok": True, "path": path or "/", "property": name, "value": jsonify(value)}


def get_property(model, path: str | None, name: str) -> dict:
    java = resolve_java(model, path)
    try:
        value = jget(java, name)
    except Exception as exc:
        available: list[str] = []
        try:
            available = sorted(str(p) for p in java.properties())
        except Exception:
            pass
        raise PropertyError(f"Could not read property '{name}' on '{path}': {exc}",
                            path=path or "/", available=available) from exc
    return {"ok": True, "path": path or "/", "property": name, "value": value}


def create_child(model, path: str | None, feature_type: str, *,
                 tag: str | None = None, label: str | None = None,
                 extra_args: list[Any] | None = None) -> dict:
    """Create a child feature node (generic escape hatch)."""
    java = resolve_java(model, path)
    container = None
    if hasattr(java, "feature"):
        container = java.feature()
    elif hasattr(java, "propertyGroup"):
        container = java.propertyGroup()
    elif hasattr(java, "tags") and hasattr(java, "create"):
        container = java
    elif hasattr(java, "create"):
        container = java
    if container is None or not hasattr(container, "create"):
        raise ComsolMCPError(
            f"Node '{path}' does not support child creation.",
            hint="Point at a container such as 'physics/ht', 'geometries/geom1', 'meshes/mesh1', "
                 "'plots', 'exports', 'functions' or 'studies'.",
            code="cannot_create_child",
        )
    args: list[Any] = []
    if tag:
        args.append(tag)
    args.append(feature_type)
    args.extend(extra_args or [])
    try:
        obj = container.create(*[jcast(a) for a in args])
    except Exception as exc:
        raise translate(exc, context=f"Creating '{feature_type}' under '{path}'") from exc
    if label:
        try:
            obj.label(label)
        except Exception:
            pass
    return {"ok": True, "tag": tag_of(obj), "label": label_of(obj), "type": type_of(obj),
            "path": f"{path or ''}/{tag_of(obj)}".lstrip("/")}


def remove_node(model, path: str | None) -> dict:
    java = resolve_java(model, path)
    if not hasattr(java, "remove"):
        raise ComsolMCPError(f"Node '{path}' cannot be removed.", code="cannot_remove")
    java.remove()
    return {"ok": True, "removed": path}


def rename_node(model, path: str | None, new_label: str) -> dict:
    java = resolve_java(model, path)
    java.label(new_label)
    return {"ok": True, "path": path, "label": new_label}


def retag_node(model, path: str | None, new_tag: str) -> dict:
    java = resolve_java(model, path)
    java.tag(new_tag)
    return {"ok": True, "path": path, "tag": new_tag}


def toggle_node(model, path: str | None, active: bool | None = None) -> dict:
    java = resolve_java(model, path)
    if active is None:
        active = not bool(java.isActive())
    java.active(bool(active))
    return {"ok": True, "path": path, "active": active}


def run_node(model, path: str | None) -> dict:
    java = resolve_java(model, path)
    if not hasattr(java, "run"):
        raise ComsolMCPError(f"Node '{path}' does not implement run().", code="cannot_run")
    java.run()
    return {"ok": True, "path": path, "ran": True}


def selection_info(model, path: str | None) -> dict:
    java = resolve_java(model, path)
    try:
        sel = java.selection()
    except Exception as exc:
        raise SelectionError(f"Node '{path}' has no selection.") from exc
    out: dict[str, Any] = {"ok": True, "path": path, "entity_dim": None}
    try:
        out["named"] = jstr(sel.named()) or None
    except Exception:
        out["named"] = None
    try:
        out["entities"] = as_entity_list(sel.entities())
    except Exception:
        out["entities"] = None
    for prop in ("entitydim", "dim"):
        try:
            out["entity_dim"] = int(java.getInt(prop))
            break
        except Exception:
            continue
    return out


def set_selection(model, path: str | None, entities: list[int] | str | None) -> dict:
    """Assign entities (list of ints), a named selection tag, or 'all'."""
    java = resolve_java(model, path)
    try:
        sel = java.selection()
    except Exception as exc:
        raise SelectionError(f"Node '{path}' has no selection.") from exc
    if entities is None:
        sel.set(jcast([]))
        return {"ok": True, "path": path, "selection": [], "named": None}
    if isinstance(entities, str):
        if entities == "all":
            sel.all()
            return {"ok": True, "path": path, "selection": "all", "named": None}
        sel.named(entities)
        return {"ok": True, "path": path, "selection": None, "named": entities}
    ints = [int(e) for e in entities]
    sel.set(jcast(ints))
    return {"ok": True, "path": path, "selection": ints, "named": None}


def find_nodes(model, pattern: str, *, root: str | None = None, max_depth: int = 6,
               max_results: int = 200) -> list[dict]:
    """Recursively find nodes whose label or tag matches a regular expression."""
    regex = re.compile(pattern, re.IGNORECASE)
    results: list[dict] = []

    def walk(path: str, depth: int) -> None:
        if len(results) >= max_results or depth > max_depth:
            return
        try:
            children = children_of(model, path)
        except Exception:
            return
        for child in children:
            name = child.get("name") or ""
            tag = child.get("tag") or ""
            child_path = f"{path}/{name}" if path else name
            if regex.search(name) or regex.search(tag or ""):
                results.append({"path": child_path, "tag": tag, "name": name,
                                "type": child.get("type"), "is_group": child.get("is_group", False)})
                if len(results) >= max_results:
                    return
            if depth < max_depth:
                walk(child_path, depth + 1)

    walk(root or "", 0)
    return results


def dump_tree(model, root: str | None = None, *, max_depth: int = 2,
              include_properties: bool = False, max_children: int = 200) -> dict:
    """Return a JSON tree of the model subtree (bounded)."""

    def walk(path: str, depth: int) -> dict:
        node: dict[str, Any] = {"path": path or "/"}
        try:
            java = resolve_java(model, path)
            node.update({"tag": tag_of(java), "label": label_of(java), "type": type_of(java)})
            if include_properties:
                node["properties"] = jprops(java)
        except Exception:
            node["error"] = "unresolvable"
            return node
        if depth >= max_depth:
            return node
        try:
            children = children_of(model, path)
        except Exception:
            children = []
        node["children"] = [walk(f"{path}/{c['name']}" if path else c["name"], depth + 1)
                            for c in children[:max_children] if c.get("name")]
        if len(children) > max_children:
            node["truncated_children"] = len(children) - max_children
        return node

    return walk(root, 0)
