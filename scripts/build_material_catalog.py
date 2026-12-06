"""Build ``src/comsol_mcp/catalogs/material_library.json`` from COMSOL's own material libraries.

COMSOL ships its material libraries as *model files* in
``<COMSOL>/Multiphysics/data/``:

* ``comsol_basic_material_lib.mph``, ``comsol_fluids_lib.mph``, ``magnetic_lib.mph``,
  ``comsol_acdc_lib.mph``, ... — normal ``.mph`` archives (ZIP) whose ``dmodel.xml``
  holds the serialized model, including one ``<Material>`` element per material.
* ``comsol_optical_lib.xml`` — the optical material library in COMSOL's *Model XML*
  format (``<archive><model><material>...``).

Both formats carry, per material: display name, tag, material type, property
groups (``MaterialModel``) with the actual property *expressions* (constants with
units, temperature/pressure dependent expressions, tensors, ...), plus the
library category (``nodeGroup`` tree).

This script parses those files **offline** (no COMSOL/Java required) and emits a
single JSON catalog used by the ``mat_library_*`` MCP tools and by ``mat_add``
(which turns a catalog entry into a real material through a COMSOL material
library link: ``material.create(tag, "LibraryLink")`` +
``set("materialPath", "<library>.<material tag>")``).

Usage
-----
::

    python scripts/build_material_catalog.py
    python scripts/build_material_catalog.py --data-dir "C:/Program Files/COMSOL/COMSOL64/Multiphysics/data"
    python scripts/build_material_catalog.py --list-libraries     # just print what would be parsed

The output structure is documented in ``src/comsol_mcp/core/materials.py``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = Path(r"C:\Program Files\COMSOL\COMSOL64\Multiphysics\data")
DEFAULT_OUT = ROOT / "src" / "comsol_mcp" / "catalogs" / "material_library.json"

#: Human readable names for the library files shipped with COMSOL 6.4.
LIBRARY_LABELS: dict[str, str] = {
    "comsol_basic_material_lib": "Built-in",
    "comsol_fluids_lib": "Fluids",
    "comsol_acdc_lib": "AC/DC",
    "comsol_mems_lib": "MEMS",
    "comsol_piezo_lib": "Piezoelectricity",
    "corr_lib": "Corrosion",
    "edis_lib": "Electric Discharge",
    "eqdis_lib": "Equilibrium Discharge",
    "magnetic_lib": "Magnetic Materials",
    "rf_lib": "RF",
    "semi_lib": "Semiconductor",
    "thermoelectric_lib": "Thermoelectric",
    "battery_lib": "Battery Design",
    "bioheat_lib": "Bioheat",
    "building_lib": "Building Materials",
    "composite_lib": "Composite Materials",
    "fce_lib": "Fuel Cell & Electrolyzer",
    "piezor_lib": "Piezoresistance",
    "comsol_optical_lib": "Optical",
}

#: Property names that are interesting for a quick overview / compatibility check.
KEY_PROPERTIES = (
    "density", "heatcapacity", "thermalconductivity", "electricalconductivity",
    "electricconductivity", "relpermittivity", "relpermeability", "youngsmodulus",
    "poissonsratio", "dynamicviscosity", "soundspeed", "thermalexpansioncoefficient",
)

MAX_VALUE_CHARS = 400


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------

def _split_outside_quotes(text: str, sep: str) -> list[str]:
    """Split ``text`` on ``sep`` but not inside single quotes ('...')."""
    parts: list[str] = []
    token: list[str] = []
    quote = False
    i = 0
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text):
            token.append(text[i:i + 2])
            i += 2
            continue
        if char == "'":
            quote = not quote
            token.append(char)
        elif char == sep and not quote:
            parts.append("".join(token))
            token = []
        else:
            token.append(char)
        i += 1
    parts.append("".join(token))
    return parts


def _unescape(text: str) -> str:
    """Undo COMSOL's inline escaping (``\\,`` -> ``,`` and friends)."""
    return (
        text.replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\'", "'")
        .replace("\\\\", "\\")
    )


def _strip_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1]
    return text


def decode_param_value(raw: str, *, max_chars: int = MAX_VALUE_CHARS) -> Any:
    """Decode a ``<param value="...">`` from ``dmodel.xml``.

    COMSOL serializes property values as ``<count>|<type>,'<value>'|...`` where
    ``type`` is currently always ``1`` (a string expression) and ``count`` is 1
    for scalars, or the number of array/tensor entries (2, 3, 6, 9, 18, 36, ...).
    Values may contain an escaped comma (``\\,``); nothing else is quoted.
    """
    if raw is None:
        return ""
    text = raw.strip()
    if "|" not in text:
        return _truncate(text, max_chars)
    head, rest = text.split("|", 1)
    try:
        count = int(head)
    except ValueError:
        return _truncate(text, max_chars)
    segments = _split_outside_quotes(rest, "|")
    if len(segments) != count or count < 1:
        return _truncate(text, max_chars)
    values: list[str] = []
    for segment in segments:
        _kind, _, payload = segment.partition(",")
        values.append(_unescape(_strip_quotes(payload)))
    if count == 1:
        return _truncate(values[0], max_chars)
    return [_truncate(item, max_chars) for item in values]


def _truncate(text: str, max_chars: int) -> str:
    text = text.strip()
    if max_chars and len(text) > max_chars:
        return text[: max_chars - 1] + "\u2026"
    return text


def decode_braced(value: str, *, max_chars: int = MAX_VALUE_CHARS) -> Any:
    """Decode a Model-XML ``set`` value.

    The Model XML format uses ``'1.5[mm]'`` for scalars and MATLAB-like brace
    literals for arrays/matrices: ``{'1','0','0','0','1','0','0','0','1'}``.
    Nested brace matrices (``{{'a','b'},{'c','d'}}``) are kept as raw text.
    """
    text = (value or "").strip()
    if not text:
        return ""
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1]
        # Nested braces (matrix/table): keep the raw expression, it is compact
        # enough and remains valid COMSOL syntax.
        if "{" in inner:
            return _truncate(text, max_chars)
        items = [_unescape(_strip_quotes(item)) for item in _split_outside_quotes(inner, ",")]
        items = [item for item in items if item != ""]
        if len(items) == 1:
            return _truncate(items[0], max_chars)
        if items and all(item == "" for item in items):
            return ""
        return [_truncate(item, max_chars) for item in items]
    return _truncate(_unescape(_strip_quotes(text)), max_chars)


def _clean(name: str) -> str:
    return " ".join((name or "").split())


# ---------------------------------------------------------------------------
# Category tree
# ---------------------------------------------------------------------------

class CategoryTree:
    """Library category tree parsed from ``<NodeGroup>`` elements.

    COMSOL stores the material-library folder hierarchy as *node groups*; each
    material references the folder with a path such as
    ``/nodeGroup/gases`` or ``/nodeGroup/rogers/feature/rogersro4000``
    (``.mph`` format) or belongs to a group via ``<add tag="..."/>`` (Model XML).
    """

    def __init__(self) -> None:
        self._names: dict[tuple[str, ...], str] = {}
        self.tag_to_paths: dict[str, list[list[str]]] = {}

    # -- .mph format -----------------------------------------------------
    def register_node_group(self, element: ET.Element, prefix: tuple[str, ...] = ()) -> None:
        tag = element.get("tag") or ""
        label = element.get("name") or ""
        if not label:
            for child in element:
                if child.tag == "label":
                    label = child.get("label") or ""
        if tag:
            path = prefix + (tag,)
            self._names.setdefault(path, _clean(label) or tag)
            for child in element:
                if child.tag == "NodeGroupList":
                    for sub in child:
                        if sub.tag == "NodeGroup":
                            self.register_node_group(sub, path)

    def resolve_path(self, reference: str) -> list[str]:
        """Resolve ``/nodeGroup/a/feature/b`` to display names ``[A, B]``."""
        tokens = [tok for tok in reference.strip().split("/") if tok]
        path: list[str] = []
        names: list[str] = []
        for token in tokens:
            if token in ("nodeGroup", "feature"):
                continue
            path = path + [token]
            names.append(self._names.get(tuple(path), token))
        return names

    # -- Model XML format ------------------------------------------------
    def register_xml_node_group(self, element: ET.Element,
                                prefix: tuple[str, ...] = ()) -> None:
        tag = element.get("tag") or ""
        label = ""
        for child in element:
            if child.tag == "label":
                label = child.get("label") or ""
        if not tag:
            return
        path = prefix + (tag,)
        self._names.setdefault(path, _clean(label) or tag)
        for child in element:
            if child.tag == "set" and child.get("name") != "type":
                continue
            if child.tag == "add" and child.get("tag"):
                self.tag_to_paths.setdefault(child.get("tag"), []).append(list(path))
            if child.tag == "feature":
                self.register_xml_node_group(child, path)

    def resolve_material_tags(self, tag: str) -> list[list[str]]:
        """Full display-name paths for a material tag (Model XML ``add`` groups)."""
        out: list[list[str]] = []
        for path in self.tag_to_paths.get(tag, []):
            names = [self._names.get(tuple(path[:index]), path[index - 1])
                     for index in range(1, len(path) + 1)]
            out.append(names)
        return out


# ---------------------------------------------------------------------------
# .mph (ZIP + dmodel.xml) parsing
# ---------------------------------------------------------------------------

def _material_type_name(raw: str | None) -> str:
    mapping = {
        "SOLID": "solid", "NON_SOLID": "non_solid", "FLUID": "fluid",
        "POROUS": "porous", "MULTIPHASE": "multiphase",
        "LAYERED": "layered", "ELECTROMAGNETIC": "electromagnetic",
    }
    return mapping.get((raw or "").strip().upper(), (raw or "").strip().lower())


def _property_value_of(material: ET.Element, prop: str) -> str | None:
    for child in material:
        if child.tag == "propertyValue" and child.get("name") == f"p:{prop}":
            return child.get("value")
    return None


def _parse_mph_material(material: ET.Element, library: str, label: str,
                        categories: CategoryTree) -> dict:
    name = _clean(material.get("name") or "")
    tag = material.get("tag") or ""
    op = material.get("op") or ""
    info: dict[str, Any] = {
        "name": name,
        "tag": tag,
        "library": library,
        "library_label": label,
        "path": f"{library}.{tag}",
        "type": op or "Common",
    }
    enum = None
    node_group_paths: list[str] = []
    for child in material:
        if child.tag == "materialType" and child.text:
            enum = child.text.strip()
        elif child.tag == "nodeGroup" and child.text:
            node_group_paths.append(child.text.strip())
    info["material_type"] = _material_type_name(enum)
    family = _property_value_of(material, "family")
    if family:
        info["family"] = _clean(family)
    cat_paths = [path for ref in node_group_paths if (path := categories.resolve_path(ref))]
    if cat_paths:
        info["categories"] = [" / ".join(path) for path in cat_paths]
        info["category"] = info["categories"][0]

    groups: dict[str, Any] = {}
    for model_list in material.findall("MaterialModelList"):
        for model in model_list.findall("MaterialModel"):
            gtag = model.get("tag") or ""
            group: dict[str, Any] = {"label": _clean(model.get("name") or gtag)}
            properties: dict[str, Any] = {}
            descriptions: dict[str, str] = {}
            document = None
            for child in model:
                if child.tag == "param" and child.get("param"):
                    pname = child.get("param")
                    value = decode_param_value(child.get("value") or "")
                    if pname.startswith("INFO_PREFIX:"):
                        continue
                    if pname.startswith("DESCR_PREFIX:"):
                        target = pname.split(":", 1)[1]
                        if target == "doc":
                            document = value
                        elif isinstance(value, str) and value:
                            descriptions[target] = value
                        continue
                    properties[pname] = value
            functions: list[str] = []
            for func in model.findall("FunctionFeatureList/FunctionFeature"):
                for child in func:
                    if child.tag == "propertyValue" and child.get("name") == "p:funcname":
                        functions.append(child.get("value") or func.get("tag") or "")
                        break
                else:
                    functions.append(func.get("tag") or "")
            inputs: list[str] = []
            outputs: list[str] = []
            for child in model:
                if child.tag == "input" and (child.text or "").strip():
                    inputs.append(child.text.strip())
                elif child.tag == "output" and (child.text or "").strip():
                    outputs.append(child.text.strip())
            if properties:
                group["properties"] = properties
            if functions:
                group["functions"] = functions
            if inputs:
                group["inputs"] = inputs
            if outputs:
                group["outputs"] = outputs
            if descriptions:
                group["descriptions"] = descriptions
            if document:
                group["document"] = document
            if properties or functions:
                groups[gtag] = group
    if groups:
        info["groups"] = groups
        basic = groups.get("def") or {}
        props = basic.get("properties") or {}
        if props:
            info["properties"] = props
    return info


def parse_mph_library(path: Path, label: str, categories: CategoryTree,
                      max_chars: int = MAX_VALUE_CHARS) -> dict:
    """Parse one ``.mph`` material library archive."""
    with zipfile.ZipFile(path) as archive:
        if "dmodel.xml" not in archive.namelist():
            raise ValueError(f"{path.name}: archive has no dmodel.xml")
        root = ET.fromstring(archive.read("dmodel.xml"))
    # Root-level node groups define the library category tree.
    for child in root:
        if child.tag == "NodeGroupList":
            for node_group in child:
                if node_group.tag == "NodeGroup":
                    categories.register_node_group(node_group)
    materials: list[dict] = []
    for child in root:
        if child.tag != "MaterialList" or child.get("tag") != "material":
            continue
        for material in child:
            if material.tag != "Material":
                continue
            try:
                entry = _parse_mph_material(material, path.stem, label, categories)
            except Exception as exc:  # pragma: no cover - defensive
                print(f"  [warn] {path.name}: failed material "
                      f"{material.get('name')!r}: {exc}", file=sys.stderr)
                continue
            if entry["name"]:
                materials.append(entry)
    # The category tree is only known after the parse; expose used categories.
    used = sorted({cat for mat in materials for cat in mat.get("categories", [])})
    return {"id": path.stem, "label": label, "file": path.name, "format": "mph",
            "name": path.stem, "materials": materials, "categories": used}


# ---------------------------------------------------------------------------
# Model XML (comsol_optical_lib.xml) parsing
# ---------------------------------------------------------------------------

def _parse_xml_material(material: ET.Element, library: str, label: str,
                        categories: CategoryTree) -> dict | None:
    tag = material.get("tag")
    if not tag:
        return None  # library descriptor (<material><label .../></material>)
    name = ""
    for child in material:
        if child.tag == "label":
            name = _clean(child.get("label") or "")
    if not name:
        name = tag
    info: dict[str, Any] = {
        "name": name,
        "tag": tag,
        "library": library,
        "library_label": label,
        "path": f"{library}.{tag}",
        "type": material.get("type") or "Common",
    }
    family = None
    for child in material:
        if child.tag == "set" and child.get("name") == "family":
            family = decode_braced(child.get("value") or "")
    if isinstance(family, str) and family:
        info["family"] = _clean(family)

    groups: dict[str, Any] = {}
    group_descriptions: dict[str, str] = {}
    for group_element in material.findall("propertyGroup"):
        gtag = group_element.get("tag") or "def"
        group: dict[str, Any] = {"label": _clean(group_element.get("descr") or gtag)}
        properties: dict[str, Any] = {}
        functions: list[str] = []
        for child in group_element:
            if child.tag == "set" and child.get("name"):
                pname = child.get("name")
                properties[pname] = decode_braced(child.get("value") or "")
            elif child.tag == "func":
                for sub in child:
                    if sub.tag == "set" and sub.get("name") == "funcname":
                        functions.append(sub.get("value") or child.get("tag") or "")
                        break
                else:
                    functions.append(child.get("tag") or "")
        if properties:
            group["properties"] = properties
            for pname, value in properties.items():
                if pname.endswith("_desc") and isinstance(value, str):
                    target = pname[: -len("_desc")]
                    group_descriptions[target] = value
        if functions:
            group["functions"] = functions
        if properties or functions:
            groups[gtag] = group
    if groups:
        info["groups"] = groups
        basic = groups.get("def") or {}
        props = basic.get("properties") or {}
        if props:
            info["properties"] = props
    cat_paths = categories.resolve_material_tags(tag)
    if cat_paths:
        info["categories"] = [" / ".join(path) for path in cat_paths]
        info["category"] = info["categories"][0]
    return info


def parse_xml_library(path: Path, label: str, categories: CategoryTree,
                      max_chars: int = MAX_VALUE_CHARS) -> dict:
    """Parse a COMSOL Model XML material library (``comsol_optical_lib.xml``)."""
    root = ET.parse(path).getroot()
    model = root.find("model")
    if model is None:
        raise ValueError(f"{path.name}: no <model> element")
    for child in model:
        if child.tag == "nodeGroup":
            categories.register_xml_node_group(child)
    materials: list[dict] = []
    for material in model.findall("material"):
        try:
            entry = _parse_xml_material(material, path.stem, label, categories)
        except Exception as exc:  # pragma: no cover - defensive
            print(f"  [warn] {path.name}: failed material: {exc}", file=sys.stderr)
            continue
        if entry:
            materials.append(entry)
    used = sorted({cat for mat in materials for cat in mat.get("categories", [])})
    return {"id": path.stem, "label": label, "file": path.name, "format": "xml",
            "name": path.stem, "materials": materials, "categories": used}


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

_MATERIAL_TYPE_LABELS = {
    "solid": "Solid",
    "non_solid": "Non-solid",
    "fluid": "Fluid",
    "porous": "Porous",
    "multiphase": "Multiphase",
    "layered": "Layered",
    "electromagnetic": "Electromagnetic",
}


def _enrich_material(material: dict) -> None:
    """Add fallback categories and a searchable tag list to a material entry.

    ``family`` is COMSOL's material *type template* (e.g. ``air``/``water``/
    ``custom``), not a unique material family; it is kept as a field but not used
    as a search tag (searching "water" must not match every liquid).
    """
    if not material.get("categories"):
        material_type = (material.get("material_type") or "").strip()
        label = _MATERIAL_TYPE_LABELS.get(material_type)
        if not label:
            material_kind = (material.get("type") or "Common").strip()
            label = "Common" if material_kind.lower() == "common" else material_kind
        material["categories"] = [label]
        material["category"] = label
    tags: list[str] = []
    for category in material.get("categories", []):
        for part in str(category).split(" / "):
            part = _clean(part)
            if part and part.lower() not in {t.lower() for t in tags}:
                tags.append(part)
    material["tags"] = tags


def discover_library_files(data_dir: Path) -> list[Path]:
    files = [p for p in sorted(data_dir.glob("*.mph"))
             if any(key in p.stem for key in ("lib", "material"))]
    files += sorted(p for p in data_dir.glob("*.xml") if p.suffix == ".xml")
    return files


def build(data_dir: Path, out: Path, *, max_chars: int = MAX_VALUE_CHARS,
          verbose: bool = True) -> dict:
    files = discover_library_files(data_dir)
    if not files:
        raise SystemExit(f"No COMSOL material library files found in {data_dir}")
    if verbose:
        print(f"Parsing {len(files)} library file(s) from {data_dir}")
    categories = CategoryTree()  # shared: node-group tags are namespaced per library
    libraries: list[dict] = []
    all_materials: list[dict] = []
    for path in files:
        label = LIBRARY_LABELS.get(path.stem, path.stem.replace("_", " ").title())
        t0 = time.perf_counter()
        # A fresh category tree per library (node-group tags are library-local).
        local_categories = CategoryTree()
        if path.suffix.lower() == ".mph":
            library = parse_mph_library(path, label, local_categories, max_chars)
        else:
            library = parse_xml_library(path, label, local_categories, max_chars)
        elapsed = time.perf_counter() - t0
        count = len(library["materials"])
        if count == 0:
            if verbose:
                print(f"  skip  {path.name:34s} (no materials)")
            continue
        libraries.append({
            "id": library["id"],
            "label": library["label"],
            "file": library["file"],
            "format": library["format"],
            "count": count,
            "categories": library["categories"],
        })
        real_categories = list(library["categories"])
        for entry in library["materials"]:
            _enrich_material(entry)
        all_materials.extend(library["materials"])
        libraries[-1]["categories"] = sorted(
            {cat for entry in library["materials"] for cat in entry.get("categories", [])})
        libraries[-1]["categories_source"] = (
            "node_group" if real_categories else "material_type")
        if verbose:
            print(f"  {path.name:34s} {count:5d} materials  "
                  f"{len(library['categories']):2d} categories  ({elapsed:5.1f}s)")
    catalog = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "comsol_version": "6.4",
        "source_dir": str(data_dir),
        "library_count": len(libraries),
        "material_count": len(all_materials),
        "libraries": libraries,
        "materials": all_materials,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    out.write_text(payload, encoding="utf-8")
    if verbose:
        print(f"\nWrote {out} ({out.stat().st_size / 1024 / 1024:.2f} MiB, "
              f"{len(all_materials)} materials from {len(libraries)} libraries)")
        top = sorted(libraries, key=lambda lib: lib["count"], reverse=True)
        for lib in top:
            print(f"  {lib['label']:28s} {lib['count']:5d}  ({lib['file']})")
        with_props = sum(1 for m in all_materials if m.get("properties"))
        print(f"  materials with a Basic (def) property group: {with_props}")
        property_count = sum(len(m.get("properties") or {}) for m in all_materials)
        print(f"  total Basic property entries: {property_count}")
    return catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR,
                        help=f"COMSOL data directory (default: {DEFAULT_DATA_DIR})")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help=f"output JSON path (default: {DEFAULT_OUT})")
    parser.add_argument("--max-value-chars", type=int, default=MAX_VALUE_CHARS,
                        help="truncate long property expressions to this many characters")
    parser.add_argument("--list-libraries", action="store_true",
                        help="only list discovered library files and exit")
    args = parser.parse_args(argv)
    if args.list_libraries:
        for path in discover_library_files(args.data_dir):
            print(f"{path.name:34s} {path.stat().st_size / 1024:9.0f} KiB")
        return 0
    if not args.data_dir.exists():
        raise SystemExit(f"COMSOL data directory not found: {args.data_dir}")
    build(args.data_dir, args.out, max_chars=args.max_value_chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
