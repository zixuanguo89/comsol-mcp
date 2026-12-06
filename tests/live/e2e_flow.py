"""L3 workflow C: 2D laminar channel flow, end-to-end through MCP tools only.

Rectangle 0.1 x 0.01 m, water from the COMSOL material library (fallback: manual
material), LaminarFlow with inlet velocity 0.01 m/s and outlet p=0, FreeTri mesh,
stationary solve, velocity field evaluation and surface + streamline plots.

Run:  python tests/live/e2e_flow.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import (  # noqa: E402
    E2E, E2EFailure, WORK, check_png, dig, field_value, pick_boundary,
    scalar_value, to_float,
)

OUT = WORK / "flow"

LX, LY = 0.1, 0.01
U0 = 0.01   # m/s inlet velocity


async def scenario(e: E2E) -> None:
    await e.connect(cores=2)

    print("\n== model + geometry (2D) ==")
    await e.call("model_create", {"name": "E2E_Flow", "dimension": 2})
    await e.call("parameter_set", {"values": {"Lx": f"{LX}[m]", "Ly": f"{LY}[m]",
                                              "U0": f"{U0}[m/s]"}})
    await e.call("geom_primitive", {"kind": "Rectangle", "tag": "r1",
                                    "size": ["Lx", "Ly"], "pos": [0, 0]})
    await e.call("geom_build")
    stats = await e.call("geom_stats")
    counts = stats.get("counts") or {}
    e.check("2D rectangle built", counts.get("n_domains") == 1,
            f"counts={counts}")
    inlet = await pick_boundary(e, "x", 0.0, entity_dim=1)
    outlet = await pick_boundary(e, "x", LX, entity_dim=1)
    e.check("inlet/outlet boundary ids", inlet is not None and outlet is not None,
            f"inlet={inlet} outlet={outlet}")
    if inlet is None or outlet is None:
        raise E2EFailure("could not identify inlet/outlet edges")

    print("\n== material ==")
    water = await e.call("mat_add", {"name": "Water, liquid", "all_domains": True},
                         required=False)
    if water.get("ok"):
        e.check("water material from library", True,
                f"tag={water.get('tag')} path={water.get('material_path')}")
    else:
        print("  [..] library water failed, creating manual water material")
        water = await e.call("mat_create", {
            "name": "Water (manual)", "tag": "mat1",
            "properties": {"density": "1000[kg/m^3]",
                           "dynamicviscosity": "1e-3[Pa*s]"},
            "all_domains": True})
        e.check("manual water material", bool(water.get("tag")),
                f"tag={water.get('tag')}")
    mat_tag = water.get("tag") or "mat1"
    mat_info = await e.call("mat_properties", {"tag": mat_tag}, required=False)
    e.check("water material properties readable", bool(mat_info.get("ok")),
            f"keys={list(mat_info)[:6]}")

    print("\n== physics ==")
    await e.call("phys_add", {"type": "LaminarFlow", "tag": "spf"})
    bc_in = await e.call("phys_add_bc", {"interface": "spf", "bc": "inlet",
                                         "selection": [inlet],
                                         "properties": {"U0in": "U0"}})
    bc_out = await e.call("phys_add_bc", {"interface": "spf", "bc": "outlet",
                                          "selection": [outlet],
                                          "properties": {"p0": "0[Pa]"}})
    e.check("inlet/outlet BCs created",
            "InletBoundary" in str(bc_in) and "OutletBoundary" in str(bc_out),
            f"in={bc_in.get('feature_type')} out={bc_out.get('feature_type')}")

    print("\n== mesh ==")
    await e.call("mesh_create_sequence", {"auto_size": 4})
    await e.call("mesh_build")
    ms = await e.call("mesh_stats")
    n_elem = int(ms.get("n_elem") or 0)
    qmin = to_float(ms.get("min_quality"))
    e.check("2D mesh built", n_elem > 300 and qmin is not None and 0 < qmin <= 1.0,
            f"n_elem={n_elem} min_quality={qmin} types={ms.get('types')}")

    print("\n== solve ==")
    st = await e.call("study_stationary", {"study": "std1"})
    e.check("laminar flow stationary solve completed", bool(st.get("ok")),
            f"study={st.get('tag') or st.get('study')} "
            f"elapsed={st.get('elapsed_s') or st.get('last_computation_time')}")
    sols = await e.call("solution_list")
    e.check("flow solution stored", bool(sols.get("solutions")),
            f"count={sols.get('count')}")

    print("\n== results ==")
    avg = await e.call("result_average", {"expressions": ["u"], "kind": "volume"})
    u_avg = scalar_value(avg)
    e.check("mean velocity ~ inlet velocity (mass conservation)",
            u_avg is not None and abs(u_avg - U0) / U0 < 0.1,
            f"u_avg={u_avg} m/s (kind={avg.get('eval_type')})")
    mid = await e.call("result_eval_point", {"expressions": ["u", "v", "p"],
                                             "coords": [[LX / 2, LY / 2]]})
    u_mid = field_value(mid, 0)
    p_mid = field_value(mid, 2)
    e.check("centerline velocity > mean velocity", u_mid is not None and
            u_avg is not None and u_mid > u_avg,
            f"u_center={u_mid} u_avg={u_avg}")
    e.check("pressure field finite", p_mid is not None, f"p={p_mid} Pa")
    mm = await e.call("result_minmax", {"expressions": ["u"], "kind": "volume"})
    u_max = to_float(dig(mm, "results", "max", "value"))
    e.check("max velocity < 2 x inlet velocity", u_max is not None and u_max < 2 * U0,
            f"u_max={u_max}")

    print("\n== plots ==")
    pg = await e.call("plot_quick", {"expr": "u", "plot_type": "surface2d",
                                     "title": "Velocity magnitude (m/s)",
                                     "path": str(OUT / "velocity.png"),
                                     "width": 800, "height": 400})
    check_png(e, "2D velocity surface PNG", pg.get("path") or OUT / "velocity.png",
              width=800, height=400, min_size=8000)
    sl = await e.call("plot_quick", {"expr": "u,v", "plot_type": "arrow2d",
                                     "title": "Velocity vectors",
                                     "path": str(OUT / "velocity_arrows.png"),
                                     "width": 800, "height": 400})
    check_png(e, "2D velocity vector (arrow) PNG",
              sl.get("path") or OUT / "velocity_arrows.png",
              width=800, height=400, min_size=4000)
    # NOTE: plot_quick(plot_type="streamline") maps to a 3D PlotGroup and hence
    # rejects a 2-component 2D vector ("expr expects array length 3").  Exercise
    # streamlines through an explicit 2D plot group instead (documented workaround).
    pg2 = await e.call("plot_group_create", {"plotgroup_type": "PlotGroup2D",
                                             "tag": "pgstr", "dataset": "dset1",
                                             "title": "Streamlines (2D)"})
    await e.call("plot_add_feature", {"plotgroup": "pgstr",
                                      "feature_type": "Streamline",
                                      "tag": "str1", "expr": "u,v"}, required=False)
    stream = await e.call("plot_export_image", {"plotgroup": "pgstr",
                                                "path": str(OUT / "streamlines.png"),
                                                "width": 800, "height": 400},
                          required=False)
    if stream.get("ok"):
        check_png(e, "2D streamline PNG", stream.get("path") or OUT / "streamlines.png",
                  width=800, height=400, min_size=2000)
    else:
        e.check("2D streamline plot", False, str(stream.get("error"))[:200])

    print("\n== export ==")
    csv = await e.call("result_export_data", {"expressions": ["u", "v", "p"],
                                              "filename": str(OUT / "flow_data.csv")})
    from e2e_common import check_csv
    check_csv(e, "flow data CSV", csv.get("path") or OUT / "flow_data.csv", min_rows=20)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_flow", scenario))
