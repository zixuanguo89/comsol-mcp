"""Material-library catalog: offline access to COMSOL's built-in material libraries.

COMSOL ships its material libraries as model files under
``<COMSOL>/Multiphysics/data/`` (``comsol_basic_material_lib.mph``,
``comsol_fluids_lib.mph``, ``comsol_acdc_lib.mph``, ..., and
``comsol_optical_lib.xml``).  ``scripts/build_material_catalog.py`` parses those
files **offline** and writes ``comsol_mcp/catalogs/material_library.json``, which
this module loads and indexes so that an agent can discover materials, their
categories and their property expressions *without* touching COMSOL.

Catalog JSON layout (generated, do not edit by hand)::

    {
      "generated_at": "...", "comsol_version": "6.4", "source_dir": "...",
      "library_count": 19, "material_count": 3141,
      "libraries": [{"id": "comsol_basic_material_lib", "label": "Built-in",
                     "file": "comsol_basic_material_lib.mph", "format": "mph",
                     "count": 35, "categories": [...], "categories_source": "node_group"}],
      "materials": [{
          "name": "Copper", "tag": "copper",
          "library": "comsol_basic_material_lib", "library_label": "Built-in",
          "path": "comsol_basic_material_lib.copper",     # COMSOL materialPath
          "type": "Common", "material_type": "solid",
          "family": "copper", "categories": ["Common"], "category": "Common",
          "tags": ["copper", "solid", "Common"],
          "properties": {"thermalconductivity": "400[W/(m*K)]", ...},   # Basic group
          "groups": {"def": {"label": "Basic",
                             "properties": {...}, "functions": ["k", "rho"],
                             "inputs": ["temperature"], "outputs": [...]},
                     "Enu": {...}}
      }]
    }

``path`` is exactly the string COMSOL expects for a material library link
(``model.material().create(tag, "LibraryLink").set("materialPath", path)``).
After ``reload()`` the linked material exposes the library values; unlinking it
(``set("isLinked", false)``) turns it into an editable copy, which is how
``mat_add`` reproduces the GUI "add material from library" workflow.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from ..errors import ComsolMCPError

CATALOG_PATH = Path(__file__).parent.parent / "catalogs" / "material_library.json"

#: Properties shown in compact search results (name -> preferred unit hint).
KEY_PROPERTIES = (
    "density",
    "heatcapacity",
    "thermalconductivity",
    "electricconductivity",
    "electricalconductivity",
    "relpermittivity",
    "relpermeability",
    "youngsmodulus",
    "poissonsratio",
    "dynamicviscosity",
)

#: Materials from these libraries are preferred when a name is ambiguous.
_LIBRARY_PRIORITY = {
    "comsol_basic_material_lib": 0,
    "comsol_fluids_lib": 1,
    "comsol_acdc_lib": 2,
    "comsol_mems_lib": 3,
    "comsol_piezo_lib": 4,
}

_WHITESPACE = re.compile(r"\s+")

#: Material types accepted by ``MaterialList.create(tag, type)`` in COMSOL 6.4.
MATERIAL_TYPES = (
    "Common", "Solid", "Fluid", "PorousMedia", "Multiphase", "Switch", "Link",
    "LibraryLink", "External", "LayeredMaterial", "LayeredMaterialLink",
    "LayeredMaterialStack", "LayeredMaterialStackLink", "ConstituentLink",
    "Effective", "ImFluid", "Pellet",
)


# ---------------------------------------------------------------------------
# Loading and indexes
# ---------------------------------------------------------------------------

def _norm(value: str | None) -> str:
    return _WHITESPACE.sub(" ", (value or "").strip()).lower()


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """Load the generated catalog (cached; a few MB of JSON is parsed once)."""
    if not CATALOG_PATH.exists():
        return {"generated_at": None, "libraries": [], "materials": [],
                "library_count": 0, "material_count": 0}
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _index() -> dict[str, Any]:
    """Build lookup indexes over the material list (name / tag / path)."""
    materials = _catalog().get("materials", [])
    by_name: dict[str, list[int]] = {}
    by_path: dict[str, int] = {}
    by_tag: dict[tuple[str, str], int] = {}
    by_library: dict[str, list[int]] = {}
    for index, material in enumerate(materials):
        by_name.setdefault(_norm(material.get("name")), []).append(index)
        library = material.get("library") or ""
        by_library.setdefault(library, []).append(index)
        if material.get("path"):
            by_path.setdefault(_norm(material["path"]), index)
        tag = material.get("tag") or ""
        if tag:
            by_tag.setdefault((library, _norm(tag)), index)
    return {"materials": materials, "by_name": by_name, "by_path": by_path,
            "by_tag": by_tag, "by_library": by_library}


def available() -> bool:
    """True when the generated material catalog file exists."""
    return CATALOG_PATH.exists()


def summary() -> dict:
    """Catalog summary: counts per library and in total."""
    catalog = _catalog()
    return {
        "catalog": str(CATALOG_PATH),
        "available": available(),
        "generated_at": catalog.get("generated_at"),
        "comsol_version": catalog.get("comsol_version"),
        "library_count": catalog.get("library_count", 0),
        "material_count": catalog.get("material_count", 0),
    }


def library_list() -> list[dict]:
    """All material libraries with their material counts and categories."""
    return [dict(library) for library in _catalog().get("libraries", [])]


def library_ids() -> list[str]:
    return [library["id"] for library in library_list()]


def library_labels() -> dict[str, str]:
    return {library["id"]: library.get("label") or library["id"] for library in library_list()}


def _resolve_library(library: str | None) -> str | None:
    """Accept a library id, label or file stem; return the canonical id."""
    if not library:
        return None
    needle = _norm(library)
    for item in library_list():
        for candidate in (item["id"], item.get("label"), item.get("file")):
            if candidate and _norm(candidate) == needle:
                return item["id"]
    for item in library_list():
        if needle and needle in _norm(item["id"]):
            return item["id"]
    raise ComsolMCPError(
        f"Unknown material library '{library}'.",
        hint=f"Available libraries: {library_ids()}",
        code="unknown_material_library",
        details={"available": library_ids()},
    )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _key_properties(properties: dict[str, Any] | None) -> dict[str, Any]:
    if not properties:
        return {}
    out: dict[str, Any] = {}
    for name in KEY_PROPERTIES:
        if name in properties:
            out[name] = properties[name]
    return out


def compact(material: dict) -> dict:
    """Compact JSON-safe overview of one catalog entry (for list/search results)."""
    summary = {
        "name": material.get("name"),
        "path": material.get("path"),
        "library": material.get("library"),
        "library_label": material.get("library_label"),
        "type": material.get("type"),
        "material_type": material.get("material_type"),
        "category": material.get("category"),
    }
    family = material.get("family")
    if family:
        summary["family"] = family
    groups = material.get("groups") or {}
    if groups:
        summary["property_groups"] = list(groups)
    properties = material.get("properties") or {}
    if properties:
        summary["n_properties"] = len(properties)
        summary["key_properties"] = _key_properties(properties)
    return summary


def describe(material: dict, *, include_groups: bool = True) -> dict:
    """Full JSON-safe description of one catalog entry."""
    data = dict(material)
    if not include_groups:
        data.pop("groups", None)
    return data


def property_names(material: dict) -> list[str]:
    """All property names of a material (union over its property groups)."""
    names: list[str] = []
    for group in (material.get("groups") or {}).values():
        for name in (group.get("properties") or {}):
            if name not in names:
                names.append(name)
    for name in material.get("properties") or {}:
        if name not in names:
            names.append(name)
    return names


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def _material_indices(library: str | None = None) -> list[int]:
    index = _index()
    if library is None:
        return list(range(len(index["materials"])))
    return index["by_library"].get(library, [])


def _matches_query(material: dict, query_l: str) -> bool:
    if not query_l:
        return True
    # NOTE: ``family`` is COMSOL's material type template (air/water/custom) and
    # is intentionally NOT searched: it would match every liquid for "water".
    haystacks = [material.get("name"), material.get("tag"), material.get("path"),
                 material.get("category"), " ".join(material.get("categories") or []),
                 " ".join(material.get("tags") or [])]
    return any(query_l in _norm(text) for text in haystacks if text)


def list_materials(library: str | None = None, category: str | None = None,
                   query: str | None = None, limit: int = 100,
                   offset: int = 0) -> dict:
    """List materials (optionally filtered by library/category/name substring)."""
    index = _index()
    materials = index["materials"]
    canonical = _resolve_library(library)
    category_l = _norm(category)
    query_l = _norm(query)
    selected: list[dict] = []
    for position in _material_indices(canonical):
        material = materials[position]
        if category_l and not any(
                category_l in _norm(cat) for cat in material.get("categories") or []):
            continue
        if not _matches_query(material, query_l):
            continue
        selected.append(material)
    total = len(selected)
    limit = max(1, min(int(limit or 100), 1000))
    offset = max(0, int(offset or 0))
    page = selected[offset:offset + limit]
    return {
        "total": total,
        "count": len(page),
        "offset": offset,
        "limit": limit,
        "truncated": total > offset + len(page) or offset > 0,
        "materials": [compact(material) for material in page],
    }


def search(query: str, library: str | None = None, category: str | None = None,
           property: str | None = None, limit: int = 30) -> dict:
    """Search materials by name/tag/category; optionally require a property."""
    query_l = _norm(query)
    if not query_l:
        raise ComsolMCPError(
            "mat_library_search needs a non-empty query.",
            hint="Example: query='copper' or query='water'. Use mat_library_list "
                 "to list materials by library/category.",
            code="empty_query",
        )
    index = _index()
    materials = index["materials"]
    canonical = _resolve_library(library)
    category_l = _norm(category)
    property_l = _norm(property)
    scored: list[tuple[tuple, dict]] = []
    for position in _material_indices(canonical):
        material = materials[position]
        if category_l and not any(
                category_l in _norm(cat) for cat in material.get("categories") or []):
            continue
        names = property_names(material) if property_l else []
        if property_l and not any(property_l == _norm(name) for name in names):
            continue
        score = _score(material, query_l)
        if score is None:
            continue
        scored.append((score, material))
    scored.sort(key=lambda item: (item[0], _norm(item[1].get("name"))))
    limit = max(1, min(int(limit or 30), 500))
    return {
        "query": query,
        "library": canonical,
        "category": category,
        "property": property,
        "total": len(scored),
        "truncated": len(scored) > limit,
        "materials": [compact(material) for _, material in scored[:limit]],
    }


def _score(material: dict, query_l: str) -> tuple | None:
    name = _norm(material.get("name"))
    tag = _norm(material.get("tag"))
    if name == query_l:
        rank = 0
    elif tag == query_l:
        rank = 1
    elif name.startswith(query_l):
        rank = 2
    elif query_l in name:
        rank = 3
    elif tag and query_l in tag:
        rank = 4
    elif any(query_l in _norm(cat) for cat in material.get("categories") or []):
        rank = 5
    elif _matches_query(material, query_l):
        rank = 6
    else:
        return None
    return (rank, _LIBRARY_PRIORITY.get(material.get("library") or "", 50))


def categories(library: str | None = None, limit: int = 500) -> dict:
    """Categories (library folders / material families) with material counts."""
    index = _index()
    materials = index["materials"]
    canonical = _resolve_library(library)
    counts: dict[tuple[str, str], int] = {}
    for position in _material_indices(canonical):
        material = materials[position]
        for category in material.get("categories") or []:
            key = (material.get("library") or "", str(category))
            counts[key] = counts.get(key, 0) + 1
    groups: list[dict] = []
    for (library_id, category), count in sorted(counts.items()):
        groups.append({"library": library_id,
                       "library_label": library_labels().get(library_id, library_id),
                       "category": category, "count": count})
    total = len(groups)
    limit = max(1, min(int(limit or 500), 2000))
    return {"total": total, "truncated": total > limit, "limit": limit,
            "categories": groups[:limit]}


# ---------------------------------------------------------------------------
# Resolution (name -> one exact catalog entry)
# ---------------------------------------------------------------------------

def lookup(name_or_path: str, library: str | None = None) -> dict:
    """Resolve a user-supplied material reference to catalog entries.

    Accepts (case-insensitive): the display name (``"Copper"``), the material tag
    (``"copper"``), the full library path (``"comsol_basic_material_lib.copper"``)
    or a unique name fragment (``"copper"``).  Returns::

        {"matches": [<full entries>], "match": <entry or None>, "ambiguous": bool,
         "match_type": "path"|"name"|"tag"|"fuzzy"|"none", "alternatives": [...]}
    """
    text = (name_or_path or "").strip()
    if not text:
        raise ComsolMCPError("Material name is required.",
                             hint="Example: mat_add(name='Copper'). Use "
                                  "mat_library_search to find library names.",
                             code="missing_material_name")
    index = _index()
    materials = index["materials"]
    canonical = _resolve_library(library)

    # 1) Full material path ("<library>.<tag>").
    if "." in text:
        position = index["by_path"].get(_norm(text))
        if position is not None:
            entry = materials[position]
            if canonical and entry.get("library") != canonical:
                pass  # explicit path wins; report library mismatch only via candidates
            return {"match": entry, "matches": [entry], "ambiguous": False,
                    "match_type": "path", "alternatives": []}

    # 2) Exact display name (case-insensitive, whitespace-normalised).
    candidates: list[dict] = []
    text_norm = _norm(text)
    for position in _material_indices(canonical):
        material = materials[position]
        if _norm(material.get("name")) == text_norm:
            candidates.append(material)

    # 3) Exact material tag (only when no display name matched).
    if not candidates:
        if canonical:
            position = index["by_tag"].get((canonical, text_norm))
            if position is not None:
                candidates.append(materials[position])
        else:
            for (library_id, tag), position in index["by_tag"].items():
                if tag == text_norm:
                    candidates.append(materials[position])

    if not candidates:
        # 4) Fuzzy: unique name/tag substring match.
        fuzzy: list[dict] = []
        for position in _material_indices(canonical):
            if _score(materials[position], _norm(text)) is not None:
                fuzzy.append(materials[position])
        if len(fuzzy) == 1:
            return {"match": fuzzy[0], "matches": fuzzy, "ambiguous": False,
                    "match_type": "fuzzy", "alternatives": []}
        return {"match": None, "matches": [], "ambiguous": len(fuzzy) > 1,
                "match_type": "none", "alternatives": fuzzy[:20]}

    if len(candidates) == 1:
        return {"match": candidates[0], "matches": candidates, "ambiguous": False,
                "match_type": "name", "alternatives": []}

    ordered = sorted(candidates, key=lambda material: (
        _LIBRARY_PRIORITY.get(material.get("library") or "", 50),
        _norm(material.get("library"))))
    match = ordered[0]
    return {"match": match, "matches": ordered, "ambiguous": True,
            "match_type": "name", "alternatives": ordered[1:]}


def get(name_or_path: str, library: str | None = None) -> dict:
    """Return one catalog entry or raise an actionable error listing candidates."""
    result = lookup(name_or_path, library)
    if result["match"] is None:
        alternatives = result.get("alternatives") or []
        if alternatives:
            names = [f"{material.get('name')} ({material.get('library_label')})"
                     for material in alternatives]
            raise ComsolMCPError(
                f"Material '{name_or_path}' is ambiguous; {len(alternatives)} candidates match.",
                hint="Pass an exact name or a library. Candidates: " + ", ".join(names[:15]),
                code="ambiguous_material",
                details={"candidates": [compact(material) for material in alternatives]},
            )
        raise ComsolMCPError(
            f"Material '{name_or_path}' was not found in the material library catalog.",
            hint="Search names with mat_library_search(query=...) or list a library "
                 "with mat_library_list(library='comsol_basic_material_lib').",
            code="material_not_found",
        )
    entry = result["match"]
    if result["ambiguous"] or result["match_type"] == "fuzzy":
        entry = dict(entry)
        entry["_alternatives"] = [compact(material) for material in result["alternatives"]]
        entry["_match_type"] = result["match_type"]
    return entry


# ---------------------------------------------------------------------------
# Library-link helpers (used by mat_add)
# ---------------------------------------------------------------------------

def library_link_path(material: dict) -> str:
    """The ``materialPath`` string COMSOL needs for a material library link."""
    path = material.get("path")
    if not path:
        raise ComsolMCPError(
            f"Catalog entry '{material.get('name')}' has no library path.",
            code="invalid_catalog_entry",
        )
    return path


def library_source_file(material: dict) -> Path | None:
    """Absolute path of the source .mph/.xml library file (if it still exists)."""
    library = material.get("library")
    catalog = _catalog()
    source_dir = catalog.get("source_dir")
    if not library or not source_dir:
        return None
    for item in catalog.get("libraries", []):
        if item["id"] == library and item.get("file"):
            path = Path(source_dir) / item["file"]
            if path.exists():
                return path
    return None
