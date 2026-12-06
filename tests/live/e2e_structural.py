"""L3 workflow B: 3D structural statics, end-to-end through MCP tools only.

Cantilever-style block 0.1 x 0.02 x 0.02 m, E=200 GPa, nu=0.3:
  * fixed constraint on the x=0 face,
  * boundary load on the x=L face (uniform axial stress) OR prescribed axial
    displacement as a robust fallback,
  * FreeTet mesh, stationary solve, displacement/stress evaluation, PNG plot.

Analytic checks: u_x(tip) = sigma*L/E for the load case, or the prescribed value
for the displacement case; von Mises ~ axial stress.

Run:  python tests/live/e2e_structural.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import (  # noqa: E402
    E2E, E2EFailure, WORK, check_file, check_png, dig, field_value,
    pick_boundary, save_and_reload, scalar_value, to_float,
)

OUT = WORK / "structural"

LX, LY, LZ = 0.1, 0.02, 0.02
E = 200e9             # Pa
TRACTION = 2.5e7      # N/m^2 force per reference area on the x=L face
AREA = LY * LZ        # 4e-4 m^2
SIGMA = TRACTION      # uniform axial stress
U_ANALYTIC = TRACTION / E * LX   # 1.25e-5 m


async def scenario(e: E2E) -> None:
    await e.connect(cores=2)

    print("\n== model + geometry ==")
    await e.call("model_create", {"name": "E2E_Struct", "dimension": 3})
    await e.call("parameter_set", {"values": {
        "Lx": f"{LX}[m]", "Ly": f"{LY}[m]", "Lz": f"{LZ}[m]",
        "sig": f"{TRACTION}[N/m^2]", "E0": f"{E/1e9}[GPa]"}})
    await e.call("geom_primitive", {"kind": "Block", "tag": "blk1",
                                    "size": ["Lx", "Ly", "Lz"], "pos": [0, 0, 0]})
    await e.call("geom_build")
    stats = await e.call("geom_stats")
    e.check("geometry built", dig(stats, "counts", "n_domains") == 1,
            f"counts={stats.get('counts')}")
    left = await pick_boundary(e, "x", 0.0)
    right = await pick_boundary(e, "x", LX)
    e.check("left/right boundary ids", left is not None and right is not None,
            f"left={left} right={right}")
    if left is None or right is None:
        raise E2EFailure("could not identify boundary ids")

    print("\n== material ==")
    await e.call("mat_create", {
        "name": "E2E Steel", "tag": "mat1",
        "properties": {"density": "7850[kg/m^3]"},
        "groups": {"Enu": {"E": "E0", "nu": "0.3"}},
        "all_domains": True})
    props = await e.call("mat_properties", {"tag": "mat1"})
    e.check("material Enu group", "Enu" in str(props.get("properties") or props),
            f"groups={list((props.get('properties') or {}))[:6]}")

    print("\n== physics ==")
    await e.call("phys_add", {"type": "SolidMechanics", "tag": "solid"})
    await e.call("phys_add_bc", {"interface": "solid", "bc": "fixed",
                                 "selection": [left]})
    # Boundary load through the *public alias contract*: F = traction [N/m^2].
    # (physics-tools fix: the alias maps F -> COMSOL's real input property
    # `forceReferenceArea`; COMSOL 6.4's `F` feature property is only the
    # derived resultant and does not apply a load.)
    load = await e.call("phys_add_bc", {"interface": "solid", "bc": "boundary_load",
                                        "selection": [right],
                                        "properties": {"F": ["sig", "0", "0"]}},
                        required=False)
    load_ok = bool(load.get("ok"))
    applied = load.get("properties") if load_ok else {}
    if not load_ok:
        print("  [..] traction alias rejected; trying total-force form")
        load = await e.call("phys_add_bc", {
            "interface": "solid", "bc": "boundary_load", "selection": [right],
            "properties": {"total_force": [f"{TRACTION * AREA}[N]", "0", "0"]}},
            required=False)
        load_ok = bool(load.get("ok"))
        applied = load.get("properties") if load_ok else {}
    if not load_ok:
        print("  [..] boundary_load rejected, falling back to prescribed_displacement")
        await e.call("phys_add_bc", {"interface": "solid",
                                     "bc": "prescribed_displacement",
                                     "selection": [right],
                                     "properties": {"U0": [f"{U_ANALYTIC}", "0", "0"]}})
    feats = await e.call("phys_features", {"interface": "solid"})
    feet = str(feats)
    e.check("solid mechanics BCs present", "Fixed" in feet and
            ("BoundaryLoad" in feet or "Displacement" in feet), f"features={feet[:220]}")
    e.check("boundary load traction applied through alias", load_ok,
            f"properties={applied}")

    print("\n== mesh ==")
    await e.call("mesh_create_sequence", {"auto_size": 4})
    await e.call("mesh_build")
    ms = await e.call("mesh_stats")
    n_elem = int(ms.get("n_elem") or 0)
    qmin = to_float(ms.get("min_quality"))
    e.check("mesh built", n_elem > 500 and qmin is not None and 0 < qmin <= 1.0,
            f"n_elem={n_elem} min_quality={qmin}")

    print("\n== solve ==")
    st = await e.call("study_stationary", {"study": "std1"})
    e.check("stationary solve completed", bool(st.get("ok")),
            f"study={st.get('tag') or st.get('study')} "
            f"elapsed={st.get('elapsed_s') or st.get('last_computation_time')}")
    sols = await e.call("solution_list")
    e.check("solution stored", bool(sols.get("solutions") or sols.get("count")),
            f"count={sols.get('count')}")

    print("\n== results ==")
    probe = await e.call("result_available_expressions", {
        "candidates": ["u", "v", "w", "solid.mises", "solid.disp", "solid.u"],
        "coords": [[LX, LY / 2, LZ / 2]]}, required=False)
    avail = [c for c in (probe.get("expressions") or [])
             if isinstance(c, dict) and c.get("ok")]
    e.check("result_available_expressions works", bool(avail),
            f"ok_candidates={[c.get('expression') or c.get('candidate') for c in avail]}")

    tip = await e.call("result_eval_point", {
        "expressions": ["u", "solid.disp"], "coords": [[LX, LY / 2, LZ / 2]]})
    ux = field_value(tip, 0)
    disp_mag = field_value(tip, 1)
    expected = U_ANALYTIC
    e.check("boundary load produced non-zero displacement (u_x > 0)",
            ux is not None and ux > 0, f"u_x={ux} solid.disp={disp_mag}")
    e.check(f"tip displacement u_x ~ {expected:.2e} m (traction*L/E)",
            ux is not None and abs(ux - expected) / expected < 0.05,
            f"u_x={ux} expected={expected:.3e}")
    has_mises = any(str(c.get("expression") or c.get("candidate")) == "solid.mises"
                    for c in avail)
    if has_mises:
        mm = await e.call("result_minmax", {"expressions": ["solid.mises"],
                                            "kind": "volume"})
        mm_max = to_float(dig(mm, "results", "max", "value"))
        e.check("von Mises max ~ sigma = 2.5e7 Pa", mm_max is not None and
                1.0e7 < mm_max < 5.0e7, f"max_mises={mm_max} units="
                f"{dig(mm, 'results', 'max', 'units')}")
    else:
        e.check("von Mises expression available", False,
                f"available={[c.get('expression') for c in avail]}")

    print("\n== plot ==")
    pg = await e.call("plot_quick", {"expr": "solid.mises" if has_mises else "u",
                                     "plot_type": "surface",
                                     "title": "von Mises stress (Pa)",
                                     "path": str(OUT / "stress.png"),
                                     "width": 640, "height": 480},
                      required=has_mises)
    if has_mises:
        check_png(e, "structural plot PNG", pg.get("path") or OUT / "stress.png",
                  width=640, height=480, min_size=8000)

    print("\n== model save ==")
    await save_and_reload(e, OUT / "e2e_struct.mph", model_name="E2E_Struct_reload")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_structural", scenario))
