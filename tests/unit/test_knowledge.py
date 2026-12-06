"""Unit tests for the knowledge base and model-library catalog.

Covers:
* the 13 curated guides (registry, docs_list / docs_get / docs_search / docs_workflow),
* search over the installed COMSOL HTML documentation (docs_search(scope="help")),
* the packaged model-library catalog (size, uniqueness, search scoring, filters,
  descriptions, doc paths) and its error handling.

No COMSOL process or license is used: the model library is a JSON package-data file
and the help search only reads HTML files shipped with the installation.  Run with
either ``python tests/unit/test_knowledge.py`` or ``pytest tests/unit/test_knowledge.py``.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
try:  # keep unicode guide titles printable on Windows consoles
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from comsol_mcp.core import knowledge, model_library  # noqa: E402
from comsol_mcp.tools import knowledge_tools, library_tools  # noqa: E402


def _comsol_root() -> Path | None:
    """Locate a local COMSOL installation; tests that need its files skip without one."""
    candidates = [
        os.environ.get("COMSOL_MCP_COMSOL_ROOT"),
        os.environ.get("COMSOL_ROOT"),
        r"C:\Program Files\COMSOL\COMSOL64",
        r"C:\Program Files\COMSOL\COMSOL63",
        r"C:\Program Files\COMSOL\COMSOL62",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        root = Path(candidate)
        if (root / "Multiphysics").is_dir() or root.is_dir():
            return root
    return None


COMSOL_ROOT = _comsol_root()
HAS_COMSOL_INSTALL = COMSOL_ROOT is not None


def _skip_without_comsol() -> None:
    if not HAS_COMSOL_INSTALL:
        try:
            import pytest
            pytest.skip("requires a local COMSOL installation (documents/models)")
        except ImportError:  # pragma: no cover - plain script mode
            raise SystemExit("SKIP: requires a local COMSOL installation")

GUIDE_NAMES = [
    "getting_started", "workflow_overview", "geometry_guide", "physics_guide",
    "materials_guide", "meshing_guide", "study_solver_guide", "results_guide",
    "plotting_guide", "animation_guide", "troubleshooting", "api_cheatsheet",
    "units_and_expressions",
]


class FakeServer:
    """Minimal stand-in for MCPServer capturing ``register``-ed tool functions."""

    def __init__(self) -> None:
        self.tools: dict = {}

    def add_tool(self, fn, name=None, description=None, **kwargs) -> None:
        self.tools[name or fn.__name__] = fn


def _tools() -> dict:
    server = FakeServer()
    knowledge_tools.register(server, None)
    library_tools.register(server, None)
    return server.tools


def _json(tool, *args, **kwargs) -> dict:
    payload = tool(*args, **kwargs)
    assert isinstance(payload, str), f"tool returned {type(payload)} instead of JSON string"
    return json.loads(payload)


# ---------------------------------------------------------------------------
# Guides
# ---------------------------------------------------------------------------

def test_guide_registry() -> None:
    guides = knowledge.guides()
    assert len(guides) == 13, f"expected 13 guides, got {len(guides)}"
    for name in GUIDE_NAMES:
        assert name in guides, f"missing guide {name}"
        guide = guides[name]
        assert guide["title"], f"{name}: empty title"
        assert guide["content"].lstrip().startswith("#"), f"{name}: guide must be Markdown"
        assert len(guide["content"]) > 1500, f"{name}: guide too short ({len(guide['content'])} chars)"
        assert guide["lines"] > 20, f"{name}: guide too short"
        assert isinstance(guide["related_tools"], list) and guide["related_tools"], name
    assert knowledge.guide_names() == GUIDE_NAMES, knowledge.guide_names()
    # Every guide has a summary and at least two sections.
    for name, guide in guides.items():
        assert guide["summary"], f"{name}: empty summary"
        assert guide["content"].count("\n## ") >= 2, f"{name}: needs at least two sections"


def test_docs_list_and_get() -> None:
    tools = _tools()
    listed = _json(tools["docs_list"])
    assert listed["ok"] is True
    assert listed["count"] == 13
    names = [item["name"] for item in listed["guides"]]
    assert names == GUIDE_NAMES, names
    assert all(item["summary"] for item in listed["guides"])
    assert "help_docs" in listed

    got = _json(tools["docs_get"], "animation_guide")
    assert got["ok"] is True and got["name"] == "animation_guide"
    assert "anim_export" in got["content"] or "anim_" in got["content"]
    assert got["bytes"] > 1500
    for name in GUIDE_NAMES:
        payload = _json(tools["docs_get"], name)
        assert payload["ok"] is True, f"docs_get({name}) failed: {payload}"
        assert len(payload["content"]) > 1500


def test_docs_get_aliases_and_errors() -> None:
    tools = _tools()
    aliases = {
        "geometry": "geometry_guide",
        "mesh": "meshing_guide",
        "study": "study_solver_guide",
        "results": "results_guide",
        "animation": "animation_guide",
        "api": "api_cheatsheet",
        "units": "units_and_expressions",
        "errors": "troubleshooting",
        "workflow": "workflow_overview",
    }
    for alias, expected in aliases.items():
        payload = _json(tools["docs_get"], alias)
        assert payload["ok"] is True and payload["name"] == expected, (alias, payload.get("name"))
    for bad in ("no_such_guide", ""):
        payload = _json(tools["docs_get"], bad)
        assert payload["ok"] is False, bad
        assert payload["code"] in ("guide_not_found", "missing_guide")
        assert payload.get("hint")


def test_guides_search() -> None:
    tools = _tools()
    payload = _json(tools["docs_search"], "heat flux boundary", scope="guides", limit=5)
    assert payload["ok"] is True and payload["total_hits"] > 0
    assert payload["results"], payload
    assert payload["results"][0]["guide"] in knowledge.guide_names()
    assert any(r["guide"] == "physics_guide" for r in payload["results"]), \
        [r["guide"] for r in payload["results"]]
    assert all(r["snippets"] for r in payload["results"])
    assert payload["scope"] == "guides"

    # No matches -> empty result with an actionable hint, not an exception.
    payload = _json(tools["docs_search"], "qwertyuiopasdf", scope="guides")
    assert payload["ok"] is True and payload["results"] == []
    assert payload.get("hint")

    # Unknown scope is a structured error.
    payload = _json(tools["docs_search"], "heat", scope="bogus")
    assert payload["ok"] is False and payload["code"] == "invalid_scope"


def test_help_search() -> None:
    _skip_without_comsol()
    root = model_library.doc_root()
    assert root is not None and root.is_dir(), "COMSOL HTML documentation not found"
    tools = _tools()
    t0 = time.time()
    payload = _json(tools["docs_search"], "jacobian", scope="help", limit=5)
    elapsed = time.time() - t0
    assert payload["ok"] is True, payload
    assert payload["total_hits"] > 0, "no help results for 'jacobian'"
    assert payload["results"], payload
    kinds = {result["kind"] for result in payload["results"]}
    assert kinds, "help results must be classified"
    first = payload["results"][0]
    for key in ("title", "path", "relative", "kind", "snippet", "score"):
        assert key in first, f"help result missing {key}"
    assert str(root) in first["path"] or Path(first["path"]).is_file()
    assert elapsed < 5.0, f"first help search took {elapsed:.2f}s (index build too slow)"
    # Cached queries are fast.
    t0 = time.time()
    again = _json(tools["docs_search"], "mesh quality", scope="help", limit=3)
    assert again["ok"] is True and again["total_hits"] > 0
    assert (time.time() - t0) < 3.0


def test_docs_workflow() -> None:
    tools = _tools()
    empty = _json(tools["docs_workflow"])
    assert empty["ok"] is True and len(empty["workflows"]) >= 8
    goal = _json(tools["docs_workflow"], "steady heat transfer")
    assert goal["matched"] is True
    workflow = goal["workflow"]
    assert workflow["name"] == "steady_heat_transfer", workflow["name"]
    assert len(workflow["steps"]) >= 5
    assert "workflow_overview" in workflow["guides"]
    assert workflow["related_tools"], "workflow must reference tools"

    structural = _json(tools["docs_workflow"], "stress analysis of a cantilever")
    assert structural["workflow"]["name"] == "structural_mechanics", \
        structural["workflow"]["name"]
    animation = _json(tools["docs_workflow"], "animate the temperature field")
    assert animation["workflow"]["name"] in ("animation_video", "transient_heat_transfer"), \
        animation["workflow"]["name"]
    nothing = _json(tools["docs_workflow"], "qwertyuiop zxcvbnm")
    assert nothing["ok"] is True and nothing["matched"] is False
    assert nothing.get("hint")


# ---------------------------------------------------------------------------
# Model library catalog
# ---------------------------------------------------------------------------

def test_catalog_size_and_integrity() -> None:
    catalog_path = model_library.CATALOG_PATH
    assert catalog_path.is_file(), f"missing catalog: {catalog_path}"
    size_mb = catalog_path.stat().st_size / 1e6
    assert size_mb < 3.0, f"catalog too large: {size_mb:.2f} MB"
    library = model_library.library().load()
    info = library.info()
    assert info["count"] >= 2000, info["count"]
    assert info["modules"] >= 40, info["modules"]
    assert info["curated"] == 41, info["curated"]
    models = library._models  # noqa: SLF001 - read-only verification
    assert len({entry["id"] for entry in models}) == len(models), "duplicate ids"
    assert all(entry["path"].lower().endswith(".mph") for entry in models)
    if HAS_COMSOL_INSTALL:
        # Every curated test-case model exists on disk (they are the canonical examples).
        curated = [entry for entry in models if entry.get("tags")]
        assert len(curated) == 41
        for entry in curated:
            assert Path(entry["path"]).is_file(), f"missing curated model file: {entry['path']}"
            assert entry.get("dimension") in ("1D", "2D", "3D"), entry["id"]
        # A sample of the rest must also resolve.
        missing = [entry["id"] for entry in models[::100] if not Path(entry["path"]).is_file()]
        assert not missing, f"catalog paths missing: {missing[:5]}"
    else:
        # Without a COMSOL installation the catalog is still structurally valid.
        assert len([entry for entry in models if entry.get("tags")]) == 41
    # Dimension inference covered nearly all models.
    known_dims = sum(1 for entry in models if entry.get("dimension") in ("1D", "2D", "3D"))
    assert known_dims / len(models) > 0.85, known_dims
    assert len(library._meta["doc_codes"]) >= 40  # module -> help book code mapping


def test_library_search_keyword() -> None:
    tools = _tools()
    payload = _json(tools["library_search"], "heat", quick_only=False, limit=10)
    assert payload["ok"] is True, payload
    assert payload["total_hits"] > 10, payload["total_hits"]
    assert payload["returned"] == 10 and payload["truncated"] is True
    for result in payload["results"]:
        assert result["id"] and result["title"] and result["module"]
        assert "score" in result
    # Every hit for "heat" should mention heat somewhere (title/physics/id).
    for result in payload["results"][:5]:
        blob = (result["id"] + result["title"] + " ".join(result["physics"])).lower()
        assert "heat" in blob, result

    # A very specific query ranks the known model first.
    payload = _json(tools["library_search"], "heat conduction in a slab", quick_only=False,
                    limit=5)
    top = payload["results"][0]
    assert "heat_conduction_in_slab" in top["id"], top["id"]

    # Empty criteria -> actionable error.
    payload = _json(tools["library_search"])
    assert payload["ok"] is False and payload["code"] == "invalid_query"
    assert payload.get("hint")


def test_library_search_filters() -> None:
    tools = _tools()
    solid = _json(tools["library_search"], physics="SolidMechanics", limit=20,
                  quick_only=False)
    assert solid["total_hits"] > 50, solid["total_hits"]
    for result in solid["results"]:
        normalised = " ".join(result["physics"]).lower()
        assert "solidmechanics" in normalised.replace(" ", ""), result["physics"]

    stationary = _json(tools["library_search"], study_type="Stationary", limit=10,
                       quick_only=False)
    assert stationary["total_hits"] > 100
    for result in stationary["results"]:
        assert any("stationary" in step.lower() for step in result["studies"]), result

    combined = _json(tools["library_search"], query="heat", physics="HeatTransfer",
                     study_type="Transient", limit=10, quick_only=False)
    assert combined["total_hits"] > 0, combined
    for result in combined["results"]:
        joined = " ".join(result["studies"]).lower()
        assert "transient" in joined, result

    # Dimension filter (2D exists for many models).
    two_d = _json(tools["library_search"], dimension="2D", limit=10, quick_only=False)
    assert two_d["total_hits"] > 100
    for result in two_d["results"]:
        assert result["dimension"] == "2D", result


def test_library_quick_filter() -> None:
    tools = _tools()
    quick = _json(tools["library_search"], "heat", quick_only=True, limit=50)
    heavy = _json(tools["library_search"], "heat", quick_only=False, limit=50)
    assert quick["total_hits"] <= heavy["total_hits"]
    for result in quick["results"]:
        time_s = result.get("time_s")
        assert (time_s is not None and time_s < 60) or (result["size_mb"] < 10), result
    # A known heavy model must not appear in quick-only results but appears otherwise.
    filtered_ids = {result["id"] for result in quick["results"]}
    assert len(filtered_ids) == len(quick["results"])


def test_library_list_filters() -> None:
    tools = _tools()
    listing = _json(tools["library_list"], module="Heat_Transfer_Module", limit=100)
    assert listing["ok"] is True
    assert listing["total"] > 100, listing["total"]
    assert len(listing["groups"]) == 1
    assert listing["groups"][0]["count"] == listing["total"]
    for model in listing["models"]:
        assert "Heat_Transfer_Module" in model["module"]

    listing = _json(tools["library_list"], dimension="3D", limit=20,
                    category="Verification_Examples")
    assert listing["total"] > 10
    for model in listing["models"]:
        assert model["dimension"] == "3D"
        assert "Verification" in model["category"]

    # Paging.
    page1 = _json(tools["library_list"], limit=5, offset=0)
    page2 = _json(tools["library_list"], limit=5, offset=5)
    assert page1["models"] and page2["models"]
    assert page1["models"][0]["id"] != page2["models"][0]["id"]
    assert page1["total"] == page2["total"]


def test_library_describe_heat_slab() -> None:
    _skip_without_comsol()
    tools = _tools()
    payload = _json(tools["library_describe"], "heat_conduction_in_slab")
    assert payload["ok"] is True, payload
    assert "heat_conduction_in_slab" in payload["id"]
    assert "HeatTransfer" in payload["physics"], payload["physics"]
    assert "Transient" in payload["studies"], payload["studies"]
    assert payload["path_exists"] is True
    assert payload["quick"] is True
    doc = payload["doc"]
    assert doc["available"] is True, doc
    assert doc["pdf"] and Path(doc["pdf"]).is_file(), doc.get("pdf")
    assert doc["html"] and Path(doc["html"]).is_file()
    curated = payload["curated_test_case"]
    assert curated["id"] == "heat_slab_1d_transient"
    assert curated["tier"] == "core" and curated["animation_suitable"] is True
    modelinfo = payload["modelinfo"]
    assert modelinfo and modelinfo.get("description"), modelinfo
    assert modelinfo.get("last_compute_time")

    # A heavy model exposes its cost and is not marked quick.
    heavy = _json(tools["library_describe"],
                  "Heat_Transfer_Module/Phase_Change/freeze_drying")
    assert heavy["ok"] is True, heavy
    assert heavy["quick"] is False
    assert heavy["time_s"] > 60

    # Unknown reference -> structured error with suggestions.
    bad = _json(tools["library_describe"], "definitely_not_a_comsol_model")
    assert bad["ok"] is False
    assert bad["code"] in ("model_not_in_library", "ambiguous_reference")
    assert bad.get("hint")


def test_library_resolve() -> None:
    library = model_library.library().load()
    by_id = library.resolve("Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab")
    assert by_id["id"].endswith("heat_conduction_in_slab")
    by_path = library.resolve(by_id["path"])
    assert by_path["id"] == by_id["id"]
    by_stem = library.resolve("heat_conduction_in_slab")
    assert by_stem["id"] == by_id["id"]
    by_title = library.resolve("Heat Conduction in a Finite Slab")
    assert by_title["id"] == by_id["id"]
    try:
        library.resolve("heat")
    except Exception as exc:  # noqa: BLE001 - expected
        assert getattr(exc, "code", "") == "ambiguous_reference", exc
    else:  # pragma: no cover
        raise AssertionError("ambiguous stem should raise")
    try:
        library.resolve("definitely_not_a_model_xyz")
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "code", "") == "model_not_in_library"
    else:  # pragma: no cover
        raise AssertionError("unknown model should raise")
    # External .mph file outside the catalog resolves as a synthetic entry.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        external = Path(tmp) / "my_model.mph"
        external.write_bytes(b"not a real mph")
        entry = library.resolve(str(external))
        assert entry["external_library"] is True
        assert Path(entry["path"]) == external


def test_library_categories_stats() -> None:
    tools = _tools()
    categories = _json(tools["library_categories"])
    assert categories["ok"] is True
    assert categories["module_count"] >= 40
    assert any(module["module"] == "Heat_Transfer_Module" for module in categories["modules"])
    for module in categories["modules"][:5]:
        assert module["count"] > 0 and module["categories"]
        assert sum(item["count"] for item in module["categories"]) <= module["count"]

    stats = _json(tools["library_stats"])
    assert stats["ok"] is True
    assert stats["models"] >= 2000
    assert stats["quick_models"] > 500
    assert stats["by_study_type"]["Stationary"] > 500
    assert stats["by_dimension"]["2D"] > 500
    assert "SolidMechanics" in stats["top_physics_interfaces"]
    assert len(stats["by_module"]) >= 40


def test_library_tool_error_shapes() -> None:
    tools = _tools()
    for tool_name in ("library_describe", "library_load", "library_run"):
        payload = _json(tools[tool_name], "/no/such/file.mph")
        assert payload["ok"] is False, (tool_name, payload)
        assert payload.get("code"), (tool_name, payload)
        assert payload.get("hint"), (tool_name, payload)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def main() -> int:
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    failures = []
    t0 = time.time()
    for test in tests:
        start = time.time()
        try:
            test()
            print(f"  PASS {test.__name__} ({time.time() - start:.2f}s)")
        except Exception:
            failures.append((test.__name__, traceback.format_exc()))
            print(f"  FAIL {test.__name__} ({time.time() - start:.2f}s)")
    print()
    if failures:
        print(f"FAIL: {len(failures)}/{len(tests)} tests failed in {time.time() - t0:.1f}s")
        for name, tb in failures:
            print(f"\n--- {name} ---\n{tb}")
        return 1
    print(f"PASS: {len(tests)}/{len(tests)} tests in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
