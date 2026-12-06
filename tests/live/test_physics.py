"""Live tests for the physics tools (``phys_*`` / ``multiphysics_*``).

Uses the shared live-test harness (a private isolated COMSOL 6.4 server, see
``tests/live/harness.py``) and drives the real MCP tool functions through a tiny
in-process fake MCP server, so every assertion exercises the exact code path an
MCP client would use.

Covers:
  * catalog validation + actionable errors for interface/feature types,
  * HeatTransfer: temperature / heat flux / convection / radiation / heat source
    conditions on a 3D block, property + selection readback,
  * SolidMechanics (fixed / prescribed displacement / load / roller + subfeature),
  * LaminarFlow, Electrostatics, ConductiveMedia, PressureAcoustics,
    ElectromagneticWavesFrequencyDomain, DilutedSpecies boundary conditions,
  * interface-level property groups,
  * multiphysics couplings: ThermalExpansion, NonIsothermalFlow,
    ElectromagneticHeating (+ invalid-type error, remove, properties).

Run:  python tests/live/test_physics.py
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

from harness import LiveSession  # noqa: E402  (must come after sys.path setup)

from comsol_mcp.config import load_settings  # noqa: E402
from comsol_mcp.core.jutil import jcast, jset  # noqa: E402
from comsol_mcp.tools import common as mcp_common  # noqa: E402
from comsol_mcp.tools import physics_tools  # noqa: E402


# ---------------------------------------------------------------------------
# Minimal MCP plumbing so the real tool functions can be called directly
# ---------------------------------------------------------------------------

class DirectExecutor:
    """Runs submitted callables inline (the live test is single-threaded)."""

    def call(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


class FakeModels:
    def __init__(self, model):
        self._model = model

    def set_model(self, model) -> None:
        self._model = model

    def get(self, ref=None):
        return self._model

    def list(self):
        return [{"name": self._model.name(), "current": True}]


class FakeServer:
    """Records tool functions exactly like mcp.MCPServer.add_tool()."""

    def __init__(self):
        self.tools = {}

    def add_tool(self, fn, *, name=None, title=None, description=None,
                 structured_output=False):
        self.tools[name or fn.__name__] = fn


def build_tools(live) -> tuple[dict, FakeModels]:
    settings = load_settings()
    models = FakeModels(live.model)
    app = mcp_common.App(
        settings=settings,
        session=None,  # not used: the harness owns the COMSOL client
        executor=DirectExecutor(),
        jobs=None,
        models=models,
    )
    mcp_common.APP = app
    server = FakeServer()
    physics_tools.register(server, app)
    return server.tools, models


def call(tools: dict, tool_name: str, **kwargs) -> dict:
    raw = tools[tool_name](**kwargs)
    data = json.loads(raw)
    return data


# ---------------------------------------------------------------------------
# Assertion helpers
# ---------------------------------------------------------------------------

def expect_ok(data: dict, label: str) -> dict:
    if not data.get("ok"):
        raise AssertionError(
            f"{label} failed: {json.dumps(data, ensure_ascii=False)[:2000]}")
    print(f"    [ok] {label}")
    return data


def expect_error(data: dict, label: str, code: str | None = None) -> dict:
    if data.get("ok"):
        raise AssertionError(f"{label} unexpectedly succeeded: {data}")
    if code and data.get("code") != code:
        raise AssertionError(
            f"{label}: expected code '{code}', got '{data.get('code')}': "
            f"{json.dumps(data, ensure_ascii=False)[:1200]}")
    print(f"    [ok] {label} -> {data.get('code')}")
    return data


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"    [ok] {message}")


# ---------------------------------------------------------------------------
# Raw-Java helpers for the structural solve regression
# (material / mesh / study / result evaluation, outside the physics module)
# ---------------------------------------------------------------------------

def _create_steel_material(comp) -> dict:
    """Create and assign an isotropic steel material (E=200 GPa, nu=0.3)."""
    mats = comp.material()
    material = mats.create("mat1", "Common")
    material.label("Steel")
    material.propertyGroup("def").set("density", "7850[kg/m^3]")
    model_group = material.materialmodel().create(
        "Enu", "Young's modulus and Poisson's ratio")
    model_group.set("E", "200[GPa]")
    model_group.set("nu", "0.3")
    material.selection().all()
    return {"tag": "mat1", "groups": [str(t) for t in material.propertyGroup().tags()]}


def _faces_at_x(comp, geom, x: float, tol: float = 1e-6) -> list[int]:
    """Boundary numbers whose bounding box lies in the plane X=x."""
    measure = comp.measure()
    selection = measure.selection()
    faces: list[int] = []
    for index in range(1, int(geom.getNBoundaries()) + 1):
        selection.geom(jcast(2))
        selection.set(jcast([index]))
        bbox = [float(v) for v in measure.getBoundingBox()]
        # COMSOL bbox order: xmin, xmax, ymin, ymax(, zmin, zmax)
        if abs(bbox[0] - x) <= tol and abs(bbox[1] - x) <= tol:
            faces.append(index)
    return faces


def _build_coarse_mesh(comp) -> dict:
    sequence = comp.mesh().create("mesh1", "geom1")
    sequence.autoMeshSize(6)  # predefined "coarse"
    sequence.run()
    return {"ok": True, "mesh": "mesh1", "n_elem": int(sequence.getNumElem())}


def _solve_stationary(model):
    jm = model.java
    tags = [str(t) for t in jm.study().tags()]
    if not tags:
        study = jm.study().create("std1")
        study.create("stat", "Stationary")
        study = jm.study("std1")
    else:
        study = jm.study(tags[0])
    study.run()
    return {"ok": True, "study": str(study.tag()),
            "solution_tags": [str(t) for t in jm.sol().tags()]}


def _interp(model, expressions: list[str], coords: list[float],
            tag: str = "ip1") -> list[float]:
    """Evaluate expressions at one point via the API-only Interp feature."""
    numerical = model.java.result().numerical()
    try:
        numerical.remove(tag)
    except Exception:
        pass
    feature = numerical.create(tag, "Interp")
    jset(feature, "expr", expressions)
    feature.set("data", "dset1")
    feature.setInterpolationCoordinates(jcast([[float(coords[row])]
                                               for row in range(len(coords))]))
    feature.run()
    return [float(v) for v in feature.getReal()[0]]


# ---------------------------------------------------------------------------
# Test body
# ---------------------------------------------------------------------------

def run_tests(live, tools: dict, models: FakeModels) -> None:
    jm = live.model.java
    comp = jm.component("comp1")
    geom = comp.geom("geom1")

    # ------------------------------------------------------------ geometry
    print("\n-- geometry setup --")
    block = geom.create("blk1", "Block")
    block.set("size", ["0.1", "0.1", "0.1"])
    geom.run()
    n_boundaries = geom.getNBoundaries()
    n_domains = geom.getNDomains()
    check(n_domains == 1 and n_boundaries == 6,
          f"3D block geometry: {n_domains} domain, {n_boundaries} boundaries")

    # named selection used by the selection tests
    jm.selection().create("bc_pair", "Explicit")
    named = jm.selection("bc_pair")
    named.geom("geom1", 2)
    named.set(jcast([1, 2]))
    check(len(list(named.entities())) == 2, "named boundary selection 'bc_pair'")

    # --------------------------------------------------------- phys_list/add
    print("\n-- phys_list / phys_add --")
    lst = expect_ok(call(tools, "phys_list"), "phys_list (empty)")
    check(lst.get("count") == 0, "no interfaces initially")

    bogus = expect_error(call(tools, "phys_add", type="HeatTransfr"),
                         "phys_add invalid interface type", code="unknown_interface_type")
    check("HeatTransfer" in (bogus.get("details", {}).get("suggestions") or []),
          "invalid interface type suggests HeatTransfer")

    created = expect_ok(call(tools, "phys_add", type="HeatTransfer", tag="ht",
                             label="Heat Transfer in Solids"), "phys_add HeatTransfer")
    check(created.get("type") == "HeatTransfer" and created.get("tag") == "ht",
          "HeatTransfer interface created with type/tag readback")
    check(created.get("space_dim") == 3, "HeatTransfer space_dim == 3")

    expect_error(call(tools, "phys_add", type="HeatTransfer", tag="ht"),
                 "phys_add duplicate tag", code="duplicate_tag")

    for gui_type, tag in (
        ("SolidMechanics", "solid"),
        ("LaminarFlow", "spf"),
        ("Electrostatics", "es"),
        ("ConductiveMedia", "ec"),
        ("PressureAcoustics", "acpr"),
        ("ElectromagneticWavesFrequencyDomain", "ewfd"),
        ("DilutedSpecies", "tds"),
    ):
        data = expect_ok(call(tools, "phys_add", type=gui_type, tag=tag),
                         f"phys_add {gui_type}")
        check(data.get("tag") == tag, f"{gui_type} tag == {tag}")

    listed = expect_ok(call(tools, "phys_list"), "phys_list (8 interfaces)")
    check(listed.get("count") == 8, f"phys_list count == {listed.get('count')}")

    info = expect_ok(call(tools, "phys_info", interface="ht"), "phys_info ht")
    check(any(group["tag"] == "EquationForm" for group in info.get("property_groups", [])),
          "phys_info exposes interface property groups")
    check(any(alias == "temperature" for alias in info.get("bc_aliases", {})),
          "phys_info exposes BC aliases")
    check(len(info.get("fields") or []) >= 1, "phys_info lists dependent variables")

    # ------------------------------------------------------- HeatTransfer BCs
    print("\n-- HeatTransfer boundary conditions (phys_add_bc) --")
    temp = expect_ok(call(tools, "phys_add_bc", interface="ht", bc="temperature",
                          selection=[1], properties={"T0": "400[K]"}),
                     "add_bc temperature on boundary 1")
    check(temp.get("feature_type") == "TemperatureBoundary", "temperature feature type")
    check(temp.get("entity_dim") == 2, "temperature entity_dim == 2")
    check(temp["selection"].get("entities") == [1], "temperature selection readback [1]")
    check(temp["properties"].get("T0") == "400[K]", "temperature T0 readback 400[K]")
    temp_tag = temp["tag"]

    hf = expect_ok(call(tools, "phys_add_bc", interface="ht", bc="heat_flux",
                        selection=[2], properties={"q0_input": "1e4[W/m^2]"}),
                   "add_bc heat_flux on boundary 2")
    check(hf.get("feature_type") == "HeatFluxBoundary", "heat_flux feature type")
    check(hf["properties"].get("q0_input") == "1e4[W/m^2]",
          "heat_flux q0_input readback")

    conv = expect_ok(call(tools, "phys_add_bc", interface="ht", bc="convection",
                          selection=[3],
                          properties={"h": "10[W/(m^2*K)]", "Text": "300[K]"}),
                     "add_bc convection on boundary 3")
    check(conv["properties"].get("HeatFluxType") == "ConvectiveHeatFlux",
          "convection prerequisite HeatFluxType applied")
    check(conv["properties"].get("h") == "10[W/(m^2*K)]", "convection h readback")
    check(conv["properties"].get("Text") == "300[K]", "convection external temp readback")

    rad = expect_ok(call(tools, "phys_add_bc", interface="ht", bc="radiation",
                         selection=[4],
                         properties={"epsilon": 0.8, "T_amb": "300[K]"}),
                    "add_bc radiation on boundary 4")
    check(rad.get("feature_type") == "SurfaceToAmbientRadiation", "radiation feature type")
    check(rad["properties"].get("epsilon_rad") == "0.8",
          "radiation emissivity readback (epsilon alias)")
    check(rad["properties"].get("Tamb") == "300[K]",
          "radiation ambient temperature readback (T_amb alias)")

    src = expect_ok(call(tools, "phys_add_bc", interface="ht", bc="heat_source",
                         selection="all", properties={"Q": "1e6[W/m^3]"}),
                    "add_bc heat_source on all domains")
    check(src.get("entity_dim") == 3, "heat source entity_dim == 3")
    check(src["properties"].get("Q0") == "1e6[W/m^3]",
          "heat source Q0 readback (Q alias)")
    check(src["selection"].get("n_entities") == 1, "heat source selects the 1 domain")

    setp = expect_ok(call(tools, "phys_set_property", interface="ht",
                          feature="init1", name="Tinit", value="310[K]"),
                     "phys_set_property init1.Tinit")
    check(setp["properties"].get("Tinit") == "310[K]", "initial temperature readback")

    props = expect_ok(call(tools, "phys_properties", interface="ht", feature=temp_tag),
                      "phys_properties temperature BC")
    check("T0" in props.get("properties", {}), "temperature BC lists property T0")

    bad_prop = expect_error(
        call(tools, "phys_set_property", interface="ht", feature=temp_tag,
             name="T_typo", value="1"),
        "phys_set_property invalid name", code="property_error")
    check(bool(bad_prop.get("details", {}).get("available")),
          "invalid property error lists available properties")

    sel = expect_ok(call(tools, "phys_get_selection", interface="ht", feature=temp_tag),
                    "phys_get_selection temperature BC")
    check(sel["selection"].get("entities") == [1], "get_selection entities [1]")

    named_sel = expect_ok(call(tools, "phys_set_selection", interface="ht",
                               feature=temp_tag, named="bc_pair"),
                          "phys_set_selection named selection")
    check(named_sel["selection"].get("named_selection") == "bc_pair",
          "named selection readback")
    check(sorted(named_sel["selection"].get("entities") or []) == [1, 2],
          "named selection resolves to entities [1,2]")

    all_sel = expect_ok(call(tools, "phys_set_selection", interface="ht",
                             feature=temp_tag, all_entities=True),
                        "phys_set_selection all boundaries")
    check(all_sel["selection"].get("n_entities") == 6, "all boundaries -> 6 entities")

    expect_ok(call(tools, "phys_set_selection", interface="ht", feature=temp_tag,
                   entities=[1, 2]), "phys_set_selection explicit [1,2]")

    # phys_toggle_feature (regression: UnboundLocalError on the ``active`` closure)
    toggled_off = expect_ok(call(tools, "phys_toggle_feature", interface="ht",
                                 feature=temp_tag, active=False),
                            "phys_toggle_feature active=False")
    check(toggled_off.get("active") is False, "toggle active=False readback")
    listed_off = expect_ok(call(tools, "phys_list_features", interface="ht"),
                           "phys_list_features after disable")
    temp_entry = next(feature for feature in listed_off["features"]
                      if feature["tag"] == temp_tag)
    check(temp_entry.get("active") is False, "disabled feature shows active=false")
    flipped = expect_ok(call(tools, "phys_toggle_feature", interface="ht",
                             feature=temp_tag),
                        "phys_toggle_feature None (flip)")
    check(flipped.get("active") is True, "toggled feature flips back to active=true")
    re_enabled = expect_ok(call(tools, "phys_toggle_feature", interface="ht",
                                feature=temp_tag, active=True),
                           "phys_toggle_feature active=True")
    check(re_enabled.get("active") is True, "explicit active=True readback")

    # generic feature creation and removal
    generic = expect_ok(call(tools, "phys_add_feature", interface="ht",
                             feature_type="HeatSource", entity_dim=3,
                             selection="all", properties={"Q0": "5e5[W/m^3]"}),
                        "phys_add_feature generic HeatSource")
    check(generic["properties"].get("Q0") == "5e5[W/m^3]",
          "generic feature property readback")
    expect_ok(call(tools, "phys_remove_feature", interface="ht",
                   feature=generic["tag"]), "phys_remove_feature generic HeatSource")

    named_feature = expect_ok(
        call(tools, "phys_add_feature", interface="ht",
             feature_type="TemperatureBoundary", entity_dim=2,
             named_selection="bc_pair"),
        "phys_add_feature with named selection")
    check(named_feature["feature"].get("named_selection") == "bc_pair",
          "add_feature named selection readback")
    check(sorted(named_feature["feature"].get("entities") or []) == [1, 2],
          "add_feature named selection resolves to [1,2]")
    expect_ok(call(tools, "phys_remove_feature", interface="ht",
                   feature=named_feature["tag"]),
              "phys_remove_feature named-selection feature")

    bad_feature = expect_error(
        call(tools, "phys_add_feature", interface="ht",
             feature_type="TemperatureBoundry", entity_dim=2),
        "phys_add_feature invalid type", code="unknown_feature_type")
    check("TemperatureBoundary" in (bad_feature.get("details", {}).get("suggestions") or []),
          "invalid feature type suggests TemperatureBoundary")

    feat_list = expect_ok(call(tools, "phys_list_features", interface="ht"),
                          "phys_list_features ht")
    types = {feature["type"] for feature in feat_list["features"]}
    check({"TemperatureBoundary", "HeatFluxBoundary", "SurfaceToAmbientRadiation",
           "HeatSource", "init"} <= types,
          f"phys_list_features sees added feature types ({len(types)} types)")
    tree = expect_ok(call(tools, "phys_features", interface="ht"), "phys_features ht")
    check(tree.get("count", 0) >= 8, "phys_features tree non-trivial")

    # sub-feature creation (Plasticity under the SolidMechanics LinearElasticModel)
    sub = expect_ok(call(tools, "phys_add_feature", interface="solid",
                         feature_type="Plasticity", parent="lemm1", entity_dim=3),
                    "phys_add_feature sub-feature Plasticity under lemm1")
    check(sub.get("feature", {}).get("type") == "Plasticity",
          "sub-feature type readback Plasticity")
    solid_tree = expect_ok(call(tools, "phys_features", interface="solid"), "phys_features solid")
    lemm = next(node for node in solid_tree["features"] if node["tag"] == "lemm1")
    check(any(child["type"] == "Plasticity" for child in lemm.get("children", [])),
          "sub-feature nested under LinearElasticModel in tree")
    expect_ok(call(tools, "phys_remove_feature", interface="solid", feature=sub["tag"]),
              "phys_remove_feature sub-feature")

    # --------------------------------------------------- SolidMechanics BCs
    print("\n-- SolidMechanics boundary conditions --")
    expect_ok(call(tools, "phys_add_bc", interface="solid", bc="fixed",
                   selection=[1]), "add_bc fixed on boundary 1")
    disp = expect_ok(call(tools, "phys_add_bc", interface="solid",
                          bc="prescribed_displacement", selection=[2],
                          properties={"U0": ["0.01[mm]", "0", "0"]}),
                     "add_bc prescribed_displacement on boundary 2")
    check(disp.get("feature_type") == "Displacement2", "prescribed displacement feature type")
    check(disp["properties"].get("U0") == ["0.01[mm]", "0", "0"],
          "prescribed displacement U0 vector readback")
    check(disp["properties"].get("Direction") == ["prescribed"] * 3,
          "prescribed displacement Direction vector readback")
    load = expect_ok(call(tools, "phys_add_bc", interface="solid", bc="boundary_load",
                          selection=[3],
                          properties={"F": ["1e6[N/m^2]", "0", "0"]}),
                     "add_bc boundary_load on boundary 3")
    # COMSOL 6.4: 'F' on a BoundaryLoad is only the DERIVED resultant force;
    # the alias must map the user's F to the real ForceArea input property
    # 'forceReferenceArea' (verified against the demo-model corpus + a real solve).
    check(load["properties"].get("forceType") == "ForceArea",
          "boundary load prerequisite forceType=ForceArea")
    check(load["properties"].get("forceReferenceArea") == ["1e6[N/m^2]", "0", "0"],
          "boundary load applies forceReferenceArea vector (F alias)")

    total_load = expect_ok(call(tools, "phys_add_bc", interface="solid",
                                bc="boundary_load", selection=[5],
                                properties={"total_force": ["1e6[N]", "0", "0"]}),
                           "add_bc boundary_load total force on boundary 5")
    check(total_load["properties"].get("forceType") == "TotalForce",
          "total_force input selects forceType=TotalForce")
    check(total_load["properties"].get("force") == ["1e6[N]", "0", "0"],
          "total_force input writes real 'force' property")

    pressure = expect_ok(call(tools, "phys_add_bc", interface="solid",
                              bc="pressure_load", selection=[6],
                              properties={"pressure": "1e8[Pa]"}),
                         "add_bc pressure_load on boundary 6")
    check(pressure["properties"].get("forceType") == "FollowerPressure",
          "pressure_load selects forceType=FollowerPressure")
    check(pressure["properties"].get("pressure") == "1e8[Pa]",
          "pressure_load writes 'pressure' property")

    expect_error(call(tools, "phys_add_bc", interface="solid", bc="boundary_load",
                      selection=[5],
                      properties={"F": ["1e6", "0", "0"],
                                  "pressure": "1e5"}),
                 "boundary_load conflicting load inputs", code="conflicting_bc_inputs")

    body = expect_ok(call(tools, "phys_add_bc", interface="solid", bc="body_load",
                          selection="all",
                          properties={"F": ["1e6[N/m^3]", "0", "0"]}),
                     "add_bc body_load on all domains")
    check(body.get("entity_dim") == 3, "body load entity_dim == 3")
    check(body["properties"].get("forceReferenceVolume") == ["1e6[N/m^3]", "0", "0"],
          "body load applies forceReferenceVolume vector (F alias)")
    check(body["properties"].get("forceType") == "ForceVolume",
          "body load prerequisite forceType=ForceVolume")
    expect_ok(call(tools, "phys_add_bc", interface="solid", bc="roller",
                   selection=[4]), "add_bc roller on boundary 4")

    # ------------------------------------------------------ LaminarFlow BCs
    print("\n-- LaminarFlow boundary conditions --")
    inlet = expect_ok(call(tools, "phys_add_bc", interface="spf", bc="inlet",
                           selection=[1], properties={"U0": "0.01[m/s]"}),
                      "add_bc inlet on boundary 1")
    check(inlet["properties"].get("U0in") == "0.01[m/s]",
          "inlet U0in readback (U0 alias)")
    outlet = expect_ok(call(tools, "phys_add_bc", interface="spf", bc="outlet",
                            selection=[2], properties={"p0": "0[Pa]"}),
                       "add_bc outlet on boundary 2")
    check(outlet["properties"].get("p0") == "0[Pa]", "outlet p0 readback")
    expect_ok(call(tools, "phys_add_bc", interface="spf", bc="wall", selection=[3]),
              "add_bc wall on boundary 3")

    # ------------------------------------------------------ Electrostatics
    print("\n-- Electrostatics boundary conditions --")
    expect_ok(call(tools, "phys_add_bc", interface="es", bc="ground",
                   selection=[1]), "add_bc ground on boundary 1")
    epot = expect_ok(call(tools, "phys_add_bc", interface="es",
                          bc="electric_potential", selection=[2],
                          properties={"V": "10[V]"}),
                     "add_bc electric_potential on boundary 2")
    check(epot["properties"].get("V0") == "10[V]", "electric potential V0 readback (V alias)")
    charge = expect_ok(call(tools, "phys_add_bc", interface="es",
                            bc="surface_charge", selection=[3],
                            properties={"rho_s": "1e-6[C/m^2]"}),
                       "add_bc surface_charge on boundary 3")
    check(charge["properties"].get("rhoqs") == "1e-6[C/m^2]",
          "surface charge density readback (rho_s alias)")

    # ------------------------------------------- ConductiveMedia (currents)
    print("\n-- ConductiveMedia (electric currents) boundary conditions --")
    term = expect_ok(call(tools, "phys_add_bc", interface="ec", bc="terminal",
                          selection=[1],
                          properties={"TerminalType": "Voltage", "V0": "1[V]"}),
                     "add_bc terminal on boundary 1")
    check(term["properties"].get("V0") == "1[V]", "terminal V0 readback")
    expect_ok(call(tools, "phys_add_bc", interface="ec", bc="ground",
                   selection=[2]), "add_bc ground on boundary 2")

    # ----------------------------------------------------- PressureAcoustics
    print("\n-- PressureAcoustics boundary conditions --")
    expect_ok(call(tools, "phys_add_bc", interface="acpr", bc="sound_hard",
                   selection=[1]), "add_bc sound_hard on boundary 1")
    nvel = expect_ok(call(tools, "phys_add_bc", interface="acpr",
                          bc="normal_velocity", selection=[2],
                          properties={"vn": "0.001[m/s]"}),
                     "add_bc normal_velocity on boundary 2")
    check(nvel["properties"].get("nvel") == "0.001[m/s]",
          "normal velocity nvel readback (vn alias)")
    imp = expect_ok(call(tools, "phys_add_bc", interface="acpr", bc="impedance",
                         selection=[3], properties={"Z": "400[Pa*s/m]"}),
                    "add_bc impedance on boundary 3")
    check(imp["properties"].get("Zn") == "400[Pa*s/m]", "impedance Zn readback (Z alias)")

    # --------------------------------------------------- electromagnetic waves
    print("\n-- ElectromagneticWavesFrequencyDomain boundary conditions --")
    pec = expect_ok(call(tools, "phys_add_bc", interface="ewfd", bc="pec",
                         selection=[1]), "add_bc pec on boundary 1")
    check(pec.get("feature_type") == "PerfectElectricConductor", "PEC feature type")
    expect_ok(call(tools, "phys_add_bc", interface="ewfd", bc="pmc", selection=[2]),
              "add_bc pmc on boundary 1/2")
    port = expect_ok(call(tools, "phys_add_bc", interface="ewfd", bc="port",
                          selection=[3], properties={"Pin": "1[W]"}),
                     "add_bc port on boundary 3")
    check(port.get("feature_type") == "Port", "port feature type")
    expect_ok(call(tools, "phys_add_bc", interface="ewfd", bc="scattering",
                   selection=[4]), "add_bc scattering on boundary 4")

    # --------------------------------------------------------- DilutedSpecies
    print("\n-- DilutedSpecies boundary conditions --")
    conc = expect_ok(call(tools, "phys_add_bc", interface="tds", bc="concentration",
                          selection=[1], properties={"c": "1[mol/m^3]"}),
                     "add_bc concentration on boundary 1")
    check(conc["properties"].get("c0") == "1[mol/m^3]",
          "concentration c0 readback (c alias)")
    inflow = expect_ok(call(tools, "phys_add_bc", interface="tds", bc="inflow",
                            selection=[2], properties={"c0": "2[mol/m^3]"}),
                       "add_bc inflow on boundary 2")
    check(inflow["properties"].get("c0") == "2[mol/m^3]", "inflow c0 readback")
    expect_ok(call(tools, "phys_add_bc", interface="tds", bc="outflow",
                   selection=[3]), "add_bc outflow on boundary 3")
    expect_ok(call(tools, "phys_add_bc", interface="tds", bc="no_flux",
                   selection=[4]), "add_bc no_flux on boundary 4")
    tinit = expect_ok(call(tools, "phys_set_property", interface="tds",
                           feature="init1", name="initc", value="0.5[mol/m^3]"),
                      "phys_set_property tds initial concentration")
    check(tinit["properties"].get("initc") == "0.5[mol/m^3]",
          "tds initial concentration readback")

    # ------------------------------------------- interface-level properties
    print("\n-- interface-level property groups --")
    groups = expect_ok(call(tools, "phys_interface_properties", interface="ht"),
                       "phys_interface_properties ht")
    check(groups.get("count", 0) >= 5, f"ht property groups: {groups.get('count')}")
    check(any(group["tag"] == "EquationForm" for group in groups["groups"]),
          "EquationForm group present")
    tref = expect_ok(call(tools, "phys_set_interface_property", interface="ht",
                          name="Tref", value="300[K]", group="PhysicalModelProperty"),
                     "phys_set_interface_property Tref")
    check(tref["properties"].get("Tref") == "300[K]",
          "interface property Tref readback 300[K]")

    # ------------------------------------------------------- catalog helpers
    print("\n-- catalog helpers --")
    ftypes = call(tools, "phys_feature_types", interface="HeatTransfer", dimension=3)
    expect_ok(ftypes, "phys_feature_types HeatTransfer 3D")
    names = {item["type"] for item in ftypes["features"]}
    check({"TemperatureBoundary", "HeatFluxBoundary", "HeatSource"} <= names,
          f"3D HeatTransfer feature catalog ({len(names)} types)")
    searched = call(tools, "phys_feature_types", interface="HeatTransfer",
                    query="radiation")
    expect_ok(searched, "phys_feature_types query=radiation")
    check(any("Radiation" in item["type"] for item in searched["features"]),
          "feature catalog query filter works")
    icat = call(tools, "phys_interfaces_catalog", dimension=3, query="heat")
    expect_ok(icat, "phys_interfaces_catalog query=heat")
    check(icat.get("count", 0) > 0, "physics interface catalog search returns results")

    # ---------------------------------------------------- remove/rename tools
    print("\n-- remove / rename --")
    expect_ok(call(tools, "phys_remove", interface="ec"), "phys_remove ConductiveMedia")
    after_remove = expect_ok(call(tools, "phys_list"), "phys_list after remove")
    check(all(item["tag"] != "ec" for item in after_remove["interfaces"]),
          "removed interface no longer listed")
    renamed = expect_ok(call(tools, "phys_rename", interface="acpr",
                             new_label="Acoustics"), "phys_rename acpr")
    check(renamed.get("label") == "Acoustics", "renamed label readback")

    # ------------------------------------------------------- multiphysics
    print("\n-- multiphysics couplings --")
    mp = expect_ok(call(tools, "multiphysics_list"), "multiphysics_list (empty)")
    check(mp.get("count") == 0, "no couplings initially")

    te = expect_ok(call(tools, "multiphysics_add", type="ThermalExpansion",
                        tag="te1"), "multiphysics_add ThermalExpansion")
    check(te.get("type") == "ThermalExpansion", "ThermalExpansion type readback")

    nitf = expect_ok(call(tools, "multiphysics_add", type="NonIsothermalFlow",
                          tag="nitf1"), "multiphysics_add NonIsothermalFlow")
    check(nitf.get("type") == "NonIsothermalFlow", "NonIsothermalFlow type readback")

    emh = expect_ok(call(tools, "multiphysics_add", type="ElectromagneticHeating",
                         tag="emh1"), "multiphysics_add ElectromagneticHeating")
    check(emh.get("type") == "ElectromagneticHeating", "ElectromagneticHeating type readback")

    bad_cpl = expect_error(
        call(tools, "multiphysics_add", type="ThermalStress", tag="ts1"),
        "multiphysics_add invalid coupling type", code="coupling_create_failed")
    check("ThermalExpansion" in (bad_cpl.get("details", {}).get("suggestions") or []),
          "invalid coupling suggests ThermalExpansion")

    listed_mp = expect_ok(call(tools, "multiphysics_list"), "multiphysics_list (3)")
    check(listed_mp.get("count") == 3, f"3 couplings listed: {listed_mp.get('count')}")

    te_props = expect_ok(call(tools, "multiphysics_properties", coupling="te1"),
                         "multiphysics_properties te1")
    check("Heat_physics" in te_props.get("properties", {})
          and "Solid_physics" in te_props.get("properties", {}),
          "ThermalExpansion exposes Heat_physics / Solid_physics inputs")

    set_te = expect_ok(call(tools, "multiphysics_set_property", coupling="te1",
                            name="InputType", value="SecantCoefficient"),
                       "multiphysics_set_property te1.InputType")
    check(set_te["properties"].get("InputType") == "SecantCoefficient",
          "coupling property InputType readback")

    feats_mp = expect_ok(call(tools, "multiphysics_get_features", coupling="te1"),
                         "multiphysics_get_features te1")
    check(feats_mp.get("count") == 1, "multiphysics_get_features returns the coupling")
    check(isinstance(feats_mp["multiphysics"][0].get("children"), list),
          "coupling children structure returned")

    # parent-specific sub-features are rejected with an actionable error
    bad_sub = expect_error(
        call(tools, "multiphysics_add_feature", coupling="te1",
             feature_type="Plasticity"),
        "multiphysics_add_feature rejects parent-specific sub-feature",
        code="coupling_feature_create_failed")
    check("sub-feature" in (bad_sub.get("error") or ""),
          "coupling sub-feature error is actionable")

    expect_ok(call(tools, "multiphysics_remove", coupling="nitf1"),
              "multiphysics_remove nitf1")
    listed_mp = expect_ok(call(tools, "multiphysics_list"), "multiphysics_list (2)")
    check(listed_mp.get("count") == 2, "coupling removed from list")
    check(all(item["tag"] != "nitf1" for item in listed_mp["multiphysics"]),
          "removed coupling no longer listed")

    # final consistency: every created interface has features
    final = expect_ok(call(tools, "phys_list"), "final phys_list")
    for item in final["interfaces"]:
        check(item["n_features"] >= 1,
              f"interface {item['tag']} has {item['n_features']} feature(s)")

    # ==================================================================
    # Structural solve regression (BUG 2: BoundaryLoad property mapping)
    # ==================================================================
    # COMSOL 6.4's BoundaryLoad exposes 'F' = *derived* resultant force; the real
    # ForceArea input property is 'forceReferenceArea'. Without that mapping the
    # solve reports success but the displacement is identically zero.
    # Geometry matches the QA repro: 0.1 x 0.02 x 0.02 block, E=200 GPa,
    # fixed at x=0, traction F=[1e8,0,0] N/m^2 at x=0.1.
    print("\n-- structural solve regression (SolidMechanics + boundary load) --")
    struct_model = live.client.create("test_physics_struct")
    s_comp = struct_model.java.component().create("comp1", True)
    s_geom = s_comp.geom().create("geom1", 3)
    s_geom.create("blk1", "Block").set("size", ["0.1", "0.02", "0.02"])
    s_geom.run()
    models.set_model(struct_model)  # the tool layer now drives the new model
    material_info = _create_steel_material(s_comp)
    check({"def", "Enu"} <= set(material_info["groups"]),
          "structural model: steel material with def+Enu groups assigned")

    expect_ok(call(tools, "phys_add", type="SolidMechanics", tag="solid"),
              "structural model: phys_add SolidMechanics")
    left_faces = _faces_at_x(s_comp, s_geom, 0.0)
    right_faces = _faces_at_x(s_comp, s_geom, 0.1)
    check(len(left_faces) == 1 and len(right_faces) == 1,
          f"structural model: x=0 face={left_faces}, x=0.1 face={right_faces}")
    expect_ok(call(tools, "phys_add_bc", interface="solid", bc="fixed",
                   selection=[left_faces[0]]),
              "structural model: fixed constraint at x=0")
    load = expect_ok(call(tools, "phys_add_bc", interface="solid",
                          bc="boundary_load", selection=[right_faces[0]],
                          properties={"F": ["1e8", "0", "0"]}),
                     "structural model: boundary load F=[1e8,0,0] N/m^2 at x=0.1")
    check(load["properties"].get("forceReferenceArea") == ["1e8", "0", "0"],
          "structural: load written to forceReferenceArea (real input property)")
    load_tag = load["tag"]
    mesh_info = expect_ok(_build_coarse_mesh(s_comp),
                          "structural model: coarse mesh")
    check(mesh_info["n_elem"] > 0,
          f"structural model: mesh has {mesh_info['n_elem']} elements")
    expect_ok(_solve_stationary(struct_model), "structural model: stationary solve")

    loaded = _interp(struct_model, ["u", "v", "w", "solid.mises"],
                     [0.0999, 0.01, 0.01], tag="ip_loaded")
    center = _interp(struct_model, ["u", "v", "w", "solid.mises"],
                     [0.05, 0.01, 0.01], tag="ip_center")
    # analytic estimate for a uniaxial bar: u_x(face) ~ sigma*L/E = 5e-5 m
    check(loaded[0] > 0, f"structural: load u_x(loaded face) = {loaded[0]:.6g} m > 0")
    check(center[0] > 0, f"structural: load u_x(center) = {center[0]:.6g} m > 0")
    check(loaded[3] > 0, f"structural: load mises(loaded face) = {loaded[3]:.6g} Pa > 0")
    check(center[3] > 0, f"structural: load mises(center) = {center[3]:.6g} Pa > 0")
    check(3e-5 < loaded[0] < 7e-5,
          f"structural: u_x(loaded face) = {loaded[0]:.6g} m near analytic 5e-5 m")
    check(5e7 < loaded[3] < 2e8,
          f"structural: mises(loaded face) = {loaded[3]:.6g} Pa near 1e8 Pa")
    print(f"    boundary load F=[1e8,0,0] N/m^2: "
          f"u_x(loaded face)={loaded[0]:.6g} m, u_x(center)={center[0]:.6g} m, "
          f"von Mises(loaded face)={loaded[3]:.6g} Pa, "
          f"von Mises(center)={center[3]:.6g} Pa")

    # pressure_load alias: disable the traction, apply 1e8 Pa normal pressure
    toggled = expect_ok(call(tools, "phys_toggle_feature", interface="solid",
                             feature=load_tag, active=False),
                        "structural: disable boundary load")
    check(toggled.get("active") is False, "structural: load feature disabled")
    pressure = expect_ok(call(tools, "phys_add_bc", interface="solid",
                              bc="pressure_load", selection=[right_faces[0]],
                              properties={"pressure": "1e8"}),
                         "structural model: pressure_load 1e8 Pa at x=0.1")
    check(pressure["properties"].get("forceType") == "FollowerPressure",
          "structural: pressure_load selects forceType=FollowerPressure")
    expect_ok(_solve_stationary(struct_model), "structural model: stationary solve (pressure)")
    pressed = _interp(struct_model, ["u", "v", "w", "solid.mises"],
                      [0.0999, 0.01, 0.01], tag="ip_pressed")
    check(pressed[0] < 0,
          f"structural: pressure u_x(loaded face) = {pressed[0]:.6g} m < 0 (inward)")
    check(pressed[3] > 0,
          f"structural: pressure mises = {pressed[3]:.6g} Pa > 0")
    check(abs(abs(pressed[0]) - abs(loaded[0])) < 0.2 * abs(loaded[0]),
          "structural: pressure displacement magnitude matches traction case")
    print(f"    pressure_load 1e8 Pa: u_x(loaded face)={pressed[0]:.6g} m, "
          f"von Mises={pressed[3]:.6g} Pa")

    # total_force input: 4e4 N on the 4e-4 m^2 face == 1e8 N/m^2 traction
    toggled = expect_ok(call(tools, "phys_toggle_feature", interface="solid",
                             feature=pressure["tag"], active=False),
                        "structural: disable pressure load")
    check(toggled.get("active") is False, "structural: pressure feature disabled")
    total = expect_ok(call(tools, "phys_add_bc", interface="solid",
                           bc="boundary_load", selection=[right_faces[0]],
                           properties={"total_force": ["4e4[N]", "0", "0"]}),
                      "structural model: total_force 4e4 N at x=0.1")
    check(total["properties"].get("forceType") == "TotalForce",
          "structural: total_force selects forceType=TotalForce")
    expect_ok(_solve_stationary(struct_model), "structural model: stationary solve (total force)")
    total_result = _interp(struct_model, ["u", "v", "w", "solid.mises"],
                           [0.0999, 0.01, 0.01], tag="ip_total")
    check(total_result[0] > 0,
          f"structural: total_force u_x(loaded face) = {total_result[0]:.6g} m > 0")
    check(abs(total_result[0] - loaded[0]) < 0.2 * abs(loaded[0]),
          "structural: total_force displacement matches traction case")
    print(f"    total_force 4e4 N: u_x(loaded face)={total_result[0]:.6g} m, "
          f"von Mises={total_result[3]:.6g} Pa")

    # prescribed displacement (phys_toggle_feature must disable the total force too)
    toggled = expect_ok(call(tools, "phys_toggle_feature", interface="solid",
                             feature=total["tag"], active=False),
                        "structural: disable total-force load")
    check(toggled.get("active") is False, "structural: total-force feature disabled")
    expect_ok(call(tools, "phys_add_bc", interface="solid",
                   bc="prescribed_displacement", selection=[right_faces[0]],
                   properties={"U0": ["1e-4", "0", "0"]}),
              "structural model: prescribed displacement 1e-4 m at x=0.1")
    expect_ok(_solve_stationary(struct_model), "structural model: stationary solve (disp)")
    disp = _interp(struct_model, ["u", "v", "w", "solid.mises"],
                   [0.05, 0.01, 0.01], tag="ip_disp")
    check(abs(disp[0] - 5e-5) < 2e-5,
          f"structural: prescribed-displacement u_x(center) = {disp[0]:.6g} m ~ 5e-5")
    check(disp[3] > 0,
          f"structural: prescribed-displacement mises(center) = {disp[3]:.6g} Pa > 0")
    print(f"    prescribed displacement 1e-4 m: u_x(center)={disp[0]:.6g} m, "
          f"von Mises(center)={disp[3]:.6g} Pa")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    t0 = time.time()
    try:
        with LiveSession("physics") as live:
            print(f"connected to COMSOL in {live.connect_time:.1f}s "
                  f"(mode={getattr(live, 'mode', '?')})")
            tools, models = build_tools(live)
            print(f"registered {len(tools)} physics tools")
            assert "phys_add_bc" in tools and "multiphysics_add" in tools
            run_tests(live, tools, models)
    except Exception:
        traceback.print_exc()
        print(f"\nFAIL in {time.time() - t0:.1f}s")
        return 1
    elapsed = time.time() - t0
    print(f"\nPASS in {elapsed:.1f}s")
    if elapsed > 120:
        print("WARNING: live test exceeded the 120 s budget")
    return 0


if __name__ == "__main__":
    sys.exit(main())
