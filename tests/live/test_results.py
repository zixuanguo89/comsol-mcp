"""Live test for the COMSOL MCP results tools (datasets, derived values, tables, export).

The test builds a small 3D heat-transfer model (block 0.1 x 0.05 x 0.02 m,
T=400 K on boundary 1, 1e4 W/m^2 heat flux on boundary 3), solves a stationary
study and a small transient study, then drives the MCP tool functions in
``comsol_mcp.tools.result_tools`` against real COMSOL 6.4.

Run from the repository root::

    python tests/live/test_results.py

The suite asserts on real numeric results (volume integral/average/min/max,
point values, mass properties, cut-plane surface integral, CSV export contents,
table rows and transient multi-solution values).
"""

from __future__ import annotations

import csv
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "live"))
sys.path.insert(0, str(ROOT / "src"))

from harness import LiveSession  # noqa: E402

from comsol_mcp.config import load_settings  # noqa: E402
from comsol_mcp.core.jutil import jcast  # noqa: E402
from comsol_mcp.tools import result_tools  # noqa: E402
from comsol_mcp.tools.common import App, init_app  # noqa: E402
import comsol_mcp.tools.common as common  # noqa: E402


# ---------------------------------------------------------------------------
# Lightweight test harness
# ---------------------------------------------------------------------------

class FakeServer:
    """Captures the tool functions registered by ``result_tools.register``."""

    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def add_tool(self, fn, **_kwargs):
        self.tools[fn.__name__] = fn


class LiveModels:
    """Minimal ModelManager replacement that returns the live test model."""

    def __init__(self, model):
        self.model = model

    def get(self, ref=None):
        return self.model

    def current_name(self):
        return self.model.name()

    def list(self):
        return [{"name": self.model.name(), "tag": str(self.model.java.tag()),
                 "current": True}]


class SyncExecutor:
    """Executes tool work synchronously on the calling (COMSOL) thread."""

    def call(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def submit(self, fn, *args, **kwargs):
        from concurrent.futures import Future
        future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001
            future.set_exception(exc)
        return future

    def shutdown(self):
        pass


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failures: list[str] = []

    def check(self, name: str, condition, detail="") -> bool:
        ok = bool(condition)
        if ok:
            self.passed += 1
        else:
            self.failures.append(f"{name}: {detail}")
        status = "PASS" if ok else "FAIL"
        suffix = f"  [{detail}]" if detail else ""
        print(f"  {status}  {name}{suffix}")
        return ok

    def close(self, name: str, value, unit, expected, tol, label=None) -> bool:
        label = label or name
        try:
            ok = abs(float(value) - float(expected)) <= float(tol)
        except (TypeError, ValueError):
            ok = False
        return self.check(label, ok, f"value={value!r} expected={expected!r} unit={unit!r}")


def _finite(value) -> bool:
    try:
        return value is not None and isinstance(value, (int, float)) and \
            not (value != value) and abs(float(value)) < 1e300
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Model construction
# ---------------------------------------------------------------------------

def build_heat_model(model) -> None:
    """Build and solve the reference 3D heat-transfer block model."""
    jm = model.java
    comp = jm.component("comp1")
    geom = comp.geom("geom1")
    block = geom.create("blk1", "Block")
    block.set("size", jcast(["0.1", "0.05", "0.02"]))
    geom.run()

    ht = comp.physics().create("ht", "HeatTransfer", "geom1")
    temp = ht.create("temp1", "TemperatureBoundary", 2)
    temp.selection().set(jcast([1]))
    temp.set("T0", "400[K]")
    flux = ht.create("hf1", "HeatFluxBoundary", 2)
    flux.selection().set(jcast([3]))
    flux.set("q0", "1e4[W/m^2]")

    material = comp.material().create("mat1", "Common")
    for name, value in (("thermalconductivity", "238[W/(m*K)]"),
                        ("density", "1000[kg/m^3]"),
                        ("heatcapacity", "900[J/(kg*K)]")):
        material.propertyGroup("def").set(name, jcast([value]))

    model.parameter("T0", "400[K]")

    mesh = comp.mesh().create("mesh1", "geom1")
    mesh.autoMeshSize(6)
    mesh.run()

    stationary = jm.study().create("std1")
    stationary.create("stat", "Stationary")
    stationary.run()


def build_heat_model_2d(model) -> None:
    """Build and solve a 2D heat-transfer rectangle model (domains are surfaces)."""
    jm = model.java
    comp = jm.component("comp1")
    geom = comp.geom("geom1")
    rectangle = geom.create("r1", "Rectangle")
    rectangle.set("size", jcast(["0.1", "0.05"]))
    geom.run()

    ht = comp.physics().create("ht", "HeatTransfer", "geom1")
    temp = ht.create("temp1", "TemperatureBoundary", 1)
    temp.selection().set(jcast([1]))
    temp.set("T0", "400[K]")
    flux = ht.create("hf1", "HeatFluxBoundary", 1)
    flux.selection().set(jcast([2]))
    flux.set("q0", "1e4[W/m^2]")

    material = comp.material().create("mat1", "Common")
    for name, value in (("thermalconductivity", "238[W/(m*K)]"),
                        ("density", "1000[kg/m^3]"),
                        ("heatcapacity", "900[J/(kg*K)]")):
        material.propertyGroup("def").set(name, jcast([value]))

    mesh = comp.mesh().create("mesh1", "geom1")
    mesh.autoMeshSize(6)
    mesh.run()

    stationary = jm.study().create("std1")
    stationary.create("stat", "Stationary")
    stationary.run()


def add_transient_study(model, times=("0", "0.5", "1", "2")) -> None:
    jm = model.java
    transient = jm.study().create("std2")
    step = transient.create("time", "Transient")
    step.set("tlist", jcast(list(times)))
    transient.run()


# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------

def main() -> int:
    checker = Checker()
    started = time.time()
    tools: dict[str, object] = {}

    def call(name: str, **kwargs) -> dict:
        raw = tools[name](**kwargs)
        data = json.loads(raw)
        return data

    def expect_ok(name: str, **kwargs) -> dict:
        data = call(name, **kwargs)
        if not data.get("ok"):
            raise AssertionError(f"{name} returned an error: {json.dumps(data)[:600]}")
        return data

    def expect_error(name: str, **kwargs) -> dict:
        data = call(name, **kwargs)
        if data.get("ok"):
            raise AssertionError(f"{name} unexpectedly succeeded: {json.dumps(data)[:400]}")
        return data

    session_holder = {}
    try:
        session_holder["live"] = LiveSession("results")
        live = session_holder["live"].__enter__()
        print(f"\n[setup] COMSOL mode={live.mode} connect={live.connect_time:.1f}s")
        setup_started = time.time()
        build_heat_model(live.model)
        print(f"[setup] stationary heat model solved in {time.time() - setup_started:.1f}s")

        settings = load_settings()
        app = App.create(settings)
        init_app(settings)
        common.APP = app
        app.models = LiveModels(live.model)
        app.executor = SyncExecutor()
        server = FakeServer()
        result_tools.register(server, app)
        tools.update(server.tools)
        checker.check("tools registered", len(tools) == 27, f"n={len(tools)}")

        # -------------------------------------------------------------- datasets
        print("\n[1] datasets")
        listing = expect_ok("dataset_list")
        tags = [item.get("tag") for item in listing["datasets"]]
        checker.check("dataset_list contains solution dataset", "dset1" in tags, str(tags))
        dset_info = expect_ok("dataset_info", tag="dset1")
        checker.check("dataset_info type is Solution", dset_info.get("type") == "Solution",
                      str(dset_info.get("type")))
        checker.check("dataset_info resolves solution", dset_info.get("solution") == "sol1",
                      str(dset_info.get("solution")))

        # ------------------------------------------------------------- global eval
        print("\n[2] global evaluation (global-scope expressions)")
        glob = expect_ok("result_eval_global", expressions=["T0", "2*T0"])
        checker.check("result_eval_global rows", len(glob["rows"]) == 2, str(glob["rows"]))
        checker.close("global T0 value", glob["rows"][0][0], glob["units"][0], 400.0, 1e-9)
        checker.check("global 2*T0 value", abs(glob["rows"][1][0] - 800.0) < 1e-9,
                      str(glob["rows"][1][0]))
        checker.check("global units", glob["units"][:2] == ["K", "K"], str(glob["units"]))
        field_err = expect_error("result_eval_global", expressions=["T"])
        hint = (field_err.get("hint") or "") + (field_err.get("error") or "")
        checker.check("field variable rejected with actionable hint",
                      "global" in hint.lower(), hint[:160])

        # ------------------------------------------------------------ point eval
        print("\n[3] point evaluation at coordinates (Interp)")
        point = expect_ok("result_eval_point", expressions=["T"],
                          coords=[[0.05, 0.025, 0.01], [0.0, 0.0, 0.0]])
        values = point["expressions"][0]["solutions"][0]["values"]
        checker.check("point evaluation coordinate count", len(values) == 2, str(values))
        checker.check("interior point temperature finite", _finite(values[0]),
                      f"T={values[0]!r}")
        checker.check("temperature at 400 K boundary", abs(values[1] - 400.0) < 1e-6,
                      f"T_boundary={values[1]!r}")
        checker.check("point evaluation units", point["expressions"][0]["unit"] == "K",
                      str(point["expressions"][0]["unit"]))
        checker.check("point evaluation returns coordinates",
                      len(point["coordinates"]) == 2, str(point["coordinates"]))

        # -------------------------------------------------------- volume integrals
        print("\n[4] volume/surface/line integrals, averages, min/max, mass")
        integral = expect_ok("result_integrate", expressions=["T"], kind="volume")
        checker.close("volume integral of T", integral["rows"][0][0], integral["units"],
                      0.04070028011204465, 2e-4)
        average = expect_ok("result_average", expressions=["T"], kind="volume")
        checker.close("volume average of T", average["rows"][0][0], average["units"],
                      407.0028011204481, 0.5)
        minmax = expect_ok("result_minmax", expressions=["T"], kind="volume")
        max_value = minmax["results"]["max"]["value"]
        min_value = minmax["results"]["min"]["value"]
        checker.check("volume max T finite", _finite(max_value), f"max={max_value!r}")
        checker.close("volume max T", max_value, minmax["results"]["max"]["units"],
                      410.78431401951616, 1.0)
        checker.close("volume min T", min_value, minmax["results"]["min"]["units"],
                      400.0, 1e-3)
        surface = expect_ok("result_integrate", expressions=["T"], kind="surface")
        checker.check("surface integral of T positive", _finite(surface["rows"][0][0])
                      and surface["rows"][0][0] > 0, str(surface["rows"]))
        stddev = expect_ok("result_stddev", expressions=["T"], kind="volume")
        checker.close("standard deviation of T", stddev["rows"][0][0], stddev["units"],
                      3.13401667839485, 0.05)
        mass = expect_ok("result_mass_properties")
        checker.check("mass properties volume", abs(mass["volume"] - 1e-4) < 1e-12,
                      f"volume={mass['volume']!r}")
        checker.close("mass properties mass", mass["mass"], mass["unit_map"]["mass"],
                      0.1, 1e-9)
        measure = expect_ok("result_measure", kind="volume")
        checker.check("domain volume measure", abs(measure["value"] - 1e-4) < 1e-12,
                      f"volume={measure['value']!r}")
        measure_surface = expect_ok("result_measure", kind="surface")
        checker.check("surface area measure positive",
                      _finite(measure_surface["value"]) and measure_surface["value"] > 0,
                      f"area={measure_surface['value']!r}")

        # --------------------------------------------------------- eval generic
        generic = expect_ok("result_evaluate", eval_type="av_volume", expressions=["T"])
        checker.close("result_evaluate volume average", generic["rows"][0][0],
                      generic["units"], 407.0028011204481, 0.5)

        # ------------------------------------------------------------- cut plane
        print("\n[5] cut-plane dataset + surface integration")
        cut = expect_ok("dataset_create", type="CutPlane", tag="cpl1",
                        properties={"quickplane": "xy", "quickz": "0.01"})
        checker.check("cut plane created", cut.get("tag") == "cpl1", str(cut.get("tag")))
        checker.check("cut plane type", cut.get("type") == "CutPlane", str(cut.get("type")))
        area = expect_ok("result_integrate", expressions=["1"], kind="surface",
                         dataset="cpl1")
        checker.close("cut-plane area", area["rows"][0][0], area["units"], 0.005, 1e-12)
        plane_field = expect_ok("result_eval_surface", expressions=["T"], dataset="cpl1")
        checker.check("cut-plane field point count", plane_field["n_points"] > 0,
                      f"n_points={plane_field['n_points']}")
        plane_stats = plane_field["expressions"][0]["solutions"][0]
        checker.check("cut-plane field min/max finite",
                      _finite(plane_stats["min"]) and _finite(plane_stats["max"]),
                      str(plane_stats))

        # ------------------------------------------------------- line sampling
        print("\n[6] cut-line dataset + line sampling")
        line = expect_ok("dataset_create", type="CutLine3D", tag="cln1",
                         properties={"method": "twopoint",
                                     "genpoints": [["0", "0", "0"],
                                                   ["0.1", "0.05", "0.02"]]})
        checker.check("cut line created", line.get("tag") == "cln1", str(line.get("tag")))
        line_field = expect_ok("result_eval_line", expressions=["T"], dataset="cln1")
        checker.check("cut-line field samples", line_field["n_points"] > 10,
                      f"n_points={line_field['n_points']}")
        line_average = expect_ok("result_eval_line", expressions=["T"],
                                 entities=[1], kind="average")
        checker.check("line average of T finite", _finite(line_average["rows"][0][0]),
                      str(line_average["rows"]))
        line_integral = expect_ok("result_integrate", expressions=["T"], kind="line")
        checker.check("line integral of T finite", _finite(line_integral["rows"][0][0]),
                      str(line_integral["rows"]))

        # -------------------------------------------------------- field eval
        print("\n[7] field evaluation (Eval, all mesh nodes)")
        field = expect_ok("result_eval_volume", expressions=["T"], dataset="dset1")
        checker.check("field evaluation nodes", field["n_points"] > 100,
                      f"n_points={field['n_points']}")
        stats = field["expressions"][0]["solutions"][0]
        checker.check("field min/max/mean finite",
                      all(_finite(stats[key]) for key in ("min", "max", "mean")),
                      str({k: stats[k] for k in ("min", "max", "mean")}))

        # ------------------------------------------------------------- tables
        print("\n[8] result tables")
        table = expect_ok("result_table_create", tag="tbl1", headers=["T_avg"],
                          rows=[[1.0], [2.0]])
        checker.check("created table with rows", table["n_rows"] == 2,
                      f"n_rows={table['n_rows']}")
        table_io = expect_ok("result_integrate", expressions=["T"], kind="volume",
                             table="tbl1")
        checker.check("evaluation table link", table_io.get("table", {}).get("n_rows") == 1,
                      json.dumps(table_io.get("table", {}))[:200])
        rows_payload = expect_ok("result_table_read", tag="tbl1")
        checker.check("table read rows", rows_payload["n_rows"] == 1,
                      f"n_rows={rows_payload['n_rows']}")
        checker.check("table read values", len(rows_payload["rows"]) == 1)
        checker.check("table header mentions unit",
                      any("m^3" in header and "K" in header
                          for header in rows_payload["headers"]),
                      str(rows_payload["headers"]))
        tables = expect_ok("table_list")
        checker.check("table_list contains tbl1",
                      any(item.get("tag") == "tbl1" for item in tables["tables"]),
                      str([item.get("tag") for item in tables["tables"]]))

        # --------------------------------------------------------- data export
        print("\n[9] data export to CSV")
        export = expect_ok("result_export_data", expressions=["T"])
        path = Path(export["path"])
        checker.check("export file exists", path.exists(), str(path))
        checker.check("export path inside artifact root",
                      str(path.resolve()).startswith(str(Path(app.settings.artifact_root))),
                      str(path))
        checker.check("export row count", export["n_rows"] > 0,
                      f"n_rows={export['n_rows']}")
        columns = export.get("columns") or []
        checker.check("export columns include T in K",
                      any(col.get("name") == "T" and col.get("unit") == "K"
                          for col in columns), str(columns))
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            csv_rows = [line for line in handle if not line.startswith("%") and line.strip()]
        parsed = list(csv.reader(csv_rows))
        checker.check("csv parses to numeric rows", len(parsed) == export["n_rows"],
                      f"parsed={len(parsed)} reported={export['n_rows']}")
        numeric_ok = True
        try:
            head = [float(value) for value in parsed[0]]
            numeric_ok = all(float(value) == float(value) for value in head)
        except (ValueError, IndexError):
            numeric_ok = False
        checker.check("csv first row numeric and finite",
                      numeric_ok and _finite(float(parsed[0][-1])), str(parsed[0][:6]))
        coord_export = expect_ok("result_export_data", expressions=["T"],
                                 coords=[[0.0, 0.0, 0.0], [0.05, 0.025, 0.01]])
        checker.check("coordinate export row count", coord_export["n_rows"] == 2,
                      f"n_rows={coord_export['n_rows']}")

        # ------------------------------------------------------- transient model
        print("\n[10] transient solve + multi-solution values")
        transient_started = time.time()
        add_transient_study(live.model)
        print(f"     transient solved in {time.time() - transient_started:.1f}s")
        solution_values = expect_ok("result_solution_values", dataset="dset2")
        solution = next(item for item in solution_values["solutions"]
                        if item.get("solution") == "sol2")
        checker.check("transient solution values",
                      [round(float(value), 6) for value in solution["pvals"]]
                      == [0.0, 0.5, 1.0, 2.0], str(solution["pvals"]))
        checker.check("solution level description present",
                      bool(solution.get("levels")), str(solution.get("levels")))
        all_solutions = expect_ok("result_eval_all_solutions", expressions=["T"],
                                  dataset="dset2")
        checker.check("all-solutions count", all_solutions["n_solutions"] == 4,
                      f"n_solutions={all_solutions['n_solutions']}")
        time_values = [item["value"] for item in all_solutions.get("solutions", [])]
        checker.check("all-solutions labels", len(time_values) == 4, str(time_values))
        average_series = all_solutions["rows"][0]
        checker.check("transient average series increasing",
                      average_series[0] < average_series[-1],
                      str(average_series))
        transient_point = expect_ok("result_eval_point", expressions=["T"],
                                    coords=[[0.05, 0.025, 0.01]], dataset="dset2")
        checker.check("point evaluation solution count",
                      transient_point["n_solutions"] == 4,
                      f"n_solutions={transient_point['n_solutions']}")
        point_series = [solution["values"][0]
                        for solution in transient_point["expressions"][0]["solutions"]]
        checker.check("point evaluation over all times",
                      len(point_series) == 4, str(point_series))
        checker.check("transient point series increasing",
                      point_series[0] < point_series[-1], str(point_series))

        # --------------------------------------------------- expression checker
        print("\n[11] expression validity checker")
        available = expect_ok("result_available_expressions",
                              candidates=["T", "T^2", "not_a_variable_xyz"],
                              dataset="dset1")
        status = {item["expression"]: item for item in available["expressions"]}
        checker.check("valid expression T reported ok", status["T"].get("ok") is True,
                      json.dumps(status["T"])[:200])
        checker.check("T unit is K", status["T"].get("unit") == "K",
                      str(status["T"].get("unit")))
        checker.check("squared temperature expression reported ok",
                      status["T^2"].get("ok") is True,
                      json.dumps(status["T^2"])[:200])
        checker.check("squared temperature unit is K^2",
                      status["T^2"].get("unit") == "K^2",
                      str(status["T^2"].get("unit")))
        checker.check("invalid expression reported with error",
                      status["not_a_variable_xyz"].get("ok") is False,
                      json.dumps(status["not_a_variable_xyz"])[:250])

        # ----------------------------------------------------------- error paths
        print("\n[12] error handling")
        bad_type = expect_error("dataset_create", type="NotARealDataset")
        checker.check("invalid dataset type gets hint",
                      "dataset types" in (bad_type.get("hint") or "").lower(),
                      (bad_type.get("hint") or "")[:200])
        bad_eval = expect_error("result_evaluate", eval_type="NotARealEval",
                                expressions=["T"])
        checker.check("invalid eval type gets hint",
                      "alias" in (bad_eval.get("hint") or "").lower(),
                      (bad_eval.get("hint") or "")[:200])
        missing_table = expect_error("result_table_read", tag="nope1")
        checker.check("missing table gets hint",
                      "available tables" in (missing_table.get("hint") or "").lower(),
                      (missing_table.get("hint") or "")[:200])
        no_expr = expect_error("result_integrate", expressions=[], kind="volume")
        checker.check("empty expression list rejected",
                      no_expr.get("code") in ("no_expression", "comsol_error"),
                      str(no_expr.get("code")))

        # ----------------------------------------------------------- cleanup
        removed = expect_ok("dataset_remove", tag="cpl1")
        checker.check("dataset_remove works", "cpl1" not in removed["datasets"],
                      str(removed["datasets"]))
        expect_ok("result_remove", tag="tbl1", kind="table")
        table_after = expect_ok("table_list")
        checker.check("result_remove removes table",
                      all(item.get("tag") != "tbl1" for item in table_after["tables"]),
                      str([item.get("tag") for item in table_after["tables"]]))

        # ------------------------------------ 2D model: dimension-aware mapping
        print("\n[13] 2D model: dimension-aware evaluation mapping")
        model_2d = live.client.create("test_results_2d")
        comp_2d = model_2d.java.component().create("comp1", True)
        comp_2d.geom().create("geom1", 2)
        build_2d_started = time.time()
        build_heat_model_2d(model_2d)
        add_transient_study(model_2d)
        print(f"     2D model solved (stationary+transient) in "
              f"{time.time() - build_2d_started:.1f}s")
        app.models.model = model_2d

        datasets_2d = expect_ok("dataset_list")
        dataset_tags_2d = [item.get("tag") for item in datasets_2d["datasets"]]
        checker.check("2D model has solution datasets",
                      "dset1" in dataset_tags_2d and "dset2" in dataset_tags_2d,
                      str(dataset_tags_2d))

        # Bug repro 1: min/max over a 2D transient dataset (must be Surface family).
        minmax_2d = expect_ok("result_minmax", expressions=["T"], kind="volume",
                              dataset="dset2")
        checker.check("2D minmax space_dim", minmax_2d.get("space_dim") == 2,
                      str(minmax_2d.get("space_dim")))
        checker.check("2D minmax maps to Surface family",
                      minmax_2d["results"]["max"]["type"] == "MaxSurface"
                      and minmax_2d["results"]["min"]["type"] == "MinSurface",
                      str({key: value["type"]
                           for key, value in minmax_2d["results"].items()}))
        minmax_series = [minmax_2d["results"]["max"]["value"],
                         minmax_2d["results"]["min"]["value"]]

        def _series_finite(value) -> bool:
            if isinstance(value, list):
                return bool(value) and all(_finite(item) for item in value)
            return _finite(value)

        checker.check("2D minmax values finite",
                      all(_series_finite(item) for item in minmax_series),
                      str(minmax_series)[:300])

        # Bug repro 2: no explicit dataset (previously failed on selection.all()).
        minmax_default = expect_ok("result_minmax", expressions=["T"], kind="volume")
        checker.check("2D default-dataset minmax succeeds",
                      minmax_default["results"]["max"]["type"] == "MaxSurface"
                      and _series_finite(minmax_default["results"]["max"]["value"]),
                      str(minmax_default["results"]["max"])[:250])

        integral_2d = expect_ok("result_integrate", expressions=["T"], kind="volume",
                                dataset="dset2")
        checker.check("2D domain integral maps to IntSurface",
                      integral_2d["eval_type"] == "IntSurface"
                      and integral_2d.get("space_dim") == 2,
                      f"{integral_2d['eval_type']} space_dim={integral_2d.get('space_dim')}")
        integral_series = integral_2d["rows"][0]
        checker.check("2D domain integral series positive",
                      len(integral_series) == 4
                      and all(_finite(value) and value > 0 for value in integral_series),
                      str(integral_series))

        average_2d = expect_ok("result_average", expressions=["T"], kind="volume",
                               dataset="dset2")
        checker.check("2D domain average maps to AvSurface",
                      average_2d["eval_type"] == "AvSurface",
                      str(average_2d["eval_type"]))
        checker.check("2D domain average finite in range",
                      all(280.0 < float(value) < 700.0 for value in average_2d["rows"][0]),
                      str(average_2d["rows"][0]))

        boundary_2d = expect_ok("result_integrate", expressions=["T"], kind="surface",
                                dataset="dset2")
        checker.check("2D boundary integral maps to IntLine",
                      boundary_2d["eval_type"] == "IntLine",
                      str(boundary_2d["eval_type"]))
        checker.check("2D boundary integral finite positive",
                      all(_finite(value) and value > 0 for value in boundary_2d["rows"][0]),
                      str(boundary_2d["rows"][0]))

        stddev_2d = expect_ok("result_stddev", expressions=["T"], kind="volume",
                              dataset="dset2")
        checker.check("2D stddev maps to StdDevSurface",
                      stddev_2d["eval_type"] == "StdDevSurface",
                      str(stddev_2d["eval_type"]))
        checker.check("2D stddev finite",
                      all(_finite(value) for value in stddev_2d["rows"][0]),
                      str(stddev_2d["rows"][0]))

        # Bug repro 3: result_eval_all_solutions with a 2D dataset.
        all_solutions_2d = expect_ok("result_eval_all_solutions", expressions=["T"],
                                     eval_type="average", kind="volume", dataset="dset2")
        checker.check("2D all-solutions count", all_solutions_2d.get("n_solutions") == 4,
                      str(all_solutions_2d.get("n_solutions")))
        checker.check("2D all-solutions maps to AvSurface",
                      all_solutions_2d.get("eval_type") == "AvSurface",
                      str(all_solutions_2d.get("eval_type")))
        series_2d = (all_solutions_2d.get("rows") or [[]])[0]
        checker.check("2D all-solutions series increasing",
                      len(series_2d) == 4
                      and all(_finite(value) for value in series_2d)
                      and series_2d[0] < series_2d[-1], str(series_2d))

        generic_2d = expect_ok("result_evaluate", eval_type="av_volume",
                               expressions=["T"], dataset="dset2")
        checker.check("2D result_evaluate alias maps to AvSurface",
                      generic_2d.get("eval_type") == "AvSurface"
                      and generic_2d.get("space_dim") == 2,
                      f"{generic_2d.get('eval_type')} space_dim={generic_2d.get('space_dim')}")
        checker.check("2D result_evaluate values finite",
                      all(_finite(value) for value in (generic_2d.get("values") or [])),
                      str(generic_2d.get("values")))

        explicit_2d = expect_ok("result_evaluate", eval_type="AvSurface",
                                expressions=["T"], dataset="dset2")
        checker.check("explicit type string kept as-is",
                      explicit_2d.get("eval_type") == "AvSurface",
                      str(explicit_2d.get("eval_type")))

        measure_area = expect_ok("result_measure", kind="volume")
        checker.close("2D domain area", measure_area["value"], measure_area["units"],
                      0.005, 1e-9)
        checker.check("2D volume measure maps to MeasureSurface",
                      measure_area["eval_type"] == "MeasureSurface",
                      str(measure_area["eval_type"]))
        measure_perimeter = expect_ok("result_measure", kind="surface")
        checker.close("2D boundary length", measure_perimeter["value"],
                      measure_perimeter["units"], 0.3, 1e-9)
        checker.check("2D surface measure maps to MeasureLine",
                      measure_perimeter["eval_type"] == "MeasureLine",
                      str(measure_perimeter["eval_type"]))

    except Exception:  # noqa: BLE001
        checker.failures.append("fatal exception:\n" + traceback.format_exc())
    finally:
        if session_holder.get("live") is not None:
            try:
                session_holder["live"].__exit__(None, None, None)
            except Exception:
                pass

    elapsed = time.time() - started
    total = checker.passed + len(checker.failures)
    print("\n" + "=" * 72)
    print(f"checks: {checker.passed}/{total} passed, {len(checker.failures)} failed "
          f"({elapsed:.1f}s)")
    if checker.failures:
        print("FAIL")
        for failure in checker.failures:
            print("  - " + failure)
        return 1
    print(f"PASS  ({len(tools)} results tools, {checker.passed} assertions, {elapsed:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
