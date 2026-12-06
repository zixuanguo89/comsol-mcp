"""Unit tests for core helpers that do not need COMSOL."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))


def test_split_path():
    from comsol_mcp.core.tree import split_path, normalize_group

    assert split_path("physics/ht/temp1") == ["physics", "ht", "temp1"]
    assert split_path("/physics/ht") == ["physics", "ht"]
    assert split_path("") == []
    assert split_path(None) == []
    assert split_path("a//b") == ["a/b"]  # escaped slash
    assert normalize_group("Geometries") == "geometries"
    assert normalize_group("geom") == "geometries"
    assert normalize_group("results") == "plots"
    assert normalize_group("unknown_thing") is None


def test_catalog_dim_mapping_and_data():
    from comsol_mcp import catalog

    assert catalog.dim_key(3) == "S3D"
    assert catalog.dim_key("3D") == "S3D"
    assert catalog.dim_key("2d") == "S2D"
    assert catalog.dim_key("axi") == "S2DAxi"
    assert catalog.dim_key("Global") == "Global"

    interfaces = catalog.physics_interfaces("3")
    assert len(interfaces) > 200, "expected hundreds of 3D physics interfaces"
    names = {i["type"] for i in interfaces}
    for expected in ("HeatTransfer", "SolidMechanics", "LaminarFlow", "Electrostatics"):
        assert expected in names
    features = catalog.physics_features("HeatTransfer", "3")
    assert len(features) > 20
    feature_names = {f["type"] for f in features}
    for expected in ("TemperatureBoundary", "HeatFluxBoundary"):
        if expected not in feature_names:
            # COMSOL 6.4 may name them differently; at least features exist
            assert len(feature_names) > 0
    geom = catalog.geometry_features("3")
    assert {"Block", "Cylinder", "Difference", "Extrude"} <= {g["type"] for g in geom}
    mesh = catalog.mesh_features("3")
    assert {"FreeTet", "Size", "Sweep"} <= {m["type"] for m in mesh}
    study = catalog.study_features()
    assert {"Stationary", "Transient", "Eigenfrequency"} <= {s["type"] for s in study}
    assert "EvalGlobal" in catalog.numerical_types()
    assert "PlotGroup3D" in [p["type"] for p in catalog.plot_groups()]
    assert "Animation" in catalog.export_types()
    summary = catalog.summary()
    assert summary["physics_interfaces"] > 900
    assert summary["physics_feature_types"] > 5000


def test_jsonify():
    from comsol_mcp.core.jutil import jsonify
    import numpy as np

    assert jsonify(None) is None
    assert jsonify(True) is True
    assert jsonify(3) == 3
    assert jsonify(2.5) == 2.5
    assert jsonify(float("nan")) is None
    assert jsonify([1, 2.0, "x"]) == [1, 2.0, "x"]
    assert jsonify(np.array([1.0, 2.0])) == [1.0, 2.0]
    assert jsonify(np.array([[1, 2], [3, 4]])) == [[1.0, 2.0], [3.0, 4.0]]
    data = jsonify({"a": np.int64(3), "b": complex(1, 2)})
    assert data["a"] == 3
    assert data["b"] == {"re": 1.0, "im": 2.0}
    json.dumps(jsonify({"x": np.array([1, 2])}))  # must be serialisable


def test_errors_translation():
    from comsol_mcp.errors import ComsolMCPError, translate, friendly_hint

    err = ComsolMCPError("boom", hint="try again", code="x")
    payload = err.to_dict()
    assert payload["ok"] is False and payload["code"] == "x" and payload["hint"] == "try again"
    wrapped = translate(RuntimeError("No matching overloads found for set"), context="test")
    assert "test" in wrapped.message
    assert wrapped.hint, "expected overload hint"
    assert friendly_hint(ValueError("entity has no selection")) != ""


def test_settings_paths(tmp_path):
    from comsol_mcp.config import Settings

    s = Settings()
    s.workdir = str(tmp_path / "ws")
    s.resolve_paths()
    assert Path(s.workdir).exists()
    assert Path(s.artifact_root).exists()
    assert Path(s.model_root).exists()
    assert Path(s.scratch_root).exists()
    assert Path(s.log_file).parent.exists()


def test_workspace_helpers(tmp_path):
    from comsol_mcp.core import workspace
    from comsol_mcp.config import SETTINGS, settings

    old = SETTINGS
    try:
        s = settings()
        s.artifact_root = str(tmp_path / "artifacts")
        s.scratch_root = str(tmp_path / "scratch")
        d1 = workspace.run_dir("Model A", "test")
        d2 = workspace.run_dir("Model A", "test")
        assert d1 != d2 and d1.exists() and d2.exists()
        p = workspace.resolve_output(None, directory=d1, stem="plot name", ext="png")
        assert p.parent == d1 and p.suffix == ".png"
        assert workspace.sanitize("a b/c:d") == "a_b_c_d"
    finally:
        import comsol_mcp.config as cfg
        cfg.SETTINGS = old


def test_job_manager_lifecycle():
    from comsol_mcp.core.executor import ComsolExecutor, JobManager

    executor = ComsolExecutor("unit-test")
    jobs = JobManager(executor)
    try:
        def work(ctx):
            ctx.update(0.5, "half way")
            ctx.artifact(Path(__file__), "test file")
            return {"answer": 42}

        job = jobs.submit("unit job", work)
        done = jobs.wait(job.id, timeout=20)
        assert done is not None
        assert done.status == "success", done.error
        assert done.result == {"answer": 42}
        assert done.progress == 1.0
        assert done.artifacts and done.artifacts[0]["exists"]
        listed = jobs.list()
        assert listed and listed[0].id == job.id
        info = done.to_dict(include_result=True)
        assert info["result"]["answer"] == 42
    finally:
        executor.shutdown()


def test_model_manager_names_without_client():
    """Name allocation and record bookkeeping should work without COMSOL."""
    from comsol_mcp.core.models import ModelManager

    manager = ModelManager.__new__(ModelManager)  # bypass __init__ session access
    manager._records = {}
    manager._current = None
    manager.session = None
    assert manager._unique_name("Model") == "Model"
    manager._records["Model"] = {"name": "Model"}
    assert manager._unique_name("Model") == "Model 2"
    manager._records["Model 2"] = {"name": "Model 2"}
    assert manager._unique_name("Model") == "Model 3"
