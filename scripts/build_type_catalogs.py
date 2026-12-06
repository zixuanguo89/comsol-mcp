"""Regenerate the shipped COMSOL type catalogs from the local installation.

COMSOL ships "completion" XML databases under
``<install>/data/completion/`` that enumerate every valid node type for the GUI
auto-completion. Their element names are exactly the API type strings accepted
by ``create(tag, type, ...)``. We parse them into compact JSON catalogs consumed
by ``comsol_mcp/catalog.py``.

Usage:
    python scripts/build_type_catalogs.py [--comsol-root "C:/Program Files/COMSOL/COMSOL64"]

Outputs (into src/comsol_mcp/catalogs/):
    physics_catalog.json   interfaces per dimension + global feature registry
    geom_catalog.json      geometry features per dimension
    mesh_catalog.json      mesh features per dimension
    study_catalog.json     study step / study feature types
    plot_catalog.json      plot group types
    numerical_catalog.json derived-value types
    dataset_catalog.json   dataset types
    export_catalog.json    export types
    func_catalog.json      function types
    sol_catalog.json       solver feature types
    common_catalog.json    common feature types
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def find_completion_dir(root: str | None) -> Path:
    candidates = []
    if root:
        candidates.append(Path(root))
    env = os.environ.get("COMSOL_MCP_COMSOL_ROOT") or os.environ.get("COMSOL_ROOT")
    if env:
        candidates.append(Path(env))
    candidates += [
        Path(r"C:\Program Files\COMSOL\COMSOL64"),
        Path(r"C:\Program Files\COMSOL\COMSOL63"),
        Path(r"C:\Program Files\COMSOL\COMSOL62"),
    ]
    for candidate in candidates:
        for sub in ("Multiphysics/data/completion", "data/completion"):
            path = candidate / sub
            if path.exists():
                return path
    raise SystemExit("Could not locate COMSOL data/completion; pass --comsol-root.")


def unique(items: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for item in items:
        key = item.get("type")
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def extract_physics(base: Path) -> dict:
    root = ET.parse(base / "physics.xml").getroot()
    physics = root.find("model.physics")
    features: dict[str, dict] = {}
    feats_el = physics.find("Features")
    if feats_el is not None:
        for el in list(feats_el):
            name = el.attrib.get("name")
            if name:
                features[el.tag] = {
                    "name": name, "id": el.attrib.get("id"),
                    "descr": el.attrib.get("descr"), "topic": el.attrib.get("topic"),
                }
    interfaces: dict[str, list[dict]] = {}
    intf_el = physics.find("Physics")
    for dim_el in list(intf_el):
        items: list[dict] = []
        for el in list(dim_el):
            if el.tag == "ModelEntityImage":
                continue
            lic = el.find("LicenseRequirements/LicenseRequirement")
            hashes = el.attrib.get("features", "").split()
            allowed = [features[h]["name"] for h in hashes if h in features]
            items.append({
                "type": el.tag,
                "id": el.attrib.get("id"),
                "descr": el.attrib.get("descr"),
                "topic": el.attrib.get("topic"),
                "license": lic.attrib.get("products") if lic is not None else None,
                "features": allowed,
            })
        interfaces[dim_el.tag] = items
    return {
        "interfaces": interfaces,
        "features": [{"hash": h, **v} for h, v in features.items()],
    }


def extract_geom(base: Path) -> dict:
    root = ET.parse(base / "geom.xml").getroot()
    geom = root.find("model.geom")
    result: dict[str, list[dict]] = {}
    container = geom.find("Geom")
    for dim_el in list(container):
        types: list[dict] = []
        for gf in dim_el.iter("GeomFeature"):
            for child in list(gf):
                if child.tag in ("ModelEntityImage", "description"):
                    continue
                types.append({"type": child.tag, "id": child.attrib.get("id"),
                              "descr": child.attrib.get("descr")})
        result[dim_el.tag] = unique(types)
    return result


def extract_mesh(base: Path) -> dict:
    root = ET.parse(base / "mesh.xml").getroot()
    mesh = root.find("model.mesh")
    result: dict[str, list[dict]] = {}
    container = mesh.find("Mesh")
    for dim_el in list(container):
        types: list[dict] = []
        for mf in dim_el.iter("MeshFeature"):
            for child in list(mf):
                if child.tag in ("ModelEntityImage", "description"):
                    continue
                types.append({"type": child.tag, "id": child.attrib.get("id"),
                              "descr": child.attrib.get("descr")})
        result[dim_el.tag] = unique(types)
    return result


def extract_flat(base: Path, filename: str, path: list[str]) -> list[dict]:
    root = ET.parse(base / filename).getroot()
    el = root
    for tag in path:
        el = el.find(tag)
        if el is None:
            return []
    types: list[dict] = []
    for child in list(el):
        if child.tag in ("ModelEntityImage", "Properties", "description"):
            continue
        types.append({"type": child.attrib.get("name") or child.tag,
                      "id": child.attrib.get("id"), "descr": child.attrib.get("descr")})
    return unique(types)


def extract_solver(base: Path) -> list[dict]:
    """All solver feature types, including nested preconditioners/solvers (86 in 6.4)."""
    root = ET.parse(base / "sol.xml").getroot()
    sol = root.find("model.sol")
    types: list[dict] = []

    def walk(el):
        for child in list(el):
            if child.tag in ("Properties", "ModelEntityImage", "description"):
                continue
            if child.tag not in [t["type"] for t in types]:
                types.append({"type": child.tag, "id": child.attrib.get("id"),
                              "descr": child.attrib.get("descr")})
            walk(child)

    for container in sol.iter("SolverFeature"):
        walk(container)
    return types


def extract_plot_groups(base: Path) -> list[dict]:
    """Plot group types (PlotGroup3D/2D/1D/PolarGroup/SmithGroup)."""
    return extract_nested(base, "result.xml", ["model.result"], "ResultFeature")


def extract_plot_features(base: Path) -> list[dict]:
    """Plot features (Surface/Volume/...) and nested attribute features (Color/Deform/...)."""
    root = ET.parse(base / "result.xml").getroot()
    res = root.find("model.result")
    groups = {"PlotGroup3D", "PlotGroup2D", "PlotGroup1D", "PolarGroup", "SmithGroup"}
    features: list[dict] = []

    def add(el, kind):
        if el.tag in ("Properties", "ModelEntityImage", "description"):
            return
        if el.tag not in [f["type"] for f in features]:
            features.append({"type": el.tag, "id": el.attrib.get("id"),
                             "descr": el.attrib.get("descr"), "kind": kind})

    for container in res.iter("ResultFeature"):
        for group in list(container):
            if group.tag not in groups:
                continue
            for feature in list(group):
                if feature.tag in ("Properties", "ModelEntityImage", "description"):
                    continue
                add(feature, "plot")
                for attr in list(feature):
                    add(attr, "attribute")
    return features



def extract_plot_feature_catalog(base: Path) -> list[dict]:
    return extract_plot_features(base)


def extract_nested(base: Path, filename: str, root_path: list[str], nested_tag: str) -> list[dict]:
    root = ET.parse(base / filename).getroot()
    el = root
    for tag in root_path:
        el = el.find(tag)
        if el is None:
            return []
    types: list[dict] = []
    for container in el.iter(nested_tag):
        for child in list(container):
            if child.tag in ("ModelEntityImage", "description"):
                continue
            types.append({"type": child.tag, "id": child.attrib.get("id"),
                          "descr": child.attrib.get("descr")})
    return unique(types)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--comsol-root", default=None)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parents[1] /
                                             "src" / "comsol_mcp" / "catalogs"))
    args = parser.parse_args()
    base = find_completion_dir(args.comsol_root)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    print(f"completion dir: {base}")

    outputs = {
        "physics_catalog.json": extract_physics(base),
        "geom_catalog.json": extract_geom(base),
        "mesh_catalog.json": extract_mesh(base),
        "study_catalog.json": extract_nested(base, "study.xml", ["model.study"], "StudyFeature"),
        "plot_catalog.json": extract_plot_groups(base),
        "plot_feature_catalog.json": extract_plot_feature_catalog(base),
        "numerical_catalog.json": extract_flat(base, "numerical.xml",
                                               ["model.result.numerical", "NumericalFeature"]),
        "dataset_catalog.json": extract_flat(base, "dataset.xml",
                                             ["model.result.dataset", "DatasetFeature"]),
        "export_catalog.json": extract_flat(base, "export.xml",
                                            ["model.result.export", "ExportFeature"]),
        "func_catalog.json": extract_flat(base, "func.xml", ["model.func", "FunctionFeature"]),
        "sol_catalog.json": extract_solver(base),
        "common_catalog.json": extract_flat(base, "common.xml",
                                            ["model.common", "CommonList", "CommonFeature"]),
        "material_catalog.json": extract_flat(base, "material.xml", ["model.material", "Material"]),
    }
    for filename, data in outputs.items():
        path = out / filename
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        if isinstance(data, dict):
            counts = {k: len(v) for k, v in data.items()}
        else:
            counts = len(data)
        print(f"  {filename:26s} {counts}")
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
