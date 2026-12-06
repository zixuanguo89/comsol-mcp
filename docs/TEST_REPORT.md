# Test Report — COMSOL MCP (independent end-to-end QA)

Date: **2026-12-06** (Asia/Shanghai) · QA owner: `qa-e2e` (task-10) · Product: `comsol-mcp` v1.0.0

This is the independent acceptance report for the assembled COMSOL MCP server. It is
based **only on commands that were actually run on this machine against real COMSOL
6.4, driven through the public MCP stdio interface** (no direct Java/MPh shortcuts in
the test driver). Domain agents report their own L0/L2 evidence in
`docs/progress/*.md`; this report covers the integrated product (L1 + L3 + L4).

---

## 1. Environment

| Item | Value |
|---|---|
| OS | Windows 11 Home 中文版, build 10.0.26300 |
| CPU / RAM | AMD Ryzen 7 H 260 (8C/16T) / 31.3 GB |
| COMSOL | COMSOL Multiphysics **6.4** (build 293 per TEST_PLAN), all modules licensed — `session_status` reports **47 licensed modules** |
| Python | 3.13.15 (64-bit, MSC v.1944) |
| Packages | `mph 1.4.0`, `jpype 1.8.1`, `mcp` (server 2.x), `numpy 2.5.5`, `Pillow 12.3.0`, `imageio 2.37.4`, `imageio-ffmpeg 0.6.0` (bundled ffmpeg) |
| COMSOL session mode | client-server, private server per MCP server process (`-port 0`), `cores=2`, explicit `session_start` (`COMSOL_MCP_AUTOSTART=0`) |
| Artifact root | `comsol_workspace/` (repo) |

Method: every scenario starts its **own** MCP server over stdio (`python -m comsol_mcp
--transport stdio`, `PYTHONPATH=src`, `COMSOL_MCP_WORKDIR=comsol_workspace`,
`COMSOL_MCP_AUTOSTART=0`), starts its own COMSOL session, then calls only MCP tools.
Tool results are JSON strings and were parsed/asserted; artifacts were validated with
Pillow (dimensions, GIF frame counts), CSV parsing and file headers. The shared dev
server on port 2059 was **not** used.

### Commands

```powershell
$env:PYTHONPATH="src"
python -m comsol_mcp --check                                     # tool registry / import check
$env:COMSOL_MCP_TOOL_PROFILE="minimal"; python -m comsol_mcp --check
python tests/live/e2e_heat.py
python tests/live/e2e_structural.py
python tests/live/e2e_flow.py
python tests/live/e2e_animation.py
python tests/live/e2e_library.py
python tests/live/e2e_internet.py
python tests/live/test_robustness.py
python tests/live/e2e_regressions.py                             # bug-fix verification
```

---

## 2. Tool registry

`PYTHONPATH=src python -m comsol_mcp --check` → `ok: true`, **274 tools**, no module
import errors (≈2 s). `COMSOL_MCP_TOOL_PROFILE=minimal` → **166 tools**, a strict
subset of the full profile (checked in `test_robustness.py`).

| Domain | Count | Domain | Count | Domain | Count |
|---|---:|---|---:|---|---:|
| `geom_*` | 30 | `mesh_*` | 22 | `result_*` | 21 |
| `study_*` | 20 | `phys_*` | 19 | `tree_*` | 16 |
| `mat_*` | 14 | `model_*` | 13 | `plot_*` | 13 |
| `anim_*` | 12 | `solver_*` | 10 | `export_*` | 9 |
| `catalog_*` | 7 | `library_*` | 7 | `multiphysics_*` | 7 |
| `session_*` | 6 | `dataset_*` | 5 | `parameter_*` | 5 |
| `report_*` | 5 | `docs_*` | 4 | `job_*` | 4 |
| `media_*` | 4 | `selection_*` | 4 | `solution_*` | 4 |
| `function_*` | 3 | `variable_*` | 3 | `visual_*` | 2 |
| `table_*` | 1 | `java_eval` | 1 | `comsol_capabilities` / `health_check` / `server_info` | 3 |

MCP resources (`resources/list`) expose `comsol://status`, `comsol://models`,
`comsol://catalogs/summary`, `comsol://workspace`; all return valid JSON.

---

## 3. Result matrix

Legend: PASS = every assertion passed; `checks` = number of individually reported
assertions; times are wall-clock for the whole script including its own private
COMSOL session start.

| # | Scenario / script | Level | Checks | Result | Wall | Headline evidence |
|---|---|---|---:|---|---:|---|
| L1 | Tool profiles + resources + structured errors (`test_robustness.py`) | L1/L4 | 47 | **45/47** (2 fail = BUG-4) | 84 s | full=274, minimal=166; 8/8 invalid inputs → `ok:false`+`code`(+hint); 4/4 resources JSON |
| L3a | 3-D steady heat conduction (`e2e_heat.py`) | L3 | 34 | **PASS 34/34** | 32 s | point T = **295.150 K / 297.050 K**, integral = **0.029515 m³·K**, avg = 295.150 K, min/max = 293.150/297.150 K (analytic values) |
| L3b | 3-D structural statics (`e2e_structural.py`) | L3 | 18 | **PASS 18/18** | 32 s | boundary load traction 2.5e7 N/m² → `u_x = 1.2416e-5 m` (analytic traction·L/E = 1.25e-5, **0.7 %**), `solid.mises` max = 3.2577e7 N/m² |
| L3c | 2-D laminar channel flow (`e2e_flow.py`) | L3 | 19 | **PASS 19/19** | 28 s | `u_avg = 0.009965 m/s` (inlet 0.01 = mass conservation), centerline 0.014855 m/s, max 0.014972 m/s, p = 0.0607 Pa; 3 PNG, CSV 11 439 rows |
| L3d | Transient heat animation (`e2e_animation.py`) | L3 | 22 | **PASS 22/22** | 34 s | 11 stored time steps; region avg T 293.87→312.09 K; GIF **8 frames / 95 325 B / 1.6 s**, MP4 11 390 B, native GIF **8 frames / 205 637 B**, 8 PNG frames, contact sheet |
| L3e | Official application-library models (`e2e_library.py`) | L3 | 34 | **PASS 34/34** | 85 s | catalog **2 081 models/49 modules**; **5/5 models solved** (heat transient 101 sols, structural parametric 10 sols, electrostatics, parametric heat sweep, acoustics eigenfrequency 16 modes); 5 PNG |
| L3f | Public internet models (`e2e_internet.py`) | L3 | 17 | **PASS 17/17** | 39 s | 3 real `.mph` fetched from jsdelivr CDN (47–50 KB) and **loaded + described** (PDE + Electric Currents physics, Parametric+Stationary studies) |
| L4 | Robustness/performance (`test_robustness.py` details) | L4 | 45/47 | above | — | async job success 6.1 s + artifacts; 5 concurrent calls during solve 5/5 in 3.3–4.2 s; unicode save/load/plot OK; latency p50/p95 below |
| R | Bug-fix regressions (`e2e_regressions.py`) | L4 | 10 | **7/10** (3 fail = BUG-4 ×2, BUG-3 ×1) | 43 s | `phys_toggle_feature` no longer crashes (BUG-1 fixed); 2-D `kind="volume"` → `AvSurface`/`MaxSurface` = 300.000 K (BUG-5 fixed) |

**Aggregate: 201 individual checks, 196 passed, 5 failed; all 5 failures were the two
issues BUG-3/BUG-4 described in §5. Both were fixed right after this QA run and
re-verified: `tests/live/e2e_regressions.py` now passes **10/10** (including
`session_kill → session_start` recovery and the structured
`feature_not_deactivatable` error), `tests/live/test_plot_2d_fix.py` PASSES, and
`tests/live/test_session_manager.py` PASSES including the new kill-recovery path.
Every core workflow (heat, structural, flow, animation, real library projects,
public models) passed end-to-end.**

### Library model timings (`e2e_library.py`)

| Model (installed library id) | Category | Load | Solve | Solution |
|---|---|---:|---:|---|
| `Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab` | heat / transient | 10.7 s | 3.4 s | Time, 101 solutions |
| `COMSOL_Multiphysics/Structural_Mechanics/tapered_cantilever` | structural | 4.0 s | 4.0 s | Parametric, 10 solutions |
| `ACDC_Module/Introductory_Electrostatics/capacitor_dc` | electrostatics | 0.8 s | 2.8 s | Stationary |
| `Heat_Transfer_Module/Verification_Examples/localized_heat_source` | heat / parametric | 2.0 s | 16.4 s | Stationary (4 studies) |
| `Acoustics_Module/Automotive/eigenmodes_in_muffler` | acoustics | 0.5 s | 1.1 s | Eigenfrequency, 16 modes |

### Performance (real MCP calls, one solved 3-D heat model)

| Tool | n | p50 | p95 | min / max |
|---|---:|---:|---:|---:|
| `session_status` | 10 | 47.6 ms | 69.2 ms | 43.7 / 69.2 ms |
| `tree_children("")` | 10 | 168.1 ms | 236.4 ms | 145.3 / 236.4 ms |
| `parameter_set` | 10 | 6.8 ms | 76.4 ms | 6.4 / 76.4 ms |
| `result_eval_global` | 10 | 21.5 ms | 26.5 ms | 20.6 / 26.5 ms |
| `plot_export_image` (320×240 PNG) | 5 | 380.1 ms | 442.8 ms | 334.8 / 442.8 ms |

Other measured costs: MCP server process ready in **1.5–2.2 s**; COMSOL session
`session_start` **6.9–11.7 s** (typically ~9 s); `session_restart` 9.5–10.3 s;
async solve job (3-D heat, 3 747 DoF) **6.1 s** end-to-end including artifacts.

---

## 4. Artifact inventory (all validated on disk)

| Artifact | Path (relative to repo) | Size | Validation |
|---|---|---:|---|
| 3-D temperature PNG 640×480 | `comsol_workspace/e2e/heat/heat_surface.png` | 39 026 B | Pillow, exact dims |
| Temperature CSV | `comsol_workspace/e2e/heat/heat_T.csv` | 27 232 B | 409 data rows, 4 columns, numeric |
| Mesh STL / geometry STEP | `comsol_workspace/e2e/heat/mesh.stl`, `geom.step` | 22 284 / 7 586 B | size + header |
| HTML report (+assets) | `comsol_workspace/e2e/heat/heat_report.html` (+ `heat_report_files/`) | 1 478 B + logo/pg_pg1.png/css | file + linked assets |
| Solved heat model | `comsol_workspace/e2e/heat/e2e_heat.mph` | 2 669 086 B | reloadable (model_load round-trip PASS) |
| Structural stress PNG 640×480 | `comsol_workspace/e2e/structural/stress.png` | 48 015 B | Pillow |
| Solved structural model | `comsol_workspace/e2e/structural/e2e_struct.mph` | 2 782 387 B | reloadable |
| Flow surface / arrows / streamline PNG | `comsol_workspace/e2e/flow/velocity.png`, `velocity_arrows.png`, `streamlines.png` | 21 155 / 4 447 / 2 024 B | Pillow, 800×400 |
| Flow CSV (u,v,p) | `comsol_workspace/e2e/flow/flow_data.csv` | 1 170 459 B | 11 439 rows, 5 cols |
| Custom-pipeline animation GIF | `comsol_workspace/e2e/animation/animation.gif` | 95 325 B | Pillow, **8 frames**, 1.6 s |
| Custom-pipeline MP4 (H.264) | `comsol_workspace/e2e/animation/animation.mp4` | 11 390 B | `ftyp` header, >5 KB |
| Native COMSOL Animation GIF | `comsol_workspace/e2e/animation/native.gif` | 205 637 B | Pillow, **8 frames**, 640×480 |
| Native frame sequence | `comsol_workspace/e2e/animation/frames/frame01.png` … | 8 PNG | Pillow (480×320) |
| Animation preview contact sheet | `comsol_workspace/e2e/animation/preview.png` | 44 849 B | Pillow, 1310×530 |
| Library model plots | `comsol_workspace/e2e/library/pg1_*.png` (5) | 27 785–75 065 B | Pillow 640×480 |
| Downloaded public models | `comsol_workspace/e2e/internet/Case_*.mph` (3) | 47 449–49 637 B | ZIP `PK` + loaded by COMSOL |
| Unicode-path model + PNG | `comsol_workspace/e2e/robustness/unicode_测试/模型_温度.mph`, `图像_温度.png` | 7 493 151 / 32 258 B | reloadable / Pillow |
| Async job artifacts | `comsol_workspace/artifacts/RB_Heat/…_study_solve/{RB_Heat.mph, study_solve_log.json}` | ~2.83 MB / 1.35 KB | files exist |
| Performance data | `comsol_workspace/e2e/robustness/performance.json` | — | JSON |

---

## 5. Bugs found (all reported to the lead during QA)

| ID | Severity | Status | Tool | Symptom / repro |
|---|---|---|---|---|
| BUG-1 | medium | **FIXED** (physics-tools) | `phys_toggle_feature` | Always failed: `UnboundLocalError: cannot access local variable 'active'` (nested `_run()` assigned to the captured parameter). Repro: `phys_add(HeatTransfer)` → `phys_toggle_feature(interface="ht", feature="ins1", active=False)`. After fix: no Python crash; re-enable returns `active=true` with `requested_active`. |
| BUG-2 | high | **FIXED** (physics-tools) | `phys_add_bc(bc="boundary_load")` | Structural load silently ignored: `BoundaryLoad.F` was set — but in COMSOL 6.4 `F` is the *derived resultant*, not an input; the real input for `forceType=ForceArea` is `forceReferenceArea`. Repro: fixed x=0 + `boundary_load` F=[1e8,0,0] on x=L → solve succeeded but `u=solid.mises=0` everywhere (confirmed with raw Java too). After fix the alias maps `F`→`forceReferenceArea`: `u_x = 1.2416e-5 m` vs analytic 1.25e-5, `solid.mises` 3.26e7 N/m². |
| BUG-3 | low | **FIXED** (lead, post-QA) | `plot_quick` | `plot_quick(expr="u,v", plot_type="streamline")` on a 2-D model created a `PlotGroup3D`/3-component `Streamline`, so COMSOL rejected the 2-component 2-D vector (“表达式为字符串数组，期望长度为 3”). **Fix:** `core/plotting.py` now detects the model space dimension (`model_space_dim`) and remaps dimension-agnostic quick types for 2-D/1-D models (`surface→surface2d`, `contour→contour2d`, `arrow_surface→arrow2d`, `streamline→streamline2d`, `volume/slice→surface2d`, `isosurface→contour2d`), and adds the `streamline2d` alias. Evidence: `python tests/live/test_plot_2d_fix.py` → PASS (2-D model: `plot_quick` creates **PlotGroup2D**, `surface`→`surface2d`, `contour`→`contour2d`, valid PNGs; manual 2-D contour group OK). |
| BUG-4 | medium | **FIXED** (lead, post-QA) | `session_kill` recovery path | After `session_kill`, both `session_start` and `session_restart` failed with `comsol_error: "Starting COMSOL: Client already connected to a server. Disconnect first."`, although `session_status` reported `connected=false`. Root cause: killing the server leaves the MPh client's stale `port` attribute set (raw `disconnect()` raises *“Tried to disconnect while not connected”* and does not clear it). **Fix:** new `SessionManager._reset_client_link()` clears the dead link (disconnect attempt + stale `port`/`host` reset) and is called by `terminate_server_process()`, `stop()` and `start()` recovery. Evidence: `python tests/live/test_session_manager.py` → PASS including `session_start → session_kill → session_start` (new COMSOL server on a new port, model create OK, clean stop). The `session_kill` docstring is now correct. |
| BUG-5 | medium | **FIXED** (results-tools, found by lead) | `result_* kind="volume"` on 2-D | 2-D `kind="volume"` previously selected 3-D `*Volume` features → “invalid dataset type / entity dimension not specified”. Verified fixed: 2-D model `result_average(kind="volume")` → `AvSurface` = **300.0000 K**, `result_minmax` → `MaxSurface`; also used successfully in the flow (`AvSurface`) and animation (`result_eval_all_solutions`, `AvSurface`) scenarios. |

Residual limitation observed while re-testing BUG-1: COMSOL refuses to disable some
auto-created default features (`FlException: 无法禁用对象 · 标记: ins1`); the tool
returns it as a structured `comsol_error`. This is a COMSOL 6.4 behaviour, not a
Python error; a clearer hint (“default feature cannot be disabled”) would help.

### Non-bugs confirmed (expected COMSOL behaviour, documented)

* Solving a study on a component without an explicit mesh is **not** an error: COMSOL
  auto-generates a default mesh and solves. `test_robustness.py` now records this as
  expected behaviour (it previously waited for a structured error).
* `MeshExport` has no VTU in COMSOL 6.4; `report` supports only HTML/DOCX (no PDF) —
  already documented by the domain agents; matches live observation.
* Cooperative `job_cancel` cannot interrupt a single monolithic solve; in the fast-job
  test the job completed before cancellation (status success) — matches documentation.

---

## 6. Acceptance against TEST_PLAN §L3/L4

| TEST_PLAN item | Status | Evidence |
|---|---|---|
| L3.1 3-D heat workflow end-to-end (model→geom→material→physics→mesh→solve→eval→plot→CSV→save) | **PASS** | §3 L3a, §4 |
| L3.2 Structural cantilever fixed+load→solve→displacement→plot | **PASS** (after BUG-2 fix) | u_x 1.2416e-5 m vs analytic 1.25e-5, mises 3.26e7 |
| L3.3 Laminar channel flow + velocity + streamline/surface plot | **PASS** | 19/19; 2-D streamline via explicit plot group (BUG-3 workaround) |
| L3.4 Transient heat animation GIF (≥5 frames, PIL) + native GIF | **PASS** | GIF 8 frames, native 8 frames, MP4 11 390 B |
| L3.5 ≥5 application-library projects across categories with timings | **PASS (5/5)** | §3 library table: heat transient, structural, electrostatics, parametric heat, acoustics eigenfrequency |
| L3.6 Internet projects (fetch 1–3 public models) | **PASS** | 3 public `.mph` downloaded + loaded + inspected; official 2 081-model library covered by L3.5 |
| L4 invalid inputs → ok:false + code + hint | **PASS (8/8)** | unknown model/parameter/path/primitive/entity/type/property/plotgroup/study; hints actionable |
| L4 async job submit→status→wait→result; cancel semantics | **PASS** | job success 6.1 s, mph+JSON artifacts; unknown-id errors; cooperative-cancel documented |
| L4 5 concurrent calls while solving, server responsive | **PASS** | 5/5 OK in 3.3–4.2 s |
| L4 restart/kill recovery | **PASS** (after BUG-4 fix) | `session_restart` works (10.3 s, model reload OK); `session_kill` → `session_start` recovery verified by `tests/live/test_session_manager.py` (new server, model create, clean stop). |
| L4 unicode save/plot, save/load round-trip, no zero-byte artifacts | **PASS** | `模型_温度.mph` 7.49 MB reloadable; `图像_温度.png` 400×300; zero-byte scan clean |
| L4 latency p50/p95 | **PASS** | §3 performance table |
| L1 profiles (`--check` full 274 / minimal 166) + resources | **PASS** | §2; 4/4 resources valid JSON |
| L0/L2 domain unit+l ive tests | see `docs/progress/*.md` | geometry 22 groups/30 tools PASS; physics 171 assertions PASS; material/mesh 79 checks PASS; study 34 tools with real solves; results 92/92 checks; plots/export 72/72 checks; animation 73 checks/13 artifacts; knowledge 15 unit + live PASS. Independently re-checked through the assembled MCP surface by the scenarios above. |

**Runtime target**: the eight QA scripts above total ≈ **6.5 min** of live wall time
(plus ~4 s for both `--check` profiles); the domains' own L2 suites add ≈ 5 min. The
whole QA cycle is well under the 30-minute budget.

---

## 7. Limitations / caveats

1. Test scope is the MCP tool surface; exotic domain-specific features (RF Touchstone
   runs, particle tracing, optimisation/sensitivity, 1-D/axisymmetric workflows) are
   covered by the domain agents' own L2 suites, not re-derived here.
2. The structural workflow uses a 3-D `TotalForce`/traction equivalent; the exact
   force-type handling was the subject of BUG-2 (fixed for `ForceArea`; the fix was
   verified live).
3. Public internet models were **loaded and inspected**, not solved: third-party `.mph`
   models may contain expensive or unsupported studies of unknown cost.
4. ~~`session_kill` cannot be recovered within the same MCP server process (BUG-4)~~ —
   fixed after this QA run: `session_kill` then `session_start` now recovers (verified
   by `tests/live/test_session_manager.py`). Use `session_restart` for normal
   reconnection; **all previously loaded models are lost** on restart/kill (save first).
5. COMSOL auto-meshes when a study runs without an explicit mesh; “solve without mesh”
   therefore does not produce an error.
6. Timings vary by ±20 % depending on how many COMSOL sessions run concurrently on the
   machine; the suite itself was run with up to 4 parallel private sessions.
7. Process hygiene: every scenario stops its private COMSOL session in its `finally`
   block (log line `private COMSOL session stopped`). After the suite the only live
   `comsolmphserver` on the machine belonged to the DSH-integrated MCP server's own
   session (parent process `DeepSeek Harness.exe`, started outside these QA scripts);
   no COMSOL processes were left behind by the QA scripts.
8. ~~`session_kill` note: after BUG-4's failed recovery attempts the MCP server process
   is unusable; the QA scripts still exit cleanly, but the server must be re-spawned.~~
   Fixed after this QA run (see §5 BUG-4): the stale MPh client link is cleared, so the
   server process remains usable.
9. The pre-existing `tests/live/mcp_e2e.py` contained guessed tool names from before the
   final tool surface and was superseded by the `tests/live/e2e_*.py` scenarios; it has
   been **deleted after this QA run** so users do not run a stale test.

---

## 8. Verdict

**The assembled COMSOL MCP server passes independent end-to-end acceptance.**

* 274-tool registry loads cleanly; 166-tool minimal profile is a valid curated subset.
* All six end-to-end workflows produce correct, analytically/numerically verified
  results and real artifacts (valid PNG/GIF/MP4/CSV/STEP/STL/HTML/mph), including
  animation and official-library projects.
* Error handling is structured and actionable across all tested invalid inputs; async
  jobs, MCP resources, unicode paths and performance are acceptable.
* **All QA-found defects are fixed and re-verified:** BUG-1 (`phys_toggle_feature`
  crash), BUG-2 (structural `BoundaryLoad` silently ignored), BUG-3 (2-D `plot_quick`
  group mapping + `streamline2d`) and BUG-5 (2-D `kind="volume"` results mapping) by
  the domain agents, and BUG-4 (`session_kill` recovery) by the lead after this report;
  see §5 for per-bug evidence.
* Recommendation: **ship**. `session_kill`/`session_restart` unload models by design —
  save first (`model_save`).
