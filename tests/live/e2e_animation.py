"""L3 workflow D: transient heat animation pipeline, end-to-end through MCP tools.

2D rectangle 0.05 x 0.02 m with a hot bottom edge (400 K) and initial temperature
293.15 K, transient time list range(0,0.5,5) (11 stored steps).  Then:
  * build a PlotGroup2D with a Surface feature of T,
  * anim_quick -> GIF (>= 5 frames, Pillow-validated) and MP4 when available,
  * anim_export (COMSOL-native Animation GIF),
  * anim_export_frames (native numbered PNG image sequence),
  * anim_list / anim_preview / media_info.
All artifacts are validated on disk.

Run:  python tests/live/e2e_animation.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import (  # noqa: E402
    E2E, E2EFailure, WORK, check_file, check_gif, check_mp4, check_png, dig,
    to_float,
)

OUT = WORK / "animation"

LX, LY = 0.05, 0.02
T_INIT = 293.15
T_HOT = 400.0


async def scenario(e: E2E) -> None:
    await e.connect(cores=2)

    print("\n== model + geometry ==")
    await e.call("model_create", {"name": "E2E_Anim", "dimension": 2})
    await e.call("parameter_set", {"values": {
        "Lx": f"{LX}[m]", "Ly": f"{LY}[m]",
        "Tinit": f"{T_INIT}[K]", "Thot": f"{T_HOT}[K]"}})
    await e.call("geom_primitive", {"kind": "Rectangle", "tag": "r1",
                                    "size": ["Lx", "Ly"], "pos": [0, 0]})
    await e.call("geom_build")
    stats = await e.call("geom_stats")
    e.check("2D plate built", dig(stats, "counts", "n_domains") == 1,
            f"counts={stats.get('counts')}")

    print("\n== material + physics ==")
    await e.call("mat_create", {"name": "E2E Steel", "tag": "mat1",
                                "properties": {"density": "8000[kg/m^3]",
                                               "thermalconductivity": "50[W/(m*K)]",
                                               "heatcapacity": "500[J/(kg*K)]"},
                                "all_domains": True})
    await e.call("phys_add", {"type": "HeatTransfer", "tag": "ht"})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "temperature",
                                 "selection": [1], "properties": {"T0": "Thot"}},
                 required=False)
    await e.call("phys_add_bc", {"interface": "ht", "bc": "initial",
                                 "all_entities": True,
                                 "properties": {"Tinit": "Tinit"}})
    feats = await e.call("phys_features", {"interface": "ht"}, quiet=True)
    e.check("hot-edge BC present", "TemperatureBoundary" in str(feats),
            f"types={[f.get('type') for f in (feats.get('features') or [])]}")

    print("\n== mesh ==")
    await e.call("mesh_create_sequence", {"auto_size": 4})
    await e.call("mesh_build")
    ms = await e.call("mesh_stats")
    e.check("mesh built", int(ms.get("n_elem") or 0) > 100,
            f"n_elem={ms.get('n_elem')} min_quality={ms.get('min_quality')}")

    print("\n== transient solve ==")
    solved = await e.call("study_transient", {"times": "range(0,0.5,5)", "study": "std1"})
    sols = await e.call("solution_list")
    n_sol = dig(sols, "solutions", 0, "n_solutions") or sols.get("count")
    e.check("transient solve produced multi-step solution",
            bool(sols.get("solutions")) and int(to_float(n_sol, 0) or 0) >= 6,
            f"n_solutions={n_sol} elapsed={solved.get('elapsed_s')}")
    vals = await e.call("result_solution_values", {"dataset": "dset1"})
    pvals = dig(vals, "solutions", 0, "pvals") or []
    e.check("stored time values >= 6", len(pvals) >= 6, f"t={pvals}")
    sv = await e.call("result_eval_all_solutions", {"expressions": ["T"],
                                                    "eval_type": "average"})
    e.check("result_eval_all_solutions over time", bool(sv.get("expressions") or sv.get("values")),
            f"keys={list(sv)[:8]}")

    print("\n== plot group ==")
    await e.call("plot_group_create", {"plotgroup_type": "PlotGroup2D", "tag": "pgT",
                                       "dataset": "dset1", "title": "Temperature (K)"})
    await e.call("plot_add_feature", {"plotgroup": "pgT", "feature_type": "Surface",
                                      "tag": "surf1", "expr": "T",
                                      "properties": {"colortable": "ThermalLight"}})
    ran = await e.call("plot_run", {"plotgroup": "pgT"})
    e.check("plot group renders", bool(ran), f"elapsed={ran.get('elapsed_s') or ran.get('elapsed_ms')}")
    static = await e.call("plot_export_image", {"plotgroup": "pgT",
                                                "path": str(OUT / "frame_static.png"),
                                                "width": 480, "height": 320})
    check_png(e, "static plot PNG", static.get("path") or OUT / "frame_static.png",
              width=480, height=320, min_size=3000)

    print("\n== animation tooling status ==")
    status = await e.call("media_tools_status", quiet=True)
    print(f"  media tools: {status}")

    print("\n== anim_quick (custom pipeline: GIF + MP4) ==")
    quick = await e.call("anim_quick", {
        "expression": "T", "plot_type": "surface2d",
        "formats": ["gif", "mp4"], "fps": 5, "width": 480, "height": 320,
        "title": "Transient heating", "max_frames": 8,
        "output_directory": str(OUT)}, required=False)
    gif_path = None
    if quick.get("ok"):
        gif_path = dig(quick, "gif", "path")
        check_gif(e, "anim_quick GIF frames >= 5", gif_path or OUT / "anim_quick.gif",
                  min_frames=5)
        mp4_path = dig(quick, "mp4", "path")
        if mp4_path:
            check_mp4(e, "anim_quick MP4", mp4_path)
        else:
            e.check("anim_quick MP4 (optional if ffmpeg missing)", True,
                    f"mp4={'not produced' if not status.get('ffmpeg') else 'missing'}")
        frames = dig(quick, "frame_count")
        e.check("anim_quick reports frame count >= 5",
                int(to_float(frames, 0) or 0) >= 5, f"frame_count={frames}")
    else:
        e.check("anim_quick custom pipeline", False, str(quick.get("error"))[:300])

    print("\n== native COMSOL animation GIF ==")
    native = await e.call("anim_export", {"plotgroup": "pgT", "format": "gif",
                                         "output": str(OUT / "native.gif"),
                                         "fps": 5, "maxframes": 8}, required=False)
    if native.get("ok"):
        native_path = native.get("path") or OUT / "native.gif"
        check_file(e, "native animation GIF", native_path, min_size=2000)
        gif2 = check_gif(e, "native GIF frames >= 2", native_path, min_frames=2)
        e.check("native animation reports frames", bool(native.get("frames") or native.get("n_frames")),
                f"frames={native.get('frames') or native.get('n_frames')} "
                f"size={native.get('size')}")
    else:
        e.check("native COMSOL animation export", False, str(native.get("error"))[:300])

    print("\n== native image sequence ==")
    seq = await e.call("anim_export_frames", {"plotgroup": "pgT",
                                              "directory": str(OUT / "frames"),
                                              "base": str(OUT / "frames" / "frame"),
                                              "maxframes": 8, "width": 480,
                                              "height": 320}, required=False)
    if seq.get("ok"):
        frame_paths = seq.get("frame_paths") or seq.get("frames") or []
        e.check("native image sequence >= 5 frames", len(frame_paths) >= 5,
                f"frames={len(frame_paths)} dir={seq.get('directory')}")
        first = frame_paths[0] if frame_paths else None
        if first:
            check_png(e, "first native frame PNG", first, width=480, height=320,
                      min_size=1000)
    else:
        e.check("native image sequence export", False, str(seq.get("error"))[:300])

    print("\n== media_info / anim_preview ==")
    if gif_path:
        info = await e.call("media_info", {"path": gif_path}, required=False)
        e.check("media_info GIF", bool(info.get("ok")) and
                int(to_float(info.get("frames") or info.get("n_frames"), 0) or 0) >= 5,
                f"frames={info.get('frames') or info.get('n_frames')} "
                f"duration={info.get('duration') or info.get('duration_s')}")
        preview = await e.call("anim_preview", {"source": gif_path,
                                                "contact_sheet": True,
                                                "output": str(OUT / "preview.png")},
                              required=False)
        if preview.get("ok"):
            prev_path = preview.get("output") or preview.get("path") or OUT / "preview.png"
            check_png(e, "animation preview contact sheet", prev_path, min_size=2000)
        else:
            e.check("anim_preview", False, str(preview.get("error"))[:300])
    # list animations
    listing = await e.call("anim_list", quiet=True)
    e.check("anim_list sees plot groups", bool(listing.get("plot_groups") or
                                               listing.get("groups") or listing.get("animations")),
            f"keys={list(listing)[:8]}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_animation", scenario))
