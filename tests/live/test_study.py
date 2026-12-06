"""Live test for the study / solver / solution MCP tools (real COMSOL 6.4).

Runs against an isolated private COMSOL server (the harness default), so it is
safe to run while other agents use the shared server on port 2059.

Covered (all with real solves):
  a) 3D heat-transfer block, Stationary study: solve via the tools, assert a
     solution/dataset exists and evaluate the temperature field (finite value),
  b) Transient study with a time list ``range(0,0.1,0.5)``: assert 6 stored time
     steps and finite temperatures at every step,
  c) Parametric sweep over k = [1, 2, 3]: assert 3 stored solutions and finite
     temperatures for all outer solutions,
  d) Eigenfrequency study on a small solid-mechanics block: assert 6 positive
     eigenfrequencies,
  e) async solve job: poll to success, assert result + artifacts; plus
     cooperative cancellation of a multi-study job,
  f) solver-configuration tools: list/create/manual sequence/run/features,
  g) solution tools and validation errors (invalid types/properties, missing tags).

Usage:
    python tests/live/test_study.py            # isolated private COMSOL server
    COMSOL_TEST_SHARED=1 python tests/live/test_study.py   # shared server (if free)
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "live"))

from harness import LiveSession  # noqa: E402

from comsol_mcp import config  # noqa: E402
from comsol_mcp.config import Settings  # noqa: E402
from comsol_mcp.tools import common, study_tools  # noqa: E402

TIMINGS: dict[str, float] = {}
SOLVES: dict[str, float] = {}
CALLS = 0


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------
def expect(condition, message: str) -> None:
    """Assert ``condition``; raise AssertionError with a readable message."""
    if not condition:
        raise AssertionError(message)


class ToolRegistry:
    """Minimal stand-in for the MCP server: collects tool functions by name."""

    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def add_tool(self, fn, name=None, title=None, description=None,
                 structured_output=False) -> None:  # noqa: ANN001 - matches common.add_tool
        self.tools[name or fn.__name__] = fn

    def call(self, name: str, **kwargs) -> dict:
        global CALLS
        fn = self.tools.get(name)
        expect(fn is not None, f"tool '{name}' is not registered")
        t0 = time.perf_counter()
        raw = fn(**kwargs)
        elapsed = time.perf_counter() - t0
        CALLS += 1
        TIMINGS[name] = TIMINGS.get(name, 0.0) + elapsed
        data = json.loads(raw)
        status = "ok" if data.get("ok") else f"ERR({data.get('code')})"
        print(f"    {name:34s} {status:16s} {elapsed * 1000:8.1f} ms")
        if not data.get("ok"):
            print(f"      -> {data.get('error')}")
            if data.get("hint"):
                print(f"      hint: {data.get('hint')}")
        return data

    def expect_ok(self, name: str, **kwargs) -> dict:
        data = self.call(name, **kwargs)
        expect(data.get("ok") is True,
               f"{name} failed: {data.get('code')}: {data.get('error')}")
        return data

    def expect_error(self, name: str, code: str | None = None, **kwargs) -> dict:
        data = self.call(name, **kwargs)
        expect(data.get("ok") is False, f"{name} unexpectedly succeeded")
        if code:
            expect(data.get("code") == code,
                   f"{name}: expected error code '{code}', got '{data.get('code')}'")
        return data


def build_heat_model(app) -> object:
    """Build a 3D heat-transfer block model directly through the clientapi."""
    app.models.create("StudyHeat", dimension=3)
    model = app.models.get("StudyHeat")
    jm = model.java
    comp = jm.component("comp1")
    geom = comp.geom("geom1")
    block = geom.create("blk1", "Block")
    block.set("size", ["0.1", "0.1", "0.1"])
    geom.run()
    expect(geom.getNDomains() == 1, "heat block geometry should have 1 domain")

    ht = comp.physics().create("ht", "HeatTransfer", "geom1")
    cold = ht.create("temp1", "TemperatureBoundary", 2)
    cold.selection().set([1])
    cold.set("T0", "300[K]")
    hot = ht.create("temp2", "TemperatureBoundary", 2)
    hot.selection().set([2])
    hot.set("T0", "400[K]")

    material = comp.material().create("mat1", "Common")
    props = material.propertyGroup("def")
    props.set("thermalconductivity",
              ["1[W/(m*K)]", "0", "0", "0", "1[W/(m*K)]", "0", "0", "0", "1[W/(m*K)]"])
    props.set("density", "1000[kg/m^3]")
    props.set("heatcapacity", "1000[J/(kg*K)]")

    mesh = comp.mesh().create("mesh1")
    mesh.autoMeshSize(6)  # coarse: ~9k DoFs, stationary solve ~1.5 s
    mesh.run()
    expect(mesh.isComplete(), "heat model mesh is not complete")
    print(f"    heat model: {mesh.getNumElem()} elements, "
          f"{mesh.getNumVertex()} vertices")

    jm.param().set("k", "1[W/(m*K)]", "thermal conductivity (swept later)")
    return model


def build_solid_model(app) -> object:
    """Build a 3D solid-mechanics block for the eigenfrequency solve."""
    app.models.create("StudyEig", dimension=3)
    model = app.models.get("StudyEig")
    jm = model.java
    comp = jm.component("comp1")
    geom = comp.geom("geom1")
    block = geom.create("blk1", "Block")
    block.set("size", ["0.1", "0.1", "0.1"])
    geom.run()
    solid = comp.physics().create("solid", "SolidMechanics", "geom1")
    fixed = solid.create("fix1", "Fixed", 2)
    fixed.selection().set([2])
    material = comp.material().create("mat1", "Common")
    props = material.propertyGroup("def")
    props.set("density", "7850[kg/m^3]")
    props.set("youngsmodulus", "200[GPa]")
    props.set("poissonsratio", "0.33")
    mesh = comp.mesh().create("mesh1")
    mesh.autoMeshSize(6)  # coarse: eigenfrequency solve ~4 s
    mesh.run()
    expect(mesh.isComplete(), "solid model mesh is not complete")
    print(f"    solid model: {mesh.getNumElem()} elements, "
          f"{mesh.getNumVertex()} vertices")
    return model


class Evaluator:
    """Evaluate fields through COMSOL result numerical features (clientapi)."""

    def __init__(self, model) -> None:
        self.model = model
        self._counter = 0

    def _tag(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def volume_average(self, expression: str, dataset: str,
                       unit: str | None = None) -> list[list[float]]:
        """Average a field over all domains; returns rows of values per solution."""
        java = self.model.java
        feat = java.result().numerical().create(self._tag("avg"), "AvVolume")
        feat.set("expr", expression)
        feat.set("data", dataset)
        if unit:
            feat.set("unit", unit)
        feat.selection().all()
        feat.run()
        return _rows(feat.getReal())

    def global_values(self, expression: str, dataset: str,
                      unit: str | None = None) -> list[list[float]]:
        """Evaluate a global expression (e.g. eigenfrequency ``freq``)."""
        java = self.model.java
        feat = java.result().numerical().create(self._tag("glob"), "EvalGlobal")
        feat.set("expr", expression)
        feat.set("data", dataset)
        if unit:
            feat.set("unit", unit)
        feat.run()
        return _rows(feat.getReal())


def _rows(java_2d) -> list[list[float]]:  # noqa: ANN001 - Java double[][]
    rows: list[list[float]] = []
    for row in java_2d:
        try:
            rows.append([float(value) for value in row])
        except TypeError:  # pragma: no cover - defensive for 1-D results
            rows.append([float(row)])
    return rows


def finite(values) -> bool:  # noqa: ANN001
    import math
    try:
        return all(math.isfinite(float(v)) for v in values)
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
def section_stationary(tools: ToolRegistry, app, evaluator: Evaluator) -> str:
    """(a) Stationary heat transfer: solve, assert solution + finite temperature."""
    print("\n== (a) stationary heat transfer ==")
    data = tools.expect_ok("study_list")
    expect(data["count"] == 0, "model should start without studies")

    created = tools.expect_ok(
        "study_create", study="std1",
        steps=[{"tag": "stat", "type": "Stationary"}])
    expect(created["tag"] == "std1", f"unexpected study tag {created['tag']}")
    expect(created["steps"][0]["type"] == "Stationary", "step type mismatch")
    expect(created["step_count"] == 1, "study should have 1 step")

    steps = tools.expect_ok("study_steps", study="std1")
    expect(len(steps["steps"]) == 1 and steps["steps"][0]["type"] == "Stationary",
           "study_steps should show one Stationary step")

    solved = tools.expect_ok("study_solve", study="std1")
    expect(solved["solution_tags"], "solve returned no solution tags")
    expect("sol1" in solved["solution_tags"],
           f"expected sol1 in {solved['solution_tags']}")
    expect(solved["elapsed_s"] > 0, "solve elapsed_s should be positive")
    expect("dset1" in solved["new_datasets"],
           f"expected new dataset dset1, got {solved['new_datasets']}")
    expect(solved["last_computation_time_ms"] and solved["last_computation_time_ms"] > 0,
           "COMSOL last computation time should be positive after solving")
    stat = [s for s in solved["solution_stats"] if s.get("type") == "Stationary"]
    expect(stat, f"no Stationary solution in stats {solved['solution_stats']}")
    expect(stat[0]["dofs"] and stat[0]["dofs"] > 0, "stationary solution has no DoFs")
    print(f"    solve: {solved['elapsed_s']:.2f}s, solutions={solved['solution_tags']}, "
          f"COMSOL time={solved['last_computation_time']}")
    SOLVES["stationary heat transfer"] = solved["elapsed_s"]

    # Evaluate the temperature field: physically it must lie between 300 and 400 K.
    values = evaluator.volume_average("T", "dset1", unit="K")
    expect(len(values) == 1 and len(values[0]) == 1, f"unexpected evaluation {values}")
    temperature = values[0][0]
    expect(finite([temperature]), f"temperature is not finite: {temperature}")
    expect(250.0 < temperature < 450.0,
           f"average temperature {temperature} K outside the physical range 250-450 K")
    print(f"    evaluated average ht temperature: {temperature:.4f} K")

    props = tools.expect_ok("study_properties", study="std1")
    expect(props["steps"][0]["type"] == "Stationary", "study_properties step type")
    expect(props["options"]["gen_plots"] is True, "default gen_plots should be on")

    logs = tools.expect_ok("study_log", study="std1")
    expect(logs["log_available"] is False, "textual solver log should be documented unavailable")
    expect(logs["last_computation_time_ms"] > 0, "study_log computation time missing")
    expect(logs["sequences"], "study_log should list solver sequence messages")
    print(f"    study_log: computation time {logs['last_computation_time_ms']} ms, "
          f"{len(logs['sequences'])} solver sequence(s), full log unavailable (documented)")

    solutions = tools.expect_ok("solution_list")
    sol1 = [s for s in solutions["solutions"] if s["tag"] == "sol1"]
    expect(sol1, "sol1 missing from solution_list")
    expect(sol1[0]["type"] == "Stationary", f"sol1 type {sol1[0]['type']}")
    expect(sol1[0]["n_solutions"] == 1, f"sol1 n_solutions {sol1[0]['n_solutions']}")
    expect("dset1" in sol1[0]["datasets"], f"sol1 datasets {sol1[0]['datasets']}")
    expect(sol1[0]["dofs"] and sol1[0]["dofs"] > 0, "sol1 has no DoFs")

    info = tools.expect_ok("solution_info", solution="sol1")
    expect(info["type"] == "Stationary", f"solution_info type {info['type']}")
    expect(info["solutioninfo"]["level_names"] == [], "stationary solution has no loop levels")
    expect(info["fields"], "solution_info should list dependent fields")
    print(f"    solution sol1: {info['dofs']} DoFs, fields={info['fields']}, "
          f"datasets={info['datasets']}")

    sel = tools.expect_ok("solution_select", solution="sol1", dataset="dset1")
    expect(sel["solution"] == "sol1" and sel["dataset"] == "dset1",
           f"solution_select returned {sel}")

    # run_no_gen reuses the existing solver sequence
    again = tools.expect_ok("study_solve", study="std1", run_no_gen=True)
    expect(again["run_mode"] == "runNoGen", "run_no_gen should use runNoGen")
    return "sol1"


def section_generate_plots(tools: ToolRegistry) -> None:
    """Generate default plot groups through the generate_plots option."""
    print("\n== generate_plots option ==")
    created = tools.expect_ok("study_stationary", study="std_plot",
                              generate_plots=True, solve=False)
    expect(created["study"] == "std_plot", "study_stationary tag")
    solved = tools.expect_ok("study_solve", study="std_plot", generate_plots=True)
    expect(solved["new_plots"], "generate_plots=True should create a default plot group")
    expect(solved["steps_with_plots_enabled"] >= 1,
           "generate_plots should enable the step plot option")
    SOLVES["stationary + default plots"] = solved["elapsed_s"]
    print(f"    generated plot groups: {solved['new_plots']}")


def section_options_and_physics(tools: ToolRegistry) -> None:
    """Step properties, study options and solve-for activation."""
    print("\n== step properties / options / physics activation ==")
    applied = tools.expect_ok("study_set_property", study="std1", step="stat",
                              properties={"stol": "1e-4"})
    expect(str(applied["applied"].get("stol")) in ("1e-4", "0.0001"),
           f"stol not applied: {applied['applied']}")
    expect(abs(float(applied["step"]["properties"].get("stol", 0.0)) - 1e-4) < 1e-12,
           "stol property not visible in study_steps output")

    opts = tools.expect_ok("study_set_options", study="std1", gen_plots=True,
                           gen_conv=True, store_solution=True)
    expect(opts["options"]["gen_plots"] is True, "gen_plots option")
    expect(opts["options"]["gen_conv"] is True, "gen_conv option")
    expect(opts["options"]["store_solution"] is True, "store_solution option")

    disabled = tools.expect_ok("study_enable_physics", study="std1", step="stat",
                               physics=["ht"], enabled=False)
    expect(disabled["physics"]["ht"]["enabled"] is False,
           f"ht should be disabled: {disabled['physics']}")
    enabled = tools.expect_ok("study_enable_physics", study="std1", step="stat",
                              physics=["ht"], enabled=True)
    expect(enabled["physics"]["ht"]["enabled"] is True,
           f"ht should be enabled: {enabled['physics']}")


def section_transient(tools: ToolRegistry, app, evaluator: Evaluator) -> str:
    """(b) Transient study with 6 time steps; evaluate every stored step."""
    print("\n== (b) transient heat transfer ==")
    created = tools.expect_ok("study_transient", study="std_time",
                              times="range(0,0.1,0.5)", solve=False)
    expect(created["steps"][0]["type"] == "Transient", "transient step type")
    tlist = created["steps"][0]["properties"].get("tlist")
    expect(tlist and len(tlist) == 6, f"expected 6 time steps in tlist, got {tlist}")
    expect(abs(tlist[-1] - 0.5) < 1e-9, f"last time step should be 0.5 s, got {tlist[-1]}")
    print(f"    tlist set to {len(tlist)} steps 0..{tlist[-1]} s")

    solved = tools.expect_ok("study_solve", study="std_time")
    expect(solved["solution_tags"], "transient solve returned no solutions")
    tag = solved["new_solution_tags"][-1]
    info = tools.expect_ok("solution_info", solution=tag)
    expect(info["type"] == "Time", f"transient solution type {info['type']}")
    expect(info["n_solutions"] == 6, f"expected 6 stored time steps, got {info['n_solutions']}")
    expect(info["solutioninfo"]["level_names"] == ["t"],
           f"transient loop level names {info['solutioninfo']['level_names']}")
    pvals = info["solutioninfo"]["parameter_values"]
    expect(len(pvals) == 6, f"expected 6 time values, got {pvals}")
    print(f"    solution {tag}: type=Time, {info['n_solutions']} steps, t={pvals}")
    SOLVES["transient heat transfer (6 steps)"] = solved["elapsed_s"]

    dataset = info["datasets"][-1]
    values = evaluator.volume_average("T", dataset, unit="K")
    expect(len(values) == 1 and len(values[0]) == 6,
           f"expected 6 transient evaluations, got {values}")
    expect(finite(values[0]), f"non-finite transient temperatures: {values[0]}")
    expect(all(250.0 < value < 450.0 for value in values[0]),
           f"transient temperatures outside 250-450 K: {values[0]}")
    print(f"    evaluated T at all 6 steps: min={min(values[0]):.2f} K, "
          f"max={max(values[0]):.2f} K")
    return tag


def section_parametric(tools: ToolRegistry, app, evaluator: Evaluator) -> str:
    """(c) Parametric sweep over 3 values of k; assert 3 solutions + evaluations."""
    print("\n== (c) parametric sweep (3 values) ==")
    solved = tools.expect_ok("study_parametric", study="std_param", pname="k",
                             plist=["1", "2", "3"], punit="W/(m*K)", solve=True)
    expect(solved["sweep_step"], "parametric study should have a sweep step")
    expect(solved["solver_step"], "parametric study should have a solver step")
    sweep = solved["solve"]
    tag = sweep["new_solution_tags"][-1]
    info = tools.expect_ok("solution_info", solution=tag)
    expect(info["type"] == "Parametric", f"parametric solution type {info['type']}")
    expect(info["n_solutions"] == 3, f"expected 3 stored solutions, got {info['n_solutions']}")
    expect(info["solutioninfo"]["level_names"] == ["k"],
           f"parametric loop levels {info['solutioninfo']['level_names']}")
    expect(info["solutioninfo"]["parameter_names"] == ["k"],
           f"parameter names {info['solutioninfo']['parameter_names']}")
    pvals = info["solutioninfo"]["parameter_values"]
    expect(len(pvals) == 3 and all(abs(a - b) < 1e-9 for a, b in zip(pvals, [1, 2, 3])),
           f"expected parameter values [1, 2, 3], got {pvals}")
    print(f"    solution {tag}: type=Parametric, 3 solutions, k={pvals}")
    SOLVES["parametric sweep (3 values)"] = sweep["elapsed_s"]

    dataset = info["datasets"][-1]
    values = evaluator.volume_average("T", dataset, unit="K")
    expect(len(values) == 1 and len(values[0]) == 3,
           f"expected 3 parametric evaluations, got {values}")
    expect(finite(values[0]), f"non-finite parametric temperatures: {values[0]}")
    print(f"    evaluated T for k=1,2,3: {[round(v, 3) for v in values[0]]} K")
    return tag


def section_frequency(tools: ToolRegistry) -> None:
    """Frequency-domain study creation (heat transfer does not support it, so no solve)."""
    print("\n== frequency-domain study creation ==")
    created = tools.expect_ok("study_frequency", study="std_freq",
                              frequencies=["10", "20", "50"], punit="Hz",
                              solve=False)
    step = created["steps"][0]
    expect(step["type"] == "Frequency", f"frequency step type {step['type']}")
    plist = step["properties"].get("plist")
    expect(plist and len(plist) == 3,
           f"frequency plist should have 3 values, got {plist}")
    expect(created["step"] == step["tag"], "study_frequency step tag mismatch")
    expect(created.get("solve") is None, "solve=False should not solve the study")
    print(f"    created Frequency study std_freq with plist={plist} Hz (not solved)")


def section_eigenfrequency(tools: ToolRegistry, app, evaluator: Evaluator) -> str:
    """(d) Eigenfrequency of a solid-mechanics block: positive frequencies."""
    print("\n== (d) eigenfrequency (solid mechanics) ==")
    app.models.set_current("StudyEig")
    created = tools.expect_ok("study_eigenfrequency", study="std_eig", neigs=6)
    expect(created["steps"][0]["type"] == "Eigenfrequency", "eigenfrequency step type")
    expect(created["steps"][0]["properties"].get("neigs") == 6,
           f"neigs property {created['steps'][0]['properties'].get('neigs')}")
    solve = created["solve"]
    tag = solve["new_solution_tags"][-1]
    info = tools.expect_ok("solution_info", solution=tag)
    expect(info["type"] == "Eigenfrequency", f"eigen solution type {info['type']}")
    expect(info["n_solutions"] == 6, f"expected 6 eigenvalues, got {info['n_solutions']}")
    expect(info["solutioninfo"]["level_names"] == ["lambda"],
           f"eigen loop levels {info['solutioninfo']['level_names']}")
    print(f"    solve: {solve['elapsed_s']:.2f}s, solution {tag}, "
          f"{info['n_solutions']} eigenvalues")

    eigen_model = app.models.get("StudyEig")
    eigen_evaluator = Evaluator(eigen_model)
    values = eigen_evaluator.global_values("freq", info["datasets"][-1], unit="Hz")
    frequencies = values[0] if values else []
    expect(len(frequencies) == 6, f"expected 6 frequencies, got {frequencies}")
    expect(finite(frequencies), f"non-finite eigenfrequencies: {frequencies}")
    expect(all(f > 0 for f in frequencies),
           f"eigenfrequencies must be positive: {frequencies}")
    print(f"    eigenfrequencies: {[round(f, 1) for f in frequencies]} Hz")
    SOLVES["eigenfrequency (6 modes)"] = solve["elapsed_s"]
    app.models.set_current("StudyHeat")
    return tag


def section_async_job(tools: ToolRegistry, app) -> None:
    """(e) async solve job: success + artifacts, and cooperative cancellation."""
    print("\n== (e) async solve job ==")
    app.models.set_current("StudyHeat")
    started = tools.expect_ok("study_solve_async", study="std1", model="StudyHeat")
    job_id = started["job_id"]
    expect(job_id, "study_solve_async returned no job id")
    expect(started["status"] in ("pending", "running"),
           f"new job status {started['status']}")
    waited = tools.expect_ok("study_solve_wait", job_id=job_id, timeout_s=180)
    expect(waited["status"] == "success",
           f"async job finished with status {waited['status']}: {waited.get('error')}")
    result = waited.get("result") or {}
    expect(result.get("studies"), "async job result has no study result")
    expect(result["studies"][0]["solution_tags"], "async job result has no solutions")
    artifacts = result.get("artifacts") or {}
    expect(artifacts.get("log") and Path(artifacts["log"]).exists(),
           f"solve log artifact missing: {artifacts}")
    expect(artifacts.get("model") and Path(artifacts["model"]).exists(),
           f"saved model artifact missing: {artifacts}")
    print(f"    job {job_id}: success in {waited.get('duration_s')}s, "
          f"artifacts: {Path(artifacts['log']).name}, {Path(artifacts['model']).name}")
    SOLVES["async job (stationary solve)"] = waited.get("duration_s") or 0.0

    # Cooperative cancellation: first study is long, cancel while it runs; the
    # job must stop between studies (never starts the second one).
    tools.expect_ok("study_transient", study="std_cancel",
                    times="range(0,0.05,1)", solve=False)
    started = tools.expect_ok(
        "study_solve_async", studies=["std_cancel", "std1"], save_model=False,
        model="StudyHeat")
    cancel_id = started["job_id"]
    time.sleep(1.0)
    app.jobs.cancel(cancel_id)
    cancelled = app.jobs.wait(cancel_id, timeout=180)
    expect(cancelled is not None, "cancellation job disappeared")
    expect(cancelled.status == "cancelled",
           f"expected cancelled job, got status={cancelled.status} "
           f"message={cancelled.message}")
    print(f"    job {cancel_id}: cancelled cooperatively "
          f"(status={cancelled.status}, message={cancelled.message})")


def section_solver_config(tools: ToolRegistry, app) -> None:
    """(f) solver-configuration tools: auto/manual sequences, features, run, remove."""
    print("\n== (f) solver configuration ==")
    app.models.set_current("StudyHeat")
    tools.expect_ok("study_create", study="std_manual",
                    steps=[{"tag": "stat", "type": "Stationary"}])
    auto = tools.expect_ok("solver_sequence_create", study="std_manual",
                           mode="auto")
    expect(auto["created"], f"auto sequence creation returned no tags: {auto}")
    auto_tag = auto["created"][0]
    auto_info = auto["sequences"][0]
    types = [f["type"] for f in auto_info.get("features", [])]
    expect("StudyStep" in types and "Variables" in types,
           f"auto sequence features {types}")
    print(f"    auto sequence {auto_tag}: features={types}")
    sequences = tools.expect_ok("solver_sequence_list")
    expect(sequences["count"] >= 1, "solver_sequence_list should list the new sequence")
    listed = {item["tag"] for item in sequences["sequences"]}
    expect(auto_tag in listed, f"{auto_tag} missing from solver_sequence_list {listed}")

    removed = tools.expect_ok("solution_remove", solution=auto_tag)
    expect(auto_tag not in removed["remaining"], "auto sequence should be removed")

    manual = tools.expect_ok("solver_sequence_create", study="std_manual",
                             mode="manual", sequence_tag="sol_manual")
    expect(manual["created"] == ["sol_manual"], f"manual create {manual['created']}")
    expect(manual["sequence"]["attached"] is True, "manual sequence should be attached")
    manual_types = [f["type"] for f in manual["sequence"].get("features", [])]
    expect({"StudyStep", "Variables", "Stationary"} <= set(manual_types),
           f"manual sequence features {manual_types}")
    print(f"    manual sequence sol_manual: features={manual_types}")

    features = tools.expect_ok("solver_feature_list", sequence="sol_manual")
    paths = {f["path"]: f["type"] for f in features["features"]}
    study_step_path = next((path for path, type_ in paths.items()
                            if type_ == "StudyStep"), None)
    expect(study_step_path, f"no StudyStep solver feature in {paths}")
    solver_path = next((path for path, type_ in paths.items()
                        if type_ == "Stationary"), None)
    expect(solver_path, f"no Stationary solver feature in {paths}")

    prop_info = tools.expect_ok("solver_feature_properties", sequence="sol_manual",
                                feature=solver_path)
    expect(prop_info["type"] == "Stationary", "solver_feature_properties type")
    expect(prop_info["properties"], "solver feature should have properties")

    run_result = tools.expect_ok("solver_run", sequence="sol_manual")
    expect(run_result["dofs"] and run_result["dofs"] > 0,
           f"manual sequence run has no DoFs: {run_result}")
    expect(run_result["n_solutions"] == 1,
           f"manual sequence n_solutions {run_result['n_solutions']}")
    print(f"    solver_run sol_manual: {run_result['elapsed_s']:.2f}s, "
          f"{run_result['dofs']} DoFs, {run_result['n_solutions']} solution(s)")
    SOLVES["manual solver sequence run"] = run_result["elapsed_s"]

    direct = tools.expect_ok("solver_feature_add", feature_type="Direct",
                             sequence="sol_manual", parent=solver_path)
    direct_path = f"{solver_path}/{direct['tag']}"
    set_result = tools.expect_ok("solver_feature_set", feature=direct_path,
                                 sequence="sol_manual",
                                 properties={"linsolver": "pardiso"})
    expect(set_result["applied"].get("linsolver") == "pardiso",
           f"linsolver not applied: {set_result}")
    read_back = tools.expect_ok("solver_feature_properties", feature=direct_path,
                                sequence="sol_manual")
    expect(read_back["properties"].get("linsolver") == "pardiso",
           f"linsolver not stored: {read_back['properties'].get('linsolver')}")
    print(f"    added {direct_path} (Direct) with linsolver=pardiso")

    unsupported = tools.expect_error("solver_feature_remove", code="not_supported",
                                     feature=direct_path, sequence="sol_manual")
    expect("remove" in (unsupported.get("hint") or "").lower()
           or "delete" in (unsupported.get("hint") or "").lower(),
           "solver_feature_remove should explain the COMSOL limitation")

    configured = tools.expect_ok("solver_configure", sequence="sol_manual",
                                 add_feature_type="FullyCoupled",
                                 parent=solver_path)
    expect(configured["created"]["type"] == "FullyCoupled",
           f"solver_configure created {configured['created']}")
    expect(configured["features"], "solver_configure should return the feature tree")
    print("    solver_configure: listed features and added a FullyCoupled node")

    tools.expect_ok("solver_sequence_remove", sequence="sol_manual")


def section_sweep_and_duplicate(tools: ToolRegistry) -> None:
    """study_add_sweep on an implicit study, study_duplicate limitation, removal."""
    print("\n== sweep helper / duplicate / removal ==")
    sweep = tools.expect_ok("study_add_sweep", pname="k", plist=["1", "2"],
                            punit="W/(m*K)", study="std_sweep_manual")
    expect(sweep["steps"], "study_add_sweep should create steps")
    expect(sweep["sweep"]["solver_step"], "study_add_sweep should append a solver step")
    print(f"    study_add_sweep: steps={sweep['steps']}, "
          f"solver step {sweep['sweep']['solver_step']}")

    duplicate = tools.expect_error("study_duplicate", code="not_supported",
                                   study="std1")
    expect("model_clone" in (duplicate.get("hint") or ""),
           "study_duplicate should suggest model_clone")

    removed = tools.expect_ok("study_remove", study="std_sweep_manual")
    expect("std_sweep_manual" not in removed["remaining"], "study_remove failed")


def section_validation(tools: ToolRegistry) -> None:
    """Actionable errors: duplicate tag, unknown step type/property, missing tags."""
    print("\n== validation errors ==")
    duplicate = tools.expect_error("study_create", code="study_exists", study="std1")
    expect("Available studies" in (duplicate.get("hint") or ""),
           "duplicate study error should list available studies")

    bad_type = tools.expect_error("study_add_step", code="invalid_step_type",
                                  study="std1", step_type="NotARealStep")
    expect(bad_type.get("details", {}).get("available"),
           "invalid step type error should list available types")

    bad_prop = tools.expect_error("study_set_property", code="property_error",
                                  study="std1", step="stat",
                                  properties={"definitely_not_a_property": 1})
    expect(bad_prop.get("details", {}).get("available"),
           "invalid property error should list available properties")

    missing = tools.expect_error("study_solve", code="study_not_found",
                                 study="does_not_exist")
    expect("Available studies" in (missing.get("hint") or ""),
           "missing study error should list available studies")

    # Depending on whether the model currently has solver sequences, a missing
    # sequence is reported either as "solution_not_found" (some exist) or
    # "no_solutions" (none exist); both must be actionable.
    missing_seq = tools.call("solver_run", sequence="sol_missing")
    expect(missing_seq.get("ok") is False, "solver_run on a missing sequence must fail")
    expect(missing_seq.get("code") in ("solution_not_found", "no_solutions"),
           f"unexpected error code {missing_seq.get('code')}")
    expect("solver" in (missing_seq.get("hint") or "").lower(),
           "missing sequence error should mention solver sequences")
    print("    all error responses include actionable hints/details")


def section_cleanup(tools: ToolRegistry, app) -> None:
    """Remove scratch studies and confirm the model tree is left consistent."""
    print("\n== cleanup / final state ==")
    for study in ("std_manual", "std_plot"):
        removed = tools.expect_ok("study_remove", study=study)
        expect(study not in removed["remaining"], f"could not remove {study}")
    listing = tools.expect_ok("study_list")
    print(f"    remaining studies: {[s['tag'] for s in listing['studies']]}")
    solutions = tools.expect_ok("solution_list")
    print(f"    remaining solutions: {[s['tag'] for s in solutions['solutions']]}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    """Run the whole study-tools live test suite."""
    total_start = time.perf_counter()
    app = None
    try:
        with LiveSession("study", dimension=3) as live:
            print(f"connected in {live.connect_time:.1f}s (mode={live.mode})")
            if live.mode != "private":
                print("WARNING: running against a shared COMSOL server "
                      "(parallel agents may interfere)")

            settings = Settings(
                workdir=str(ROOT / "comsol_workspace"),
                cores=2,
                autostart=False,
                keep_alive=False,
            ).resolve_paths()
            config.SETTINGS = settings  # make workspace helpers use the same dirs
            common.init_app(settings)
            app = common.APP
            app.session._client = live.client
            app.session.state = "connected"
            app.session.mode = live.mode
            app.session.started_at = time.time()

            tools = ToolRegistry()
            study_tools.register(tools, app)
            expect(len(tools.tools) == 34,
                   f"expected 34 study/solver/solution tools, got {len(tools.tools)}")
            print(f"registered {len(tools.tools)} study/solver/solution tools: "
                  f"{', '.join(sorted(tools.tools))}")

            print("\n== building test models (clientapi) ==")
            build_heat_model(app)
            evaluator = Evaluator(app.models.get("StudyHeat"))

            section_stationary(tools, app, evaluator)
            section_generate_plots(tools)
            section_options_and_physics(tools)
            transient_tag = section_transient(tools, app, evaluator)
            parametric_tag = section_parametric(tools, app, evaluator)
            section_frequency(tools)
            build_solid_model(app)
            eigen_tag = section_eigenfrequency(tools, app, evaluator)
            section_async_job(tools, app)
            section_solver_config(tools, app)
            section_sweep_and_duplicate(tools)
            section_validation(tools)
            section_cleanup(tools, app)

            print(f"\n    validated solutions: {transient_tag}, {parametric_tag}, "
                  f"{eigen_tag}")
    except Exception:  # noqa: BLE001 - test harness: print and fail
        print("\n" + "=" * 70)
        print("FAIL")
        traceback.print_exc()
        return 1
    finally:
        if app is not None:
            try:
                app.executor.shutdown()
            except Exception:
                pass

    total = time.perf_counter() - total_start
    print("\n" + "=" * 70)
    print(f"PASS in {total:.1f}s")
    print("COMSOL solve timings (elapsed_s reported by the tools):")
    for label, value in SOLVES.items():
        print(f"  {label:34s} {value:8.2f} s")
    print(f"Tool calls: {CALLS} calls across {len(TIMINGS)} distinct tools")
    for label in ("study_solve", "study_solve_wait", "solver_run", "study_create"):
        if label in TIMINGS:
            print(f"  total tool wall-clock {label:18s} {TIMINGS[label]:8.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
