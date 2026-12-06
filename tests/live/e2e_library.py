"""L3 workflow E: real COMSOL application-library projects through MCP tools.

Loads several installed COMSOL 6.4 application-library models (the official
2,081-model library), solves them through the MCP study tools and evaluates /
renders real results.  Categories covered: heat (transient + parametric),
structural mechanics, electrostatics, acoustics (eigenfrequency).

Run:  python tests/live/e2e_library.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import E2E, E2EFailure, WORK, check_file, check_png, dig, to_float  # noqa: E402

OUT = WORK / "library"

# (real installed-library id, category, expected solution type)
CASES = [
    ("Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab",
     "heat / transient", "Transient"),
    ("COMSOL_Multiphysics/Structural_Mechanics/tapered_cantilever",
     "structural mechanics", "Stationary"),
    ("ACDC_Module/Introductory_Electrostatics/capacitor_dc",
     "electrostatics / capacitor", "Stationary"),
    ("Heat_Transfer_Module/Verification_Examples/localized_heat_source",
     "heat / parametric sweep", "Stationary"),
    ("Acoustics_Module/Automotive/eigenmodes_in_muffler",
     "acoustics / mode analysis", "ModeAnalysis"),
]

FIELD_CANDIDATES = ["T", "u", "v", "w", "es.V", "V", "p", "p_t", "acpr.p_t",
                    "solid.mises", "spf.U", "dset1.T"]


async def first_study(e: E2E) -> str | None:
    studies = await e.call("study_list", quiet=True)
    items = studies.get("studies") or []
    if not items:
        return None
    return items[0].get("tag") or items[0].get("study")


async def scenario(e: E2E) -> None:
    await e.connect(cores=2)

    print("\n== library catalog (no solve) ==")
    stats = await e.call("library_stats")
    n_models = int(stats.get("models") or dig(stats, "total") or 0)
    e.check("library catalog >= 2000 models", n_models >= 2000,
            f"n_models={n_models} modules={stats.get('modules')} "
            f"quick={stats.get('quick_models')}")
    srch = await e.call("library_search", {"query": "heat", "quick_only": True, "limit": 10})
    results = srch.get("results") or srch.get("models") or []
    e.check("library_search('heat') returns quick models", len(results) >= 3,
            f"n_results={len(results)} first={[r.get('id') for r in results[:3]]}")
    lst = await e.call("library_list", {"module": "Heat_Transfer_Module", "limit": 5})
    e.check("library_list module filter",
            bool(lst.get("models") or lst.get("results")), f"keys={list(lst)[:6]}")
    cats = await e.call("library_categories", quiet=True)
    e.check("library_categories non-empty",
            bool(cats.get("modules") or cats.get("categories") or cats.get("libraries")),
            f"keys={list(cats)[:6]}")
    desc = await e.call("library_describe", {
        "id_or_path": "Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab"})
    e.check("library_describe metadata", bool(desc.get("physics") or desc.get("studies")
                                              or desc.get("title")),
            f"title={desc.get('title')} physics={desc.get('physics')}")

    print("\n== application-library models: load + solve + evaluate ==")
    timings: list[dict] = []
    solved_models = 0
    for model_id, category, expected in CASES:
        print(f"\n-- {model_id} ({category}) --")
        t0 = time.time()
        loaded = await e.call("library_load", {"id_or_path": model_id}, required=False)
        load_s = time.time() - t0
        if not loaded.get("ok"):
            e.check(f"{model_id}: library_load", False, str(loaded.get("error"))[:300])
            continue
        model_name = dig(loaded, "model", "name") or model_id.rsplit("/", 1)[-1]
        e.check(f"{model_id}: loaded", bool(loaded.get("model")),
                f"name={model_name} in {load_s:.1f}s")

        t0 = time.time()
        # pick the study explicitly (library models often contain several studies)
        stud = await e.call("study_list", {"model": model_name}, quiet=True, required=False)
        study_tag = (dig(stud, "studies", 0, "tag") or "std1")
        solved = await e.call("study_solve", {"model": model_name, "study": study_tag},
                              required=False)
        solve_s = time.time() - t0
        ok = bool(solved.get("ok"))
        sols = await e.call("solution_list", {"model": model_name}, quiet=True, required=False)
        sol_items = sols.get("solutions") or []
        sol_type = sol_items[0].get("type") if sol_items else None
        e.check(f"{model_id}: solved", ok and bool(sol_items),
                f"study={study_tag} {solve_s:.1f}s type={sol_type} "
                f"last_time={solved.get('last_computation_time')}")
        timings.append({"model": model_id, "category": category, "load_s": round(load_s, 2),
                        "solve_s": round(solve_s, 2), "solved": ok, "type": sol_type})
        if ok and sol_items:
            solved_models += 1
        e.check(f"{model_id}: solution type detected", bool(sol_type),
                f"got={sol_type} (expected category: {expected})")

        # multi-solution / time information
        vals = await e.call("result_solution_values", {"model": model_name},
                            required=False, quiet=True)
        n_sol = dig(vals, "solutions", 0, "n_solutions")
        e.check(f"{model_id}: solution data readable", bool(vals.get("ok")),
                f"n_solutions={n_sol}")

        # expression probing is informational: field names are model-specific
        probe = await e.call("result_available_expressions",
                             {"candidates": FIELD_CANDIDATES, "model": model_name},
                             required=False, quiet=True)
        ok_exprs = [x for x in (probe.get("expressions") or [])
                    if isinstance(x, dict) and x.get("ok")]
        print(f"  [..] {model_id}: probeable field expressions="
              f"{[x.get('expression') for x in ok_exprs]}")

        # image export of whatever plot groups the library model carries
        img = await e.call("plot_export_image", {"model": model_name,
                                                 "path": str(OUT / f"{model_id.split('/')[-1]}.png"),
                                                 "width": 640, "height": 480},
                           required=False, quiet=True)
        if img.get("ok"):
            path = img.get("path") or dig(img, "images", 0, "path")
            if path:
                check_png(e, f"{model_id}: plot PNG", path, width=640, height=480,
                          min_size=1000)
            else:
                e.check(f"{model_id}: plot export returned images",
                        bool(img.get("images")), f"keys={list(img)[:8]}")
        else:
            e.check(f"{model_id}: image export from library plots", False,
                    str(img.get("error"))[:200])

        # cleanup
        await e.call("model_remove", {"model": model_name}, required=False, quiet=True)

    e.check(">= 4 library models solved", solved_models >= 4,
            f"solved={solved_models}/{len(CASES)}")
    print("\nlibrary timing table:")
    for t in timings:
        print(f"  {t['model']:32s} load={t['load_s']:5.2f}s "
              f"solve={t['solve_s']:6.2f}s type={t['type']} category={t['category']}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_library", scenario))
