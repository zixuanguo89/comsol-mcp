"""Build the compact COMSOL application-library index shipped with the MCP server.

Reads ``research/_model_catalog2.jsonl`` (2,081 installed application-library
models, produced by the read-only inventory scan) plus the 41 curated cases in
``research/test_cases.json``, enriches each model with a geometry dimension
inferred from its own ``dmodel.xml`` (read directly out of the ``.mph`` ZIP
container -- no COMSOL process or license is used) and with model-documentation
paths, then writes ``src/comsol_mcp/catalogs/model_library.json``.

Run from the repository root::

    python scripts/build_model_library_index.py              # regenerate
    python scripts/build_model_library_index.py --check      # verify only

The output is deliberately compact (< 3 MB) and machine-readable; all search
tokens are derived at load time by ``comsol_mcp.core.model_library``.

No file under the COMSOL installation is modified: the ``.mph`` containers are
only opened read-only with :mod:`zipfile`.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "src" / "comsol_mcp" / "catalogs" / "model_library.json"
RESEARCH_DIR = ROOT / "research"
MAX_JSON_BYTES = 3 * 1024 * 1024

# Geometry features that imply a spatial dimension (COMSOL 6.4 type strings).
_GEOM3 = frozenset({
    "Block", "Cylinder", "Sphere", "Cone", "Torus", "Helix", "Pyramid", "Prism",
    "Polyhedron", "Tetrahedron", "Ball", "Hexahedron", "Blocks", "CylinderShell",
    "ConeShell", "TorusShell", "Ellipsoid", "QuadricSurface", "CylinderPart",
    "BoundedSurface", "MeshBasedGeom", "NurbsSurface", "InterpolationSurface",
    "ECAD", "Film", "MeshPart", "Import3D", "ImportMesh3D",
})
_GEOM2 = frozenset({
    "Rectangle", "Circle", "Square", "Ellipse", "Polygon", "Disk", "BezierPolygon",
    "RoundedRectangle", "Point", "Import2D", "ParametricCurve", "ParCurve2D",
    "Sector", "Mirror2D", "CancelFace2D",
})
_GEOM1 = frozenset({"Interval", "Import1D"})

_GEOM_RE = re.compile(r'<GeomFeature op="([^"]+)"')
_SPACE_RE = re.compile(r'<spaceDim T="5">(\d+)</spaceDim>')
_TIME_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(ms|s|min|h)?", re.I)
_SAFE_TAG_RE = re.compile(r"[^a-z0-9]+")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _load_jsonl(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def parse_seconds(text: str | None) -> float | None:
    """Parse COMSOL time strings ("13.142 s", "2 min", "800 ms") to seconds."""
    if not text:
        return None
    match = _TIME_RE.search(str(text))
    if not match:
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "s").lower()
    return round(value * {"ms": 0.001, "s": 1.0, "min": 60.0, "h": 3600.0}[unit], 3)


def model_stem(relpath: str) -> str:
    return Path(relpath).stem


def model_id(relpath: str) -> str:
    """Stable id: the applications-relative path without the .mph extension."""
    return relpath.replace("\\", "/")[:-4] if relpath.lower().endswith(".mph") else relpath.replace("\\", "/")


def _sibling_data(applications_root: Path, relpath: str) -> bool:
    """True when the model has a standalone companion <stem>.mphbin next to it."""
    target = applications_root / relpath
    return target.with_suffix(".mphbin").exists()


def infer_dimension(mph_path: Path, fallback: str | None = None) -> str | None:
    """Infer 1D/2D/3D from the geometry features serialized in ``dmodel.xml``.

    Falls back to the ``<spaceDim>`` element and finally to the catalog's
    ``mainPartSDim`` value.  Returns ``"1D"``, ``"2D"``, ``"3D"`` or ``None``.
    """
    try:
        with zipfile.ZipFile(mph_path) as archive:
            names = archive.namelist()
            if "dmodel.xml" not in names:
                return _dim_from_main_part(fallback)
            xml = archive.read("dmodel.xml").decode("utf-8", "replace")
    except Exception:
        return _dim_from_main_part(fallback)
    ops = set(_GEOM_RE.findall(xml))
    if ops & _GEOM3:
        return "3D"
    if ops & _GEOM2:
        return "2D"
    if ops & _GEOM1:
        return "1D"
    match = _SPACE_RE.search(xml)
    if match:
        dim = match.group(1)
        if dim in ("1", "2", "3"):
            return f"{dim}D"
    return _dim_from_main_part(fallback)


def _dim_from_main_part(value: str | None) -> str | None:
    if value in (None, "", "None"):
        return None
    return {"1": "1D", "2": "2D", "3": "3D"}.get(str(value).strip())


def _title_from_stem(stem: str) -> str:
    return stem.replace("_", " ").strip().title()


# ---------------------------------------------------------------------------
# Documentation index (model PDF/HTML pages under doc/help)
# ---------------------------------------------------------------------------

def _doc_root(install_root: Path) -> Path | None:
    candidate = install_root / "doc" / "help" / "wtpwebapps" / "ROOT" / "doc"
    return candidate if candidate.is_dir() else None


def build_doc_map(doc_root: Path) -> dict[str, list[str]]:
    """Return {model_stem: [help_book_codes]} from the help documentation tree.

    Help trees store one directory per documented model:
    ``com.comsol.help.models.<code>.<stem>`` where ``<code>`` is the short
    COMSOL book code (e.g. ``heat``) and ``<stem>`` the model file stem.
    """
    prefix = "com.comsol.help.models."
    stem_to_codes: dict[str, list[str]] = {}
    for name in os.listdir(doc_root):
        if not name.startswith(prefix):
            continue
        rest = name[len(prefix):]
        if "." not in rest:
            continue  # grouping directory such as com.comsol.help.models.heat
        code, stem = rest.split(".", 1)
        stem_to_codes.setdefault(stem, []).append(code)
    return stem_to_codes


def derive_module_codes(records: list[dict], stem_to_codes: dict[str, list[str]]) -> dict[str, str]:
    """Majority-vote the help book code for each module folder."""
    votes: dict[str, dict[str, int]] = {}
    for record in records:
        module = record["module"]
        stem = model_stem(record["relpath"])
        for code in stem_to_codes.get(stem, ()):
            votes.setdefault(module, {}).setdefault(code, 0)
            votes[module][code] += 1
    mapping: dict[str, str] = {}
    for module, counter in votes.items():
        mapping[module] = max(counter.items(), key=lambda kv: kv[1])[0]
    return mapping


def resolve_doc(module: str, stem: str, module_codes: dict[str, str],
                stem_to_codes: dict[str, list[str]], doc_root: Path | None) -> dict | None:
    """Resolve the model doc directory/PDF/HTML path (absolute)."""
    if doc_root is None:
        return None
    code = module_codes.get(module)
    candidates: list[tuple[str, str]] = []
    if code:
        candidates.append((code, stem))
    for alt in stem_to_codes.get(stem, ()):
        if not code or alt != code:
            candidates.append((alt, stem))
    for code_candidate, stem_candidate in candidates:
        dir_name = f"com.comsol.help.models.{code_candidate}.{stem_candidate}"
        directory = doc_root / dir_name
        if not directory.is_dir():
            continue
        pdf = directory / f"models.{code_candidate}.{stem_candidate}.pdf"
        page = directory / f"{stem_candidate}.html"
        return {
            "dir": str(directory),
            "pdf": str(pdf) if pdf.is_file() else None,
            "html": str(page) if page.is_file() else None,
            "code": code_candidate,
        }
    return None


# ---------------------------------------------------------------------------
# Catalog assembly
# ---------------------------------------------------------------------------

def build_catalog(research_dir: Path = RESEARCH_DIR) -> tuple[dict, dict]:
    """Return (catalog dict, stats dict)."""
    t0 = time.time()
    source = research_dir / "_model_catalog2.jsonl"
    curated_file = research_dir / "test_cases.json"
    if not source.exists():
        raise SystemExit(f"missing catalog source: {source}")
    records = _load_jsonl(source)
    curated = {}
    if curated_file.exists():
        payload = json.loads(curated_file.read_text(encoding="utf-8"))
        for case in payload.get("test_cases", []):
            curated[os.path.normcase(case["path"]).replace("\\", "/")] = case

    first_path = Path(records[0]["path"])
    # path = <install>/applications/<module>/<subdir>/<file>.mph
    applications_root = Path(*first_path.parts[: len(first_path.parts) - len(Path(records[0]["relpath"]).parts)])
    install_root = applications_root.parent
    doc_root = _doc_root(install_root)
    stem_to_codes = build_doc_map(doc_root) if doc_root else {}
    module_codes = derive_module_codes(records, stem_to_codes)
    print(f"modules: {len(module_codes)}  doc model dirs: {sum(len(v) for v in stem_to_codes.values())}"
          f"  doc root: {doc_root}")

    models: list[dict] = []
    curated_details: dict[str, dict] = {}
    doc_resolved = 0
    ext_data = 0
    dim_counts: dict[str, int] = {"1D": 0, "2D": 0, "3D": 0, "unknown": 0}
    study_counts: dict[str, int] = {}
    module_counts: dict[str, int] = {}
    physics_counts: dict[str, int] = {}

    for index, record in enumerate(records, start=1):
        relpath = record["relpath"]
        stem = model_stem(relpath)
        mph_path = Path(record["path"])
        dimension = infer_dimension(mph_path, record.get("mainPartSDim"))
        dim_counts[dimension or "unknown"] += 1
        physics = sorted({entry["op"] for entry in (record.get("physics") or []) if entry.get("op")})
        studies = sorted({entry["op"] for entry in (record.get("studySteps") or []) if entry.get("op")})
        for op in physics:
            physics_counts[op] = physics_counts.get(op, 0) + 1
        for op in studies:
            study_counts[op] = study_counts.get(op, 0) + 1
        module_counts[record["module"]] = module_counts.get(record["module"], 0) + 1

        flags = [name for name, enabled in (record.get("flags") or {}).items() if enabled]
        model_id_value = model_id(relpath)
        entry: dict = {
            "id": model_id_value,
            "title": html.unescape(record.get("title") or "") or _title_from_stem(stem),
            "path": str(mph_path),
            "module": record["module"],
            "category": record.get("subdir") or "",
            "dimension": dimension,
            "physics": physics[:16],
            "studies": studies[:16],
            "size_mb": round(record.get("size", 0) / 1e6, 2),
        }
        seconds = parse_seconds(record.get("lastComputationTime"))
        if seconds is not None:
            entry["time_s"] = seconds
        expected = parse_seconds(record.get("expectedComputationTime"))
        if expected is not None:
            entry["expected_s"] = expected
        if flags:
            entry["flags"] = flags
        if record.get("hasMphbin"):
            entry["embedded"] = True
        if _sibling_data(applications_root, relpath):
            entry["ext_data"] = True
            ext_data += 1

        doc = resolve_doc(record["module"], stem, module_codes, stem_to_codes, doc_root)
        if doc:
            doc_resolved += 1
            entry["doc_code"] = doc["code"]

        case = curated.get(os.path.normcase(record["path"]).replace("\\", "/"))
        if case:
            tags = ["curated"]
            if case.get("tier"):
                tags.append(str(case["tier"]))
            if case.get("animation_suitable"):
                tags.append("animation")
            entry["tags"] = tags
            curated_details[model_id_value] = {
                "id": case.get("id"),
                "category": case.get("category"),
                "study_type": case.get("study_type"),
                "tier": case.get("tier"),
                "animation_suitable": bool(case.get("animation_suitable")),
                "animation_notes": case.get("animation_notes"),
                "expected_quantities": case.get("expected_quantities") or [],
                "physics_labels": case.get("physics") or [],
                "license_products": case.get("license_products") or "",
                "parametric_parameters": case.get("parametric_parameters") or [],
                "last_computation_time_s": case.get("last_computation_time_s"),
                "mph_size_mb": case.get("mph_size_mb"),
                "notes": case.get("notes"),
            }
        models.append(entry)
        if index % 250 == 0:
            print(f"  enriched {index}/{len(records)} models ...")
            sys.stdout.flush()

    models.sort(key=lambda item: (item["module"], item["category"], item["title"]))
    quick = sum(
        1 for entry in models
        if (entry.get("time_s") is not None and entry["time_s"] < 60)
        or (entry.get("time_s") is None and entry.get("size_mb", 0) < 10)
    )
    catalog = {
        "version": 1,
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "generator": "scripts/build_model_library_index.py",
        "comsol_version": (records[0].get("comsolVersion") or ""),
        "install_root": str(install_root),
        "applications_root": str(applications_root),
        "doc_root": str(doc_root) if doc_root else None,
        "doc_codes": dict(sorted(module_codes.items())),
        "counts": {
            "models": len(models),
            "modules": len(module_counts),
            "curated": len(curated_details),
            "with_doc": doc_resolved,
            "with_external_data": ext_data,
            "quick": quick,
            "by_dimension": dim_counts,
        },
        "modules": dict(sorted(module_counts.items())),
        "curated": dict(sorted(curated_details.items())),
        "models": models,
    }
    stats = {
        "models": len(models),
        "modules": len(module_counts),
        "doc_resolved": doc_resolved,
        "external_data": ext_data,
        "dimensions": dim_counts,
        "study_top": sorted(study_counts.items(), key=lambda kv: -kv[1]),
        "physics_top": sorted(physics_counts.items(), key=lambda kv: -kv[1]),
        "curated": len(curated_details),
        "elapsed_s": round(time.time() - t0, 2),
    }
    return catalog, stats


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def write_catalog(catalog: dict, target: Path | None = None) -> dict:
    """Write the catalog compactly; return size information."""
    target = Path(target or CATALOG_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Compact form: no indentation, no spaces. ensure_ascii=False keeps unicode
    # titles/descriptions smaller than escaped form.
    payload = json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    target.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()[:16]
    return {"path": str(target), "bytes": len(payload), "sha256_16": digest,
            "size_mb": round(len(payload) / 1e6, 3)}


def verify_catalog(target: Path | None = None) -> dict:
    """Validate the generated catalog without COMSOL."""
    target = Path(target or CATALOG_PATH)
    if not target.is_file():
        return {"ok": False, "error": f"missing catalog: {target}"}
    size = target.stat().st_size
    data = json.loads(target.read_text(encoding="utf-8"))
    models = data.get("models") or []
    checks = {
        "version": data.get("version") == 1,
        "under_3mb": size <= MAX_JSON_BYTES,
        "models_ge_2000": len(models) >= 2000,
        "has_modules": bool(data.get("modules")),
        "curated_ge_40": len(data.get("curated") or {}) >= 40,
        "doc_codes": bool(data.get("doc_codes")),
        "ids_unique": len({m["id"] for m in models}) == len(models),
        "paths_exist": sum(1 for m in models if Path(m["path"]).is_file()),
        "with_doc": sum(1 for m in models if m.get("doc_code")),
    }
    ok = all(
        checks[key] is True or (isinstance(checks[key], int) and checks[key] > 0)
        for key in ("version", "under_3mb", "models_ge_2000", "has_modules",
                    "curated_ge_40", "doc_codes", "ids_unique")
    ) and checks["paths_exist"] >= len(models) - 5
    return {"ok": bool(ok), "path": str(target), "size_mb": round(size / 1e6, 3),
            "checks": checks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None, help="output path (default: package catalog)")
    parser.add_argument("--research", default=str(RESEARCH_DIR), help="research directory")
    parser.add_argument("--check", action="store_true", help="verify an existing catalog")
    parser.add_argument("--stats", action="store_true", help="print stats for an existing catalog")
    args = parser.parse_args(argv)
    target = Path(args.out) if args.out else CATALOG_PATH
    if args.check:
        print(json.dumps(verify_catalog(target), indent=2, ensure_ascii=False))
        return 0
    if args.stats:
        data = json.loads(Path(target).read_text(encoding="utf-8"))
        print(json.dumps({"counts": data.get("counts"), "modules": data.get("modules"),
                          "doc_codes": data.get("doc_codes")}, indent=2, ensure_ascii=False))
        return 0
    catalog, stats = build_catalog(Path(args.research))
    info = write_catalog(catalog, target)
    print(json.dumps({"stats": {k: v for k, v in stats.items()
                                if k not in ("study_top", "physics_top")},
                      "written": info}, indent=2, ensure_ascii=False))
    if info["size_mb"] > 3:
        print(f"WARNING: catalog is {info['size_mb']} MB (> 3 MB target)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
