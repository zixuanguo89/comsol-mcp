"""MCP tools: materials (material-library catalog + live material nodes).

COMSOL materials live in ``component.material()`` (per-component) or
``model.material()`` (global definitions).  Each material has one or more
*property groups* (``MaterialModel``) — ``def`` = Basic (density, heat capacity,
thermal/electrical conductivity, ...), ``Enu`` = Young's modulus and Poisson's
ratio, ``linzRes`` = linearized resistivity, and many physics-specific groups.

Two ways to create a material:

* :func:`mat_add` — copy a material from a COMSOL **material library** (Built-in,
  Fluids, AC/DC, Optical, ...).  This is implemented exactly like the GUI: create
  a ``LibraryLink`` material, set ``materialPath`` to
  ``"<library>.<material tag>"``, ``reload()`` the library values and then unlink
  it, which yields an ordinary editable material with the real library values
  (including temperature/pressure-dependent expressions and their functions).
* :func:`mat_create` — create an empty ``Common`` material (or Solid/Fluid/...)
  and set properties manually, e.g. ``{"thermalconductivity": "400[W/(m*K)]"}``.

The library catalog itself is generated offline from the COMSOL installation by
``scripts/build_material_catalog.py`` into
``comsol_mcp/catalogs/material_library.json``; the ``mat_library_*`` tools query
that JSON and do not require a running COMSOL session.
"""

from __future__ import annotations

import re
from typing import Any

from ..core import materials
from ..core.jutil import jcast, jget, jprops, jset, jstr, label_of, tag_of, type_of
from ..errors import ComsolMCPError, PropertyError, SelectionError, translate
from .common import App, add_tool, dumps, error, run_tool

#: Known property-group tags -> human readable description (used by mat_create).
_KNOWN_GROUPS = {
    "def": "Basic",
    "Enu": "Young's modulus and Poisson's ratio",
    "linzRes": "Linearized resistivity",
    "NonlinearModel": "Nonlinear model",
    "idealGas": "Ideal gas",
    "RefractiveIndex": "Refractive index",
    "DispersionModelSellmeierStandard": "Sellmeier",
}

#: Extra groups that users commonly need (created through MaterialModelList).
_GROUP_ALIASES = {name.lower(): name for name in _KNOWN_GROUPS}

_GLOBAL_COMPONENTS = {"", "global", "globaldefinitions", "none", "model"}


# ---------------------------------------------------------------------------
# Live (Java) helpers
# ---------------------------------------------------------------------------

def _component_java(jm, component: str | None):
    """Return the component node for ``component`` (``None`` = current/default)."""
    tags = [jstr(t) for t in jm.component().tags()]
    if not tags:
        raise ComsolMCPError(
            "The model has no component.",
            hint="Create one with model_create(component='comp1') or geometry tools.",
            code="no_component",
        )
    tag = component or "comp1"
    if tag not in tags:
        if component is None:
            tag = tags[0]
        else:
            raise ComsolMCPError(
                f"Component '{component}' does not exist.",
                hint=f"Components in this model: {tags}",
                code="component_not_found",
                details={"available": tags},
            )
    return jm.component(tag)


def _is_global(component: str | None) -> bool:
    return component is not None and str(component).strip().lower() in _GLOBAL_COMPONENTS


def _material_list(jm, component: str | None):
    if _is_global(component) or component is None and not [jstr(t) for t in jm.component().tags()]:
        return jm.material()
    return _component_java(jm, component).material()


def _material_tags(mats) -> list[str]:
    try:
        return [jstr(t) for t in mats.tags()]
    except Exception:
        return []


def _get_material(mats, tag: str):
    tags = _material_tags(mats)
    if tag not in tags:
        raise ComsolMCPError(
            f"Material '{tag}' does not exist in this material list.",
            hint=f"Available materials: {tags}. Use mat_list to inspect them.",
            code="material_tag_not_found",
            details={"available": tags},
        )
    return mats.get(tag)


def _unique_tag(container, base: str = "mat") -> str:
    """Generate a unique material tag (``mat1``, ``mat2``, ...)."""
    try:
        candidate = jstr(container.uniquetag(base))
        if candidate:
            return candidate
    except Exception:
        pass
    existing = set(_material_tags(container))
    index = 1
    while f"{base}{index}" in existing:
        index += 1
    return f"{base}{index}"


def _selection_info(material) -> dict:
    info: dict[str, Any] = {"entities": [], "named": None, "all": False}
    try:
        selection = material.selection()
    except Exception:
        return info
    try:
        named = jstr(selection.named())
        info["named"] = named or None
    except Exception:
        pass
    try:
        entities = [int(x) for x in selection.entities()]
        info["entities"] = entities
    except Exception:
        pass
    try:
        if hasattr(selection, "isAll") and bool(selection.isAll()):
            info["all"] = True
    except Exception:
        pass
    return info


def _int_array(values) -> Any:
    """Cast a Python int sequence to a Java ``int[]`` (also for empty lists).

    ``mph``'s ``cast([])`` yields a ``String[]`` for empty lists (no element type
    to infer), which does not match COMSOL's ``set(int[])`` overloads.
    """
    import numpy as np

    return jcast(np.asarray([int(value) for value in values or []], dtype=np.int32))


def _apply_selection(material, *, entities: list[int] | None = None,
                     named: str | None = None, all_entities: bool = False,
                     geom: str | None = None, entity_dim: int | None = None) -> dict:
    """Apply a material selection (explicit entity list, named selection or all)."""
    try:
        selection = material.selection()
    except Exception as exc:  # pragma: no cover - material always has a selection
        raise SelectionError(f"This material has no selection: {exc}") from exc
    if all_entities:
        selection.all()
        return _selection_info(material)
    if named:
        try:
            selection.named(named)
        except Exception as exc:
            raise SelectionError(
                f"Named selection '{named}' could not be assigned: {exc}",
                hint="Create selections with selection_create / selection tools, "
                     "or pass explicit domain numbers via entities=[...].",
            ) from exc
        return _selection_info(material)
    if entities is not None:
        ints = [int(e) for e in entities]
        if geom and entity_dim is not None:
            try:  # needed for some feature types; materials accept a plain set
                selection.geom(geom, int(entity_dim))
            except Exception:
                pass
        try:
            selection.set(_int_array(ints))
        except Exception as exc:
            raise SelectionError(
                f"Could not assign material to entities {ints}: {exc}",
                hint="Material selections use domain numbers (dimension 3 in 3D, "
                     "2 in 2D). List them with geometry entity tools or tree tools.",
            ) from exc
        return _selection_info(material)
    return _selection_info(material)


def _set_group_properties(pg, properties: dict[str, Any], *,
                          available: list[str] | None = None) -> dict:
    """Set several properties on a MaterialModel; returns what succeeded/failed."""
    applied: dict[str, Any] = {}
    failed: dict[str, str] = {}
    for name, value in properties.items():
        try:
            _set_property(pg, name, value)
            applied[name] = value
        except Exception as exc:  # noqa: BLE001 - collected, reported to the LLM
            failed[name] = str(exc).strip().splitlines()[0][:180] if str(exc).strip() else repr(exc)
    if failed:
        try:
            available = sorted(jstr(name) for name in pg.properties())
        except Exception:
            available = available or []
    return {"applied": applied, "failed": failed}


def _set_property(pg, name: str, value: Any) -> None:
    """Set a material property value (scalar, list, number) with type casting."""
    if isinstance(value, (list, tuple)):
        pg.set(name, jcast([str(item) for item in value]))
    elif isinstance(value, bool):
        pg.set(name, jcast(value))
    elif isinstance(value, (int, float)):
        pg.set(name, jcast(value))
    elif value is None:
        pg.set(name, jcast(""))
    else:
        pg.set(name, jcast(str(value)))


def _read_property(pg, name: str) -> Any:
    """Read a material property as a JSON-safe value (list or string)."""
    try:
        value = pg.getStringArray(name)
        items = [jstr(item) for item in value]
        return items[0] if len(items) == 1 else items
    except Exception:
        pass
    try:
        return jget(pg, name)
    except Exception:
        return None


def _bounded(value: Any, limit: int = 16) -> Any:
    """Truncate long material property arrays for LLM-friendly output."""
    if isinstance(value, list) and len(value) > limit:
        return {"values": value[:limit], "count": len(value),
                "truncated": len(value) - limit}
    return value


def _read_groups(material, *, groups: list[str] | None = None,
                 include_descriptions: bool = True) -> dict:
    """Read all (or selected) property groups of a material."""
    try:
        tags = [jstr(tag) for tag in material.propertyGroup().tags()]
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not list property groups: {exc}", code="material_read_error") from exc
    if groups:
        missing = [group for group in groups if group not in tags]
        if missing:
            raise ComsolMCPError(
                f"Property group(s) {missing} do not exist on this material.",
                hint=f"Available property groups: {tags}",
                code="property_group_not_found",
                details={"available": tags},
            )
        tags = [tag for tag in tags if tag in groups]
    result: dict[str, Any] = {}
    for tag in tags:
        try:
            pg = material.propertyGroup(tag)
            entry: dict[str, Any] = {
                "type": jstr(type_of(pg)),
                "properties": {},
            }
            try:
                entry["label"] = jstr(pg.label())
            except Exception:
                pass
            descriptions: dict[str, str] = {}
            for name in [jstr(name) for name in pg.properties()]:
                entry["properties"][name] = _bounded(_read_property(pg, name))
                if include_descriptions:
                    try:
                        description = jstr(pg.descr(name))
                        if description:
                            descriptions[name] = description
                    except Exception:
                        pass
            if descriptions:
                entry["descriptions"] = descriptions
            result[tag] = entry
        except Exception as exc:  # noqa: BLE001 - one bad group must not hide the rest
            result[tag] = {"error": str(exc).strip().splitlines()[0][:200]}
    return result


def _material_overview(material) -> dict:
    info = {
        "tag": tag_of(material),
        "label": label_of(material),
        "type": jstr(type_of(material)) or None,
    }
    try:
        info["material_type"] = jstr(material.materialType())
    except Exception:
        pass
    try:
        info["is_linked"] = bool(material.getBoolean("isLinked"))
    except Exception:
        pass
    try:
        info["material_path"] = jstr(material.getString("materialPath")) or None
    except Exception:
        pass
    selection = _selection_info(material)
    if selection.get("named"):
        info["selection"] = {"named": selection["named"]}
    else:
        info["selection"] = {"entities": selection["entities"]}
    return info


def _refresh_library_link(material) -> bool:
    """Reload a library-link material so its library properties become readable."""
    try:
        linked = bool(material.getBoolean("isLinked"))
    except Exception:
        linked = False
    if not linked:
        # Not a live link; reload() may still refresh an unlinked library copy.
        try:
            if not jstr(material.getString("materialPath")):
                return False
        except Exception:
            return False
    try:
        material.reload()
        return True
    except Exception:
        return False


def _release_overlapping_domains(mats, keep_tag: str,
                                 domains: set[int] | None) -> list[dict]:
    """Free domains from other materials (COMSOL allows ONE material per domain).

    Assigning a domain to a material does not implicitly remove it from the
    material that previously owned it in the clientapi; without this step a new
    assignment is silently ignored.  ``domains=None`` clears every other
    material's selection (used for "assign all domains").
    """
    released: list[dict] = []
    for tag in _material_tags(mats):
        if tag == keep_tag:
            continue
        try:
            current = [int(entity) for entity in mats.get(tag).selection().entities()]
        except Exception:
            continue
        if not current:
            continue
        if domains is None:
            remaining: list[int] = []
        else:
            remaining = [entity for entity in current if entity not in domains]
        if remaining == current:
            continue
        try:
            mats.get(tag).selection().set(_int_array(remaining))
            freed = sorted(set(current) - set(remaining))
            if freed:
                released.append({"material": tag, "released_domains": freed})
        except Exception as exc:  # noqa: BLE001 - reported, not fatal
            released.append({"material": tag, "error": str(exc).strip()[:180]})
    return released


def _assign_material_domains(mats, material_tag: str, material, *,
                             entities: list[int] | None = None,
                             named: str | None = None,
                             all_entities: bool = False) -> dict:
    """Assign domains to a material, first releasing them from other materials."""
    domains: set[int] | None = None
    if all_entities:
        domains = None
    elif entities is not None:
        domains = {int(entity) for entity in entities}
    released = _release_overlapping_domains(mats, material_tag, domains) \
        if (all_entities or entities is not None) else []
    selection = _apply_selection(material, entities=entities, named=named,
                                 all_entities=all_entities)
    if released:
        selection["released_from_other_materials"] = released
    return selection


# ---------------------------------------------------------------------------
# Fallback: recreate library material values as a plain Common material
# ---------------------------------------------------------------------------

_UNIT_PART = re.compile(r"\[[^\]]*\]")
_SAFE_VALUE = re.compile(r"^[-+*/^().\s0-9eE%]+$")


def _is_constant_expression(value: Any) -> bool:
    """True when a catalog expression is a plain number with units.

    Temperature/pressure dependent expressions (``k(T)``, ``rho(pA,T)``) and
    references to functions are rejected; a plain ``Common`` material cannot
    reproduce them without the library functions.
    """
    if isinstance(value, list):
        return all(_is_constant_expression(item) for item in value)
    if not isinstance(value, str) or not value.strip():
        return False
    stripped = _UNIT_PART.sub("", value)
    stripped = stripped.strip()
    if not stripped:
        return False
    # Allow simple products of numbers and unit symbols, e.g. "1/1.5[uohm*m]".
    return bool(_SAFE_VALUE.match(stripped))


def _fallback_manual_material(mats, entry: dict, *, tag: str, label: str,
                              properties: dict[str, Any] | None) -> dict:
    """Create a plain ``Common`` material from catalog constants (last resort)."""
    material = mats.create(tag, "Common")
    material.label(label)
    pg = material.propertyGroup("def")
    catalog_props = entry.get("properties") or {}
    safe: dict[str, Any] = {}
    skipped: list[str] = []
    for name, value in catalog_props.items():
        if _is_constant_expression(value):
            safe[name] = value
        else:
            skipped.append(name)
    if properties:
        safe.update(properties)
    result = _set_group_properties(pg, safe)
    return {
        "mode": "manual_fallback",
        "warning": "COMSOL material library link failed; created a plain 'Common' material "
                   "with constant catalog values only. Temperature/pressure-dependent "
                   "properties and material functions are NOT reproduced.",
        "properties_applied": sorted(result["applied"]),
        "properties_skipped": sorted(skipped),
        "properties_failed": result["failed"],
    }


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

def register(server, app: App) -> None:  # noqa: C901 - many small tools
    # ------------------------------------------------------------------
    # Library catalog (offline)
    # ------------------------------------------------------------------
    def mat_library_list(library: str | None = None, category: str | None = None,
                         query: str | None = None, limit: int = 100,
                         offset: int = 0) -> str:
        """List material libraries, or the materials of one library.

        The catalog is built offline from the COMSOL installation (3141 materials
        in 19 libraries for COMSOL 6.4) and needs no running COMSOL session.

        Args:
            library: library id or label, e.g. "comsol_basic_material_lib" or
                "Built-in" / "Fluids" / "AC/DC" / "Optical". Omit to list libraries.
            category: optional category filter (e.g. "Gases", "Liquids",
                "Rare earth permanent magnets") when listing materials.
            query: optional name/tag substring filter.
            limit: maximum number of materials to return (default 100, max 1000).
            offset: pagination offset.
        Returns:
            {"libraries": [...]} when no library is given, otherwise
            {"library": ..., "total": N, "materials": [{name, path, category, ...}]}.
        """
        try:
            if library is None and category is None and query is None:
                return dumps({"ok": True, "count": len(materials.library_list()),
                              "libraries": materials.library_list(),
                              **materials.summary()})
            return dumps({"ok": True, **materials.list_materials(
                library=library, category=category, query=query,
                limit=limit, offset=offset)})
        except ComsolMCPError as exc:
            return dumps(exc.to_dict())
        except Exception as exc:  # noqa: BLE001
            return error(exc, context="Listing material library")

    def mat_library_search(query: str, library: str | None = None,
                           category: str | None = None, property: str | None = None,
                           limit: int = 30) -> str:
        """Search COMSOL material libraries by name/tag/category.

        Args:
            query: search text, e.g. "copper", "ndfeb", "water", "glass".
            library: restrict to one library id/label (e.g. "Built-in", "Optical").
            category: restrict to a category (e.g. "Liquids", "Gases").
            property: only materials that define this property, e.g.
                "thermalconductivity" or "dynamicviscosity".
            limit: maximum number of results (default 30).
        Example:
            mat_library_search(query="water", library="Fluids",
                               property="dynamicviscosity")
        """
        try:
            return dumps({"ok": True, **materials.search(
                query, library=library, category=category,
                property=property, limit=limit)})
        except ComsolMCPError as exc:
            return dumps(exc.to_dict())
        except Exception as exc:  # noqa: BLE001
            return error(exc, context="Searching material library")

    def mat_library_categories(library: str | None = None, limit: int = 500) -> str:
        """List material-library categories (GUI folders) with material counts.

        Args:
            library: restrict to one library id/label; omit to list all libraries.
            limit: maximum number of category rows returned.
        Example:
            mat_library_categories(library="Fluids") -> Gases (12), Liquids (13)
        """
        try:
            return dumps({"ok": True, **materials.categories(library=library, limit=limit)})
        except ComsolMCPError as exc:
            return dumps(exc.to_dict())
        except Exception as exc:  # noqa: BLE001
            return error(exc, context="Listing material categories")

    def mat_library_info(name: str, library: str | None = None) -> str:
        """Show full offline catalog data for one library material.

        Returns the exact library path (``<library>.<tag>``) used by
        :func:`mat_add`, all property groups with their expressions, and the
        material functions involved (e.g. ``k(T)``), plus alternatives when the
        name exists in several libraries.

        Args:
            name: material display name ("Copper"), tag ("copper") or full path
                ("comsol_basic_material_lib.copper").
            library: optional library id/label to disambiguate (e.g. "Fluids").
        """
        try:
            entry = materials.get(name, library)
            alternatives = entry.pop("_alternatives", [])
            match_type = entry.pop("_match_type", "exact")
            return dumps({"ok": True, "match_type": match_type,
                          "alternatives": alternatives, "material": entry})
        except ComsolMCPError as exc:
            return dumps(exc.to_dict())
        except Exception as exc:  # noqa: BLE001
            return error(exc, context=f"Reading catalog entry '{name}'")

    # ------------------------------------------------------------------
    # Live material operations
    # ------------------------------------------------------------------
    def mat_add(name: str, library: str | None = None, component: str = "comp1",
                selection: list[int] | None = None, named: str | None = None,
                all_domains: bool = False, unlink: bool = True,
                label: str | None = None, tag: str | None = None,
                properties: dict[str, Any] | None = None,
                model: str | None = None) -> str:
        """Add (copy) a material from a COMSOL material library to a component.

        Reproduces the GUI "Add Material from Library" workflow: creates a
        ``LibraryLink`` material, loads the library values with ``reload()`` and
        by default unlinks it into an ordinary editable material with real
        library expressions (including temperature-dependent functions).

        Args:
            name: exact library material name, e.g. "Copper", "Silicon",
                "Water, liquid" (see mat_library_search / mat_library_list).
                A full path such as "comsol_basic_material_lib.copper" also works.
            library: library id or label to disambiguate ("Built-in", "Fluids",
                "Optical", ...). Recommended when a name exists in several
                libraries (e.g. "Air").
            component: component tag (default "comp1"); pass "" or "global" to
                create a global material under model definitions.
            selection: domain numbers to assign the material to (3D: domains,
                2D: domains). Omit to leave the material unassigned.
            named: named selection tag to assign instead of ``selection``.
            all_domains: true = assign all domains.
            unlink: true (default) = editable copy; false = keep it as a live
                library link (read-only, updates with the library).
            label: custom display name (default: the library material name).
            tag: custom material tag (default auto ``mat1``, ``mat2``, ...).
            properties: optional property overrides applied to the Basic group,
                e.g. {"density": "8000[kg/m^3]"}.
            model: model name/tag (None = current model).
        Returns:
            {"tag", "label", "material_path", "library", "match_type",
             "alternatives", "properties" (key values), "selection"}.
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            entry = materials.get(name, library)
            alternatives = entry.pop("_alternatives", [])
            match_type = entry.pop("_match_type", "exact")
            material_path = materials.library_link_path(entry)
            mats = _material_list(jm, component)
            material_tag = tag or _unique_tag(mats, "mat")
            material_label = label or str(entry.get("name") or name)
            result: dict[str, Any] = {
                "tag": material_tag,
                "label": material_label,
                "material_path": material_path,
                "library": entry.get("library"),
                "library_label": entry.get("library_label"),
                "match_type": match_type,
                "alternatives": [materials.compact(item) for item in alternatives],
                "linked": bool(not unlink),
            }
            material = None
            mode = "library_link"
            try:
                material = mats.create(material_tag, "LibraryLink")
                material.set("materialPath", jcast(material_path))
                material.reload()
                if unlink:
                    material.set("isLinked", jcast(False))
                material.label(material_label)
            except Exception as exc:  # noqa: BLE001 - fall back to manual material
                if material is not None:
                    try:
                        mats.remove(material_tag)
                    except Exception:
                        pass
                fallback = _fallback_manual_material(
                    mats, entry, tag=material_tag, label=material_label,
                    properties=properties)
                fallback["fallback_reason"] = str(exc).strip().splitlines()[0][:250]
                fallback.update({key: value for key, value in result.items()
                                 if key not in ("linked",)})
                fallback["linked"] = False
                return fallback
            result["mode"] = mode
            if properties:
                pg = material.propertyGroup("def")
                overrides = _set_group_properties(pg, properties)
                result["property_overrides"] = overrides
            if selection is not None or named or all_domains:
                result["selection"] = _assign_material_domains(
                    mats, material_tag, material, entities=selection,
                    named=named, all_entities=all_domains)
            else:
                result["selection"] = _selection_info(material)
            result["properties"] = _read_groups(material, groups=["def"]).get(
                "def", {}).get("properties", {})
            try:
                result["material_type"] = jstr(material.materialType())
            except Exception:
                pass
            return result

        return run_tool(_run, context=f"Adding library material '{name}'")

    def mat_create(name: str, properties: dict[str, Any] | None = None,
                   groups: dict[str, Any] | None = None,
                   material_type: str = "Common", component: str = "comp1",
                   selection: list[int] | None = None, named: str | None = None,
                   all_domains: bool = False, tag: str | None = None,
                   label: str | None = None, model: str | None = None) -> str:
        """Create a manual material with explicit properties (no library needed).

        Args:
            name: material display name, e.g. "My alloy" (becomes the label).
            properties: Basic-group properties (def group), values are COMSOL
                expressions with units, e.g.
                {"thermalconductivity": "400[W/(m*K)]",
                 "density": "8960[kg/m^3]", "heatcapacity": "385[J/(kg*K)]"}.
                Anisotropic tensors can be given as lists of 9 values.
            groups: extra property groups, e.g. {"Enu": {"E": "200[GPa]",
                "nu": "0.3"}}; group tags use COMSOL's built-in types
                ("Enu" = Young's modulus and Poisson's ratio, "linzRes",
                "idealGas", ...).
            material_type: "Common" (default, works for all physics) | "Solid" |
                "Fluid" | "PorousMedia" | "Multiphase" | "Switch" | "External" |
                "LayeredMaterial" | ...
            component: component tag (default "comp1"); "" or "global" = global.
            selection: domain numbers to assign the material to.
            named: named selection tag to assign instead of ``selection``.
            all_domains: true = assign all domains.
            tag: material tag (default auto ``mat1``, ...).
            label: custom label (default: ``name``).
            model: model name/tag (None = current model).
        Example:
            mat_create(name="Steel custom", properties={"density": "7850[kg/m^3]",
                "thermalconductivity": "44.5[W/(m*K)]", "heatcapacity": "475[J/(kg*K)]"},
                selection=[1])
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            canonical_type = _canonical_material_type(material_type)
            mats = _material_list(jm, component)
            material_tag = tag or _unique_tag(mats, "mat")
            material = mats.create(material_tag, canonical_type)
            material.label(label or name)
            result: dict[str, Any] = {
                "tag": material_tag,
                "label": label or name,
                "material_type": canonical_type,
                "mode": "manual",
            }
            applied: dict[str, Any] = {}
            if properties:
                pg = material.propertyGroup("def")
                outcome = _set_group_properties(pg, properties)
                applied["def"] = outcome["applied"]
                if outcome["failed"]:
                    result["failed"] = {"def": outcome["failed"]}
            if groups:
                for group_tag, group_value in groups.items():
                    if isinstance(group_value, dict) and "properties" in group_value:
                        group_properties = group_value.get("properties") or {}
                        descriptor = group_value.get("description")
                    else:
                        group_properties = group_value or {}
                        descriptor = None
                    try:
                        pg = _ensure_property_group(material, group_tag, descriptor)
                    except Exception as exc:  # noqa: BLE001
                        result.setdefault("failed", {})[group_tag] = str(exc).splitlines()[0][:200]
                        continue
                    outcome = _set_group_properties(pg, group_properties or {})
                    applied[group_tag] = outcome["applied"]
                    if outcome["failed"]:
                        result.setdefault("failed", {})[group_tag] = outcome["failed"]
            result["applied"] = applied
            if selection is not None or named or all_domains:
                result["selection"] = _assign_material_domains(
                    mats, material_tag, material, entities=selection,
                    named=named, all_entities=all_domains)
            else:
                result["selection"] = _selection_info(material)
            result["property_groups"] = [jstr(t) for t in material.propertyGroup().tags()]
            return result

        return run_tool(_run, context=f"Creating material '{name}'")

    def mat_list(component: str = "comp1", include_global: bool = True,
                 model: str | None = None) -> str:
        """List the materials of a component (and optionally global materials).

        Args:
            component: component tag (default "comp1"); "" or "global" lists
                only global materials.
            include_global: also list global-definition materials.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            out: dict[str, Any] = {"component": None, "materials": []}
            if not _is_global(component):
                comp = _component_java(jm, component)
                mats = comp.material()
                out["component"] = jstr(comp.tag())
                out["materials"] = [_material_overview(mats.get(tag))
                                    for tag in _material_tags(mats)]
            if include_global or _is_global(component):
                gmats = jm.material()
                out["global_materials"] = [_material_overview(gmats.get(tag))
                                           for tag in _material_tags(gmats)]
            out["count"] = len(out["materials"])
            return out

        return run_tool(_run, context="Listing materials")

    def mat_properties(tag: str, component: str = "comp1", group: str | None = None,
                       include_descriptions: bool = True,
                       model: str | None = None) -> str:
        """Read all property groups and property values of a material.

        For library materials the library link is refreshed (``reload()``) first
        so the real library values are shown.

        Args:
            tag: material tag, e.g. "mat1" (see mat_list).
            component: component tag (default "comp1"); "" or "global" for
                global materials.
            group: read only this property group tag ("def", "Enu", ...).
            include_descriptions: include COMSOL's per-property descriptions
                (localized to the COMSOL installation language).
            model: model name/tag (None = current model).
        Example:
            mat_properties(tag="mat1", group="def") ->
              properties.thermalconductivity = "400[W/(m*K)]", density = "8960[kg/m^3]"
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            material = _get_material(_material_list(jm, component), tag)
            refreshed = _refresh_library_link(material)
            data = _material_overview(material)
            data["library_values_refreshed"] = refreshed
            groups = [group] if group else None
            data["groups"] = _read_groups(material, groups=groups,
                                          include_descriptions=include_descriptions)
            return data

        return run_tool(_run, context=f"Reading material '{tag}'")

    def mat_set_property(tag: str, property: str, value: Any,
                         group: str = "def", index: int | None = None,
                         component: str = "comp1",
                         model: str | None = None) -> str:
        """Set one material property (a COMSOL expression with units).

        Args:
            tag: material tag, e.g. "mat1".
            property: property name, e.g. "thermalconductivity", "density",
                "heatcapacity", "youngsmodulus". Use mat_properties first to see
                valid names for the material.
            value: expression string ("400[W/(m*K)]"), number, or list of
                expressions for anisotropic/array properties (9 values for a 3x3
                tensor).
            group: property group tag (default "def" = Basic).
            index: optional index for setting one element of an array property.
            component: component tag (default "comp1"); "" or "global".
            model: model name/tag (None = current model).
        Example:
            mat_set_property(tag="mat1", property="density", value="8000[kg/m^3]")
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            material = _get_material(_material_list(jm, component), tag)
            try:
                pg = material.propertyGroup(group)
            except Exception as exc:
                available = []
                try:
                    available = [jstr(t) for t in material.propertyGroup().tags()]
                except Exception:
                    pass
                raise ComsolMCPError(
                    f"Property group '{group}' does not exist on material '{tag}'.",
                    hint=f"Available property groups: {available}",
                    code="property_group_not_found",
                    details={"available": available},
                ) from exc
            try:
                if index is not None:
                    pg.set(property, int(index), jcast(value))
                else:
                    _set_property(pg, property, value)
            except Exception as exc:
                available = []
                try:
                    available = [jstr(name) for name in pg.properties()]
                except Exception:
                    pass
                raise PropertyError(
                    f"Could not set property '{property}' on material '{tag}': "
                    f"{str(exc).strip().splitlines()[0] if str(exc).strip() else exc}",
                    path=f"materials/{tag}/{group}",
                    available=available,
                ) from exc
            readback = _bounded(_read_property(pg, property))
            return {"tag": tag, "group": group, "property": property,
                    "value": readback}
        return run_tool(_run, context=f"Setting material property '{property}'")

    def mat_assign(tag: str, entities: list[int] | None = None,
                   named: str | None = None, all_domains: bool = False,
                   component: str = "comp1", model: str | None = None) -> str:
        """Assign a material to domains (explicit numbers, named selection or all).

        In COMSOL, materials are assigned to domains (3 in 3D, 2 in 2D).

        Args:
            tag: material tag, e.g. "mat1".
            entities: domain entity numbers, e.g. [1, 2].
            named: named selection tag (created with selection tools).
            all_domains: true = assign every domain.
            component: component tag (default "comp1"); "" or "global".
            model: model name/tag (None = current model).
        """
        if entities is None and not named and not all_domains:
            return dumps({"ok": False, "code": "missing_selection",
                          "error": "Provide entities=[...], named='sel1' or all_domains=true.",
                          "hint": "Use mat_get_selection to read the current assignment."})

        def _run():
            m = app.models.get(model)
            jm = m.java
            mats = _material_list(jm, component)
            material = _get_material(mats, tag)
            selection = _assign_material_domains(
                mats, tag, material, entities=entities, named=named,
                all_entities=all_domains)
            return {"tag": tag, "selection": selection}

        return run_tool(_run, context=f"Assigning material '{tag}'")

    def mat_get_selection(tag: str, component: str = "comp1",
                          model: str | None = None) -> str:
        """Read the domain selection of a material.

        Args:
            tag: material tag, e.g. "mat1".
            component: component tag (default "comp1"); "" or "global".
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            material = _get_material(_material_list(jm, component), tag)
            return {"tag": tag, "selection": _selection_info(material)}
        return run_tool(_run, context=f"Reading selection of material '{tag}'")

    def mat_remove(tag: str, component: str = "comp1",
                   model: str | None = None) -> str:
        """Remove a material from a component (or from global definitions).

        Args:
            tag: material tag, e.g. "mat1".
            component: component tag (default "comp1"); "" or "global".
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            mats = _material_list(jm, component)
            _get_material(mats, tag)
            mats.remove(tag)
            return {"removed": tag, "remaining": _material_tags(mats)}
        return run_tool(_run, context=f"Removing material '{tag}'")

    def mat_rename(tag: str, label: str | None = None, new_tag: str | None = None,
                   component: str = "comp1", model: str | None = None) -> str:
        """Rename a material's display label and/or change its tag.

        Args:
            tag: current material tag, e.g. "mat1".
            label: new display name shown in COMSOL (e.g. "Copper (annealed)").
            new_tag: new material tag, e.g. "copper" (references in tree paths
                change; selections are kept).
            component: component tag (default "comp1"); "" or "global".
            model: model name/tag (None = current model).
        """
        if not label and not new_tag:
            return dumps({"ok": False, "code": "nothing_to_rename",
                          "error": "Provide label= and/or new_tag=."})

        def _run():
            m = app.models.get(model)
            jm = m.java
            mats = _material_list(jm, component)
            material = _get_material(mats, tag)
            result: dict[str, Any] = {"tag": tag}
            if new_tag and new_tag != tag:
                material.tag(new_tag)
                result["tag"] = new_tag
            if label:
                material.label(label)
                result["label"] = label
                result["label_readback"] = label_of(material)
            return result
        return run_tool(_run, context=f"Renaming material '{tag}'")

    def mat_import_xml(path: str, tags: list[str] | None = None,
                       component: str = "comp1",
                       model: str | None = None) -> str:
        """Import materials from a COMSOL material XML file (.xml) into the model.

        The XML file may contain one or more ``<material>`` definitions in
        COMSOL's Model XML format (the same format as comsol_optical_lib.xml).
        When ``tags`` is omitted every material tag found in the file is imported.

        Args:
            path: absolute path to the material XML file.
            tags: material tags inside the XML file to import (None = all).
            component: component tag (default "comp1"); "" or "global".
            model: model name/tag (None = current model).
        """
        from pathlib import Path
        from xml.etree import ElementTree as ET

        def _run():
            file = Path(path).expanduser()
            if not file.exists():
                raise ComsolMCPError(
                    f"Material XML file not found: {file}",
                    hint="Pass an absolute path to an existing COMSOL material XML file.",
                    code="file_not_found",
                )
            m = app.models.get(model)
            jm = m.java
            mats = _material_list(jm, component)
            requested = [str(tag) for tag in (tags or [])]
            discovered: list[str] = []
            if not requested:
                try:
                    root = ET.parse(file).getroot()
                    discovered = [element.get("tag") for element in root.iter("material")
                                  if element.get("tag")]
                except Exception:
                    discovered = []
                requested = discovered
            raw = mats.insert(str(file), jcast(requested))
            rows = [[jstr(cell) for cell in row] for row in raw]
            return {"imported_from": str(file), "requested_tags": requested,
                    "auto_discovered_tags": discovered,
                    "messages": rows[0] if len(rows) > 0 else [],
                    "paths": rows[1] if len(rows) > 1 else [],
                    "materials": _material_tags(mats)}
        return run_tool(_run, context=f"Importing materials from '{path}'")

    for fn in (mat_library_list, mat_library_search, mat_library_categories,
               mat_library_info, mat_add, mat_create, mat_list, mat_properties,
               mat_set_property, mat_assign, mat_get_selection, mat_remove,
               mat_rename, mat_import_xml):
        add_tool(server, fn)


# ---------------------------------------------------------------------------
# Small helpers used above (kept outside register for unit-testability)
# ---------------------------------------------------------------------------

def _canonical_material_type(material_type: str) -> str:
    text = (material_type or "Common").strip()
    for candidate in materials.MATERIAL_TYPES:
        if candidate.lower() == text.lower():
            return candidate
    raise ComsolMCPError(
        f"Unknown material type '{material_type}'.",
        hint=f"Valid COMSOL material types: {list(materials.MATERIAL_TYPES)}",
        code="unknown_material_type",
        details={"available": list(materials.MATERIAL_TYPES)},
    )


def _ensure_property_group(material, group_tag: str, description: str | None = None):
    """Return a property group, creating it from COMSOL's built-in types if needed."""
    try:
        return material.propertyGroup(group_tag)
    except Exception:
        pass
    models = material.materialmodel()
    canonical = _GROUP_ALIASES.get(group_tag.lower(), group_tag)
    descriptor = description or _KNOWN_GROUPS.get(canonical, canonical)
    return models.create(canonical, descriptor)
