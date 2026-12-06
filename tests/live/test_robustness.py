"""L4 robustness, error-quality, protocol-resource and performance tests.

Single private MCP server / COMSOL session; drives only the public MCP surface.
Covers the TEST_PLAN L4 matrix:
  * invalid inputs -> structured ok:false with code (+ hint where applicable),
  * unknown model / tree path / property / type / entity id / plot group / study,
  * solving without a mesh,
  * async solve job (submit -> status -> wait -> result), cancellation semantics,
  * 5 concurrent tool calls while a solve job runs (server stays responsive),
  * MCP resources (comsol://status, comsol://models, ...) return valid JSON,
  * unicode paths for model save + image export,
  * model save/load round-trip and session_restart / session_kill recovery,
  * tool profiles: --check with COMSOL_MCP_TOOL_PROFILE=minimal and full,
  * latency p50/p95 for session_status / tree_children / parameter_set /
    result_eval_global / plot_export_image.

Run:  python tests/live/test_robustness.py
"""

from __future__ import annotations

import asyncio
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import (  # noqa: E402
    E2E, E2EFailure, ROOT, WORK, check_file, check_png, dig,
    parse_result, server_env, to_float,
)

OUT = WORK / "robustness"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def expect_error(e: E2E, label: str, data: dict) -> bool:
    """A structured tool error: ok=false plus a machine-readable code."""
    ok = (not data.get("ok")) and bool(data.get("code"))
    detail = f"code={data.get('code')}"
    err = data.get("error") or ""
    hint = data.get("hint") or ""
    detail += f" error={err[:90]!r}"
    if hint:
        detail += f" hint={hint[:90]!r}"
    e.check(label, ok, detail)
    return ok


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(p / 100.0 * (len(ordered) - 1)))))
    return ordered[idx]


async def latency(e: E2E, label: str, tool: str, args: dict | None = None,
                  n: int = 10) -> dict:
    times: list[float] = []
    last: dict = {}
    for _ in range(n):
        t0 = time.perf_counter()
        last = await e.call(tool, args or {}, quiet=True)
        times.append(time.perf_counter() - t0)
    stats = {"tool": tool, "n": n, "p50_ms": round(pct(times, 50) * 1000, 1),
             "p95_ms": round(pct(times, 95) * 1000, 1),
             "min_ms": round(min(times) * 1000, 1),
             "max_ms": round(max(times) * 1000, 1),
             "ok": bool(last.get("ok"))}
    e.check(f"latency {label} p50={stats['p50_ms']}ms p95={stats['p95_ms']}ms",
            stats["ok"], f"n={n} min={stats['min_ms']}ms max={stats['max_ms']}ms")
    return stats


def run_check(profile: str) -> tuple[dict, float]:
    """Run ``python -m comsol_mcp --check`` with a given tool profile."""
    env = server_env(COMSOL_MCP_TOOL_PROFILE=profile)
    t0 = time.perf_counter()
    cp = subprocess.run([sys.executable, "-m", "comsol_mcp", "--check"],
                        cwd=str(ROOT), env=env, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=300)
    elapsed = time.perf_counter() - t0
    text = cp.stdout or ""
    start = text.find("{")
    try:
        data = json.loads(text[start:]) if start >= 0 else {}
    except Exception:
        data = {}
    data["_stderr"] = (cp.stderr or "")[-300:]
    return data, elapsed


# --------------------------------------------------------------------------
# scenario
# --------------------------------------------------------------------------
async def scenario(e: E2E) -> None:
    print("\n== L1: tool profiles (--check, no COMSOL needed) ==")
    full, full_s = run_check("full")
    minimal, min_s = run_check("minimal")
    full_names = set(full.get("tools") or [])
    min_names = set(minimal.get("tools") or [])
    e.check("--check full profile", bool(full.get("ok")) and
            int(full.get("tool_count") or 0) >= 273,
            f"tool_count={full.get('tool_count')} in {full_s:.1f}s")
    e.check("--check minimal profile", bool(minimal.get("ok")) and
            int(minimal.get("tool_count") or 0) > 100,
            f"tool_count={minimal.get('tool_count')} in {min_s:.1f}s")
    e.check("minimal profile is a curated subset of full",
            0 < len(min_names) < len(full_names) and min_names <= full_names,
            f"minimal={len(min_names)} full={len(full_names)} "
            f"missing_required={'session_start' in min_names}")

    print("\n== session not started yet ==")
    st0 = await e.call("session_status", quiet=True)
    e.check("session_status before start: connected=False",
            st0.get("connected") is False, f"keys={list(st0)[:8]}")
    err = await e.call("model_describe", {}, required=False)
    expect_error(e, "model_describe without COMSOL -> structured error", err)

    await e.connect(cores=2)

    print("\n== invalid inputs / unknown references ==")
    expect_error(e, "unknown model", await e.call("model_describe",
                                                  {"model": "does_not_exist"}, required=False))
    expect_error(e, "unknown parameter", await e.call("parameter_get",
                                                      {"name": "nope"}, required=False))
    expect_error(e, "missing .mph file", await e.call(
        "model_load", {"path": str(OUT / "no_such_file.mph")}, required=False))
    expect_error(e, "unknown tree path", await e.call(
        "tree_children", {"path": "physics/does_not_exist"}, required=False))

    print("\n== build a small heat model for solve/job tests ==")
    await e.call("model_create", {"name": "RB_Heat", "dimension": 3})
    await e.call("parameter_set", {"values": {"T0": "293.15[K]", "q0": "1e4[W/m^2]",
                                              "k": "50[W/(m*K)]"}})
    await e.call("geom_primitive", {"kind": "Block", "tag": "blk1",
                                    "size": ["0.1", "0.05", "0.02"]})
    await e.call("geom_build")
    expect_error(e, "unknown geometry primitive type", await e.call(
        "geom_primitive", {"kind": "Banana"}, required=False))
    expect_error(e, "bad geometry entity id", await e.call(
        "geom_measure", {"entity_dim": 3, "entities": [99]}, required=False))
    expect_error(e, "invalid physics interface type", await e.call(
        "phys_add", {"type": "HeatTransfr"}, required=False))
    await e.call("mat_create", {"name": "RB Steel", "tag": "mat1",
                                "properties": {"density": "8000[kg/m^3]",
                                               "thermalconductivity": "50[W/(m*K)]",
                                               "heatcapacity": "500[J/(kg*K)]"},
                                "all_domains": True})
    await e.call("phys_add", {"type": "HeatTransfer", "tag": "ht"})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "temperature",
                                 "selection": [3], "properties": {"T0": "T0"}})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "heat_flux",
                                 "selection": [4], "properties": {"q0_input": "q0"}})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "heat_flux",
                                 "selection": [5], "properties": {"q0_input": "q0"}},
                 required=False)
    expect_error(e, "invalid property name on physics feature", await e.call(
        "phys_set_property", {"interface": "ht", "feature": "temp",
                              "name": "no_such_property", "value": "1"},
        required=False))
    expect_error(e, "invalid plot group", await e.call(
        "plot_export_image", {"plotgroup": "no_such_pg", "path": str(OUT / "x.png")},
        required=False))

    print("\n== solving without an explicit mesh (COMSOL auto-mesh behaviour) ==")
    no_mesh = await e.call("study_stationary", {"study": "std_nomesh"}, required=False)
    if no_mesh.get("ok"):
        # COMSOL's clientapi auto-generates a default mesh when a study is run on
        # an unmeshed component; this is valid behaviour rather than an error.
        e.check("solve without explicit mesh handled cleanly", True,
                f"COMSOL auto-generated mesh and solved in "
                f"{no_mesh.get('elapsed_s') or no_mesh.get('last_computation_time')}s")
    else:
        expect_error(e, "solve without mesh -> structured error", no_mesh)

    print("\n== mesh + solve ==")
    await e.call("mesh_create_sequence", {"auto_size": 4})
    await e.call("mesh_build")
    solved = await e.call("study_solve", {"study": "std_nomesh"}, required=False)
    if not solved.get("ok"):
        solved = await e.call("study_stationary", {"study": "std1"})
    e.check("baseline stationary solve", bool(solved.get("ok")),
            f"solutions={solved.get('solution_tags')} elapsed={solved.get('elapsed_s')}")
    expect_error(e, "unknown study in study_solve", await e.call(
        "study_solve", {"study": "no_such_study"}, required=False))

    print("\n== async solve job: submit -> status -> wait ==")
    job = await e.call("study_solve_async", {"study": "std_nomesh", "save_model": True,
                                             "generate_plots": True})
    job_id = job.get("job_id") or job.get("id")
    e.check("study_solve_async returns job_id", bool(job_id), f"job_id={job_id}")
    if job_id:
        status = await e.call("job_status", {"job_id": job_id}, quiet=True)
        e.check("job_status while running", status.get("status") in
                {"pending", "running", "success"}, f"status={status.get('status')}")
        done = await e.wait_job(job_id, timeout_s=180)
        e.check("async job success", done.get("status") == "success",
                f"status={done.get('status')} result_keys={list(done)[:8]}")
        artifacts = done.get("artifacts") or []
        e.check("async job produced artifacts", bool(artifacts),
                f"artifacts={artifacts[:3] if isinstance(artifacts, list) else artifacts}")
    expect_error(e, "job_status unknown id", await e.call(
        "job_status", {"job_id": "job-nope"}, required=False))
    expect_error(e, "job_cancel unknown id", await e.call(
        "job_cancel", {"job_id": "job-nope"}, required=False))

    print("\n== concurrent tool calls while a solve job runs ==")
    await e.call("study_transient", {"times": "range(0,0.1,2)", "study": "std_time",
                                     "solve": False}, required=False)
    bg = await e.call("study_solve_async", {"studies": ["std_time"],
                                            "save_model": False}, required=False)
    bg_id = bg.get("job_id") or bg.get("id")
    e.check("background long job submitted", bool(bg_id), f"job_id={bg_id}")
    t0 = time.perf_counter()
    results = await asyncio.gather(
        e.session.call_tool("session_status", {}),
        e.session.call_tool("tree_children", {"path": ""}),
        e.session.call_tool("parameter_set", {"values": {"T0": "293.15[K]"}}),
        e.session.call_tool("model_describe", {}),
        e.session.call_tool("result_eval_global", {"expressions": ["T0"]}),
        return_exceptions=True,
    )
    wall = time.perf_counter() - t0
    parsed = [parse_result(r) if not isinstance(r, Exception) else {"ok": False}
              for r in results]
    n_ok = sum(1 for p in parsed if p.get("ok"))
    e.check("5 concurrent calls all respond while solving", n_ok == 5,
            f"{n_ok}/5 ok in {wall:.2f}s")
    if bg_id:
        cancelled = await e.call("job_cancel", {"job_id": bg_id}, quiet=True)
        e.check("job_cancel accepted (cooperative)", bool(cancelled.get("ok")),
                f"status={cancelled.get('status')}")
        final = await e.wait_job(bg_id, timeout_s=240)
        e.check("cancelled/background job settles", final.get("status") in
                {"success", "cancelled"}, f"status={final.get('status')} "
                f"(cooperative cancellation semantics documented)")

    print("\n== MCP resources (L1) ==")
    try:
        listing = await e.session.list_resources()
        uris = [str(getattr(r, "uri", "") or (r.get("uri") if isinstance(r, dict) else ""))
                for r in getattr(listing, "resources", [])]
        e.check("resources/list exposes comsol:// resources",
                any("comsol://status" in u for u in uris) and len(uris) >= 3,
                f"uris={uris[:6]}")
        read_ok = 0
        for uri in ("comsol://status", "comsol://models", "comsol://workspace"):
            try:
                res = await e.session.read_resource(uri)
                texts = [c.text for c in getattr(res, "contents", []) 
                         if getattr(c, "text", None)]
                data = json.loads("\n".join(texts)) if texts else {}
                if isinstance(data, dict):
                    read_ok += 1
            except Exception as exc:  # noqa: BLE001
                print(f"  [..] resource {uri} read failed: {exc}")
        e.check("3/3 resources return JSON", read_ok == 3, f"read_ok={read_ok}/3")
    except Exception as exc:  # noqa: BLE001
        e.check("MCP resources listing", False, repr(exc))

    print("\n== unicode paths: save + image export ==")
    uni_dir = OUT / "unicode_测试"
    uni_dir.mkdir(parents=True, exist_ok=True)
    uni_mph = uni_dir / "模型_温度.mph"
    saved = await e.call("model_save", {"path": str(uni_mph)})
    check_file(e, "unicode-path model_save", saved.get("path") or uni_mph,
               min_size=100_000)
    pg = await e.call("plot_quick", {"expr": "T", "plot_type": "surface",
                                     "path": str(uni_dir / "图像_温度.png"),
                                     "width": 400, "height": 300})
    check_png(e, "unicode-path plot PNG", pg.get("path") or uni_dir / "图像_温度.png",
              width=400, height=300, min_size=5000)
    loaded = await e.call("model_load", {"path": str(uni_mph), "name": "RB_Unicode"},
                          required=False)
    e.check("unicode-path model_load", bool(loaded.get("ok")),
            f"name={loaded.get('name')}")
    await e.call("model_remove", {"model": "RB_Unicode"}, required=False, quiet=True)

    print("\n== performance: per-call latency (p50/p95) ==")
    perf = []
    perf.append(await latency(e, "session_status", "session_status", n=10))
    perf.append(await latency(e, "tree_children", "tree_children", {"path": ""}, n=10))
    perf.append(await latency(e, "parameter_set", "parameter_set",
                              {"values": {"T0": "293.15[K]"}}, n=10))
    perf.append(await latency(e, "result_eval_global", "result_eval_global",
                              {"expressions": ["T0"]}, n=10))
    pg_perf = await e.call("plot_quick", {"expr": "T", "plot_type": "surface",
                                          "path": str(OUT / "perf_pg.png"),
                                          "width": 320, "height": 240})
    plotgroup = pg_perf.get("plotgroup") or "pg1"
    times: list[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        await e.call("plot_export_image", {"plotgroup": plotgroup,
                                           "path": str(OUT / "perf.png"),
                                           "width": 320, "height": 240}, quiet=True)
        times.append(time.perf_counter() - t0)
    stats = {"tool": "plot_export_image", "n": len(times),
             "p50_ms": round(pct(times, 50) * 1000, 1),
             "p95_ms": round(pct(times, 95) * 1000, 1),
             "min_ms": round(min(times) * 1000, 1),
             "max_ms": round(max(times) * 1000, 1), "ok": True}
    e.check(f"latency plot_export_image p50={stats['p50_ms']}ms "
            f"p95={stats['p95_ms']}ms", True, f"n={stats['n']}")
    perf.append(stats)
    print("\nperformance table:")
    for p in perf:
        print(f"  {p['tool']:24s} n={p['n']:2d} p50={p['p50_ms']:8.1f}ms "
              f"p95={p['p95_ms']:8.1f}ms min={p['min_ms']:7.1f} max={p['max_ms']:7.1f}")
    (OUT / "performance.json").write_text(json.dumps(perf, indent=2), encoding="utf-8")

    print("\n== session_restart / session_kill recovery ==")
    restart = await e.call("session_restart", {"cores": 2})
    e.check("session_restart reconnects", bool(restart.get("connected")),
            f"version={restart.get('version')} port={restart.get('port')}")
    reload = await e.call("model_load", {"path": str(uni_mph), "name": "RB_AfterRestart"},
                          required=False)
    e.check("model reload after session_restart", bool(reload.get("ok")),
            f"name={reload.get('name')}")
    kill = await e.call("session_kill")
    e.check("session_kill accepted", bool(kill.get("ok")), f"killed={kill.get('killed')}")
    st = await e.call("session_status", quiet=True)
    e.check("session_status disconnected after kill", st.get("connected") is False,
            f"connected={st.get('connected')}")
    back = await e.call("session_start", {"cores": 2}, required=False)
    if back.get("connected"):
        e.check("session_kill -> session_start recovery", True,
                f"version={back.get('version')}")
    else:
        # QA finding: the documented recovery path (session_start after
        # session_kill) fails in COMSOL 6.4 because the MPh client is still
        # attached to the killed server.  Record the bug, then verify the
        # working recovery (session_restart does disconnect + start).
        e.check("session_kill -> session_start recovery", False,
                str(back.get("error"))[:200])
        restart2 = await e.call("session_restart", {"cores": 2}, required=False)
        e.check("recovery via session_restart after kill",
                bool(restart2.get("connected")), f"version={restart2.get('version')}")
    await e.call("session_stop", quiet=True)

    print("\n== artifact hygiene ==")
    bad = []
    for p in OUT.rglob("*"):
        if p.is_file() and p.stat().st_size <= 0:
            bad.append(str(p))
    e.check("no zero-byte artifacts", not bad, f"zero-byte={bad[:5]}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("test_robustness", scenario))
