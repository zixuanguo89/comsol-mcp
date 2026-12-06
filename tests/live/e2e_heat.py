"""L3 workflow A: 3D steady heat conduction, end-to-end through MCP tools only.

Block 0.1 x 0.05 x 0.02 m, manual material k=50 W/(m*K), T=293.15 K on the
bottom face and q0=1e4 W/m^2 inward on the top face -> analytic solution
T(z) = T0 + q0*z/k (293.15 K ... 297.15 K).  Exercises session, model,
parameters, geometry, materials, physics, mesh, study/solve, results
(eval/integrate/minmax/average/point), datasets, plots, CSV export, file
exports, report generation and save/load round-trip.

Run:  python tests/live/e2e_heat.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import (  # noqa: E402
    E2E, E2EFailure, WORK, check_csv, check_file, check_png, dig, field_value,
    pick_boundary, save_and_reload, scalar_value, to_float,
)

OUT = WORK / "heat"

K = 50.0          # W/(m*K)
Q0 = 1e4          # W/m^2 inward on top
T0 = 293.15       # K on bottom
LZ = 0.02
T_MID = T0 + Q0 * (LZ / 2.0) / K       # 295.15 K
T_TOP = T0 + Q0 * LZ / K               # 297.15 K


async def scenario(e: E2E) -> None:
    await e.check_tools()
    await e.connect(cores=2)

    print("\n== model + parameters ==")
    model = await e.call("model_create", {"name": "E2E_Heat3D", "dimension": 3})
    e.check("model_create", bool(model), f"name={model.get('name') or 'E2E_Heat3D'}")
    await e.call("parameter_set", {"values": {
        "Lx": "0.1[m]", "Ly": "0.05[m]", "Lz": "0.02[m]",
        "T0": f"{T0}[K]", "q0": f"{Q0}[W/m^2]", "k": f"{K}[W/(m*K)]",
        "rho": "8000[kg/m^3]", "Cp": "500[J/(kg*K)]"}})
    params = await e.call("parameter_list")
    values = params.get("parameters") or params.get("values") or params
    e.check("parameter_set/list round-trip",
            "Lz" in str(values) or "0.02" in str(values), f"keys={list(values)[:8]}")

    print("\n== geometry ==")
    await e.call("geom_primitive", {"kind": "Block", "tag": "blk1",
                                    "size": ["Lx", "Ly", "Lz"], "pos": [0, 0, 0]})
    built = await e.call("geom_build")
    stats = await e.call("geom_stats")
    counts = stats.get("counts") or {}
    e.check("geometry block built",
            dig(built, "counts", "n_domains") == 1 or counts.get("n_domains") == 1,
            f"counts={counts}")
    e.check("geometry 6 boundaries", counts.get("n_boundaries") == 6,
            f"n_boundaries={counts.get('n_boundaries')}")
    bbox = stats.get("bbox") or {}
    e.check("geometry bbox zmax=0.02",
            abs(to_float(bbox.get("zmax"), -1) - LZ) < 1e-9,
            f"bbox={ {k: bbox.get(k) for k in ('xmin', 'xmax', 'zmax')} }")
    vol = await e.call("geom_measure", {"entity_dim": 3, "entities": [1]})
    vol_v = to_float(vol.get("value") or vol.get("volume"))
    e.check("domain volume = 1e-4 m^3", vol_v is not None and abs(vol_v - 1e-4) < 1e-8,
            f"volume={vol_v}")

    bottom = await pick_boundary(e, "z", 0.0)
    top = await pick_boundary(e, "z", LZ)
    e.check("bottom/top boundary ids found", bottom is not None and top is not None,
            f"bottom={bottom} top={top}")
    if bottom is None or top is None:
        raise E2EFailure("could not identify boundary ids")

    print("\n== material ==")
    mat = await e.call("mat_create", {
        "name": "E2E Steel", "tag": "mat1",
        "properties": {"density": "8000[kg/m^3]",
                       "thermalconductivity": "50[W/(m*K)]",
                       "heatcapacity": "500[J/(kg*K)]"},
        "all_domains": True})
    e.check("material created", bool(mat.get("tag")), f"tag={mat.get('tag')}")
    props = await e.call("mat_properties", {"tag": "mat1"})
    props_text = str(props.get("groups") or props.get("properties") or props)
    e.check("material k/rho/Cp readback",
            "50" in props_text and "8000" in props_text and "500" in props_text,
            f"properties preview={props_text[:180]}")

    print("\n== physics ==")
    await e.call("phys_add", {"type": "HeatTransfer", "tag": "ht"})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "temperature",
                                 "selection": [bottom], "properties": {"T0": "T0"}})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "heat_flux",
                                 "selection": [top], "properties": {"q0_input": "q0"}})
    feats = await e.call("phys_features", {"interface": "ht"})
    feats_text = str(feats)
    e.check("heat BC features present",
            "TemperatureBoundary" in feats_text and "HeatFluxBoundary" in feats_text,
            f"features={feats_text[:220]}")

    print("\n== mesh ==")
    await e.call("mesh_create_sequence", {"auto_size": 5})
    await e.call("mesh_auto_size", {"size": 5})
    await e.call("mesh_build")
    mstats = await e.call("mesh_stats")
    n_elem = mstats.get("n_elem") or dig(mstats, "n_elem_by_type", "tet") or 0
    qmin = to_float(mstats.get("min_quality"))
    e.check("mesh elements > 500", int(n_elem) > 500, f"n_elem={n_elem}")
    e.check("mesh min quality in (0,1]", qmin is not None and 0 < qmin <= 1.0,
            f"min_quality={qmin}")

    print("\n== study + solve ==")
    await e.call("study_create", {"study": "std1",
                                  "steps": [{"tag": "stat", "type": "Stationary"}],
                                  "label": "Stationary heat transfer"})
    solved = await e.call("study_solve", {"study": "std1"})
    sol_tags = solved.get("solution_tags") or solved.get("solutions") or []
    e.check("stationary solve produced solution", bool(sol_tags),
            f"solutions={sol_tags} elapsed={solved.get('elapsed_s')}")
    solve_elapsed = to_float(solved.get("elapsed_s"))
    e.check("solve elapsed reported", solve_elapsed is not None and solve_elapsed >= 0,
            f"elapsed_s={solve_elapsed}")
    sol_list = await e.call("solution_list")
    e.check("solution_list non-empty", bool(sol_list.get("solutions") or sol_list.get("count")),
            f"count={sol_list.get('count')}")

    print("\n== results ==")
    g = await e.call("result_eval_global", {"expressions": ["T0", "2*T0"]})
    g_vals = g.get("rows") or []
    e.check("result_eval_global T0=293.15",
            bool(g_vals) and abs(to_float(g_vals[0][0], -1) - T0) < 1e-6,
            f"rows={g_vals} units={g.get('units')}")
    p = await e.call("result_eval_point", {"expressions": ["T"],
                                           "coords": [[0.05, 0.025, LZ / 2]]})
    v_mid = field_value(p)
    e.check(f"point T at mid-height ~ {T_MID:.2f} K",
            v_mid is not None and abs(v_mid - T_MID) < 0.2, f"T={v_mid}")
    p2 = await e.call("result_eval_point", {"expressions": ["T"],
                                            "coords": [[0.05, 0.025, LZ - 5e-4]]})
    v_top = field_value(p2)
    e.check(f"point T near top ~ {T_TOP:.2f} K",
            v_top is not None and abs(v_top - T_TOP) < 0.2, f"T={v_top}")
    integ = await e.call("result_integrate", {"expressions": ["T"], "kind": "volume"})
    i_val = scalar_value(integ)
    i_expect = T_MID * (0.1 * 0.05 * LZ)
    e.check("volume integral of T (analytic)", i_val is not None and
            abs(i_val - i_expect) / i_expect < 0.01,
            f"integral={i_val} expected={i_expect:.6g} units={integ.get('units')}")
    avg = await e.call("result_average", {"expressions": ["T"], "kind": "volume"})
    a_val = scalar_value(avg)
    e.check("volume average T = 295.15", a_val is not None and abs(a_val - T_MID) < 0.05,
            f"avg={a_val}")
    mm = await e.call("result_minmax", {"expressions": ["T"], "kind": "volume"})
    mm_max = to_float(dig(mm, "results", "max", "value"))
    mm_min = to_float(dig(mm, "results", "min", "value"))
    e.check("min/max T (analytic)", mm_min is not None and mm_max is not None and
            abs(mm_min - T0) < 0.05 and abs(mm_max - T_TOP) < 0.2,
            f"min={mm_min} max={mm_max}")

    # datasets: cut plane + surface evaluation
    await e.call("dataset_create", {"type": "CutPlane", "tag": "cpl1",
                                    "properties": {"quickplane": "xy", "quickz": "0.01"}})
    surf = await e.call("result_eval_surface", {"expressions": ["T"], "dataset": "cpl1"})
    n_pts = surf.get("n_points") or len(surf.get("coordinates") or [])
    e.check("cut-plane surface evaluation", int(n_pts or 0) > 10,
            f"n_points={n_pts} min={to_float(dig(surf, 'expressions', 0, 'solutions', 0, 'min'))}")

    print("\n== plots ==")
    pg = await e.call("plot_quick", {"expr": "T", "plot_type": "surface",
                                     "title": "Temperature (K)",
                                     "path": str(OUT / "heat_surface.png"),
                                     "width": 640, "height": 480})
    png = check_png(e, "plot_quick surface PNG 640x480",
                    pg.get("path") or OUT / "heat_surface.png", width=640, height=480,
                    min_size=10_000)
    plotgroup = pg.get("plotgroup") or "pg1"

    print("\n== CSV export ==")
    csv_res = await e.call("result_export_data", {"expressions": ["T"],
                                                 "filename": str(OUT / "heat_T.csv")})
    csv_path = csv_res.get("path") or csv_res.get("filename") or OUT / "heat_T.csv"
    check_csv(e, "result_export_data CSV", csv_path, min_rows=50)

    print("\n== file exports ==")
    stl = await e.call("export_mesh", {"type": "stl", "path": str(OUT / "mesh.stl")})
    check_file(e, "export_mesh STL", stl.get("path") or stl.get("filename") or OUT / "mesh.stl",
               min_size=5000)
    step = await e.call("export_geometry", {"type": "step", "path": str(OUT / "geom.step")})
    check_file(e, "export_geometry STEP",
               step.get("path") or step.get("filename") or OUT / "geom.step", min_size=1000)

    print("\n== report ==")
    await e.call("report_create", {"tag": "rpt1", "format": "html",
                                   "title": "E2E heat report"})
    await e.call("report_add_section", {"report": "rpt1", "section_type": "Section",
                                        "heading": "Temperature results"})
    await e.call("report_add_content", {"report": "rpt1", "section": "sec1",
                                        "content_type": "PlotGroup", "noderef": plotgroup})
    rep = await e.call("report_generate", {"report": "rpt1",
                                           "path": str(OUT / "heat_report.html")})
    check_file(e, "report_generate HTML",
               rep.get("path") or OUT / "heat_report.html", min_size=500)

    print("\n== save / load round-trip ==")
    await save_and_reload(e, OUT / "e2e_heat.mph", model_name="E2E_Heat3D_reload")
    desc = await e.call("model_describe", {"model": "E2E_Heat3D_reload"}, quiet=True)
    e.check("reloaded model keeps physics + studies", bool(desc.get("physics")),
            f"physics={dig(desc, 'physics', default=None)}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_heat", scenario))
