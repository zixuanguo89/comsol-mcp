# Test Plan — COMSOL MCP

The final product must be verified against real COMSOL 6.4 runs. This plan is the
acceptance matrix; `docs/TEST_REPORT.md` records the actual results and evidence.

## Environments

| Item | Value |
|---|---|
| COMSOL | 6.4 (build 293), all modules licensed, `C:\Program Files\COMSOL\COMSOL64` |
| Python | 3.13, `mph 1.4.0`, `jpype1 1.8.1`, `mcp 2.3.0`, numpy, Pillow, imageio(+ffmpeg) |
| Dev server | shared `comsolmphserver` on port 2059 (`scripts/dev_server.py`) |
| Clients | MCP stdio (`tests/live/mcp_smoke.py`), DeepSeek Harness |

## Levels

### L0 — unit tests (no COMSOL)
`python -m pytest tests/unit -q`
* catalog loading/mapping (932 interfaces, 7343 features, geometry/mesh/study/results),
* tree path parsing/resolution helpers,
* JSON normalisation, error translation,
* settings/workspace/job manager,
* knowledge/model-library index parsing.

### L1 — protocol tests
* `initialize` handshake, `tools/list` (all modules discovered, no duplicate names),
* `resources/list` + `resources/read` for `comsol://status`, `comsol://models`,
  `comsol://catalogs/summary`, `comsol://workspace`,
* tool errors are structured JSON with `ok:false`, `code`, `hint`,
* server starts in < 10 s without COMSOL and does not crash when COMSOL is absent.

### L2 — component tests (per domain, real COMSOL)
Every domain agent provides `tests/live/test_<domain>.py`; each script builds a
small model with direct Java calls and asserts real output for every tool.

| Domain | Key assertions |
|---|---|
| session/model | start, status, modules count ≥ 40, create/save/load/clone/rename/remove, snapshot, restart+reconnect, stop, unicode path save |
| geometry | block+hole difference, union, fillet, extrude, 2D/3D/axisym, entity info counts, box selection → correct boundary ids, volume/area measures, STL/STEP export, import round-trip, delete/reorder features |
| materials | library catalog ≥ 200 materials, add Copper/Silicon/Water, property readback (k, rho, Cp), manual material, assignment selection |
| physics | 7+ interfaces created (HeatTransfer, SolidMechanics, LaminarFlow, Electrostatics, PressureAcoustics, EM waves, DilutedSpecies), BC creation with selections, property get/set, multiphysics couplings, error hints |
| mesh | FreeTet/FreeTri/Map/Sweep/BndLayer, size presets, stats (elements, quality 0<q≤1), element counts, STL/VTU export, import |
| study/solver | stationary, transient (time steps), eigenfrequency, frequency, parametric sweep (3 points), async job poll, solver sequence inspection, cancel semantics |
| results | EvalGlobal/EvalPoint/IntVolume/IntSurface/Av/Min/Max/MassProperties, cut plane dataset, table, CSV data export (parse rows), complex values, multi-solution values |
| plots | PlotGroup1D/2D/3D, Surface/Volume/Slice/Isosurface/Contour/Arrow/Streamline/LineGraph, PNG export (valid PIL image, requested dimensions), JPEG/BMP optional |
| export/report | mesh STL/VTU, geometry STEP/STL, model Java/mph, report generate (format confirmed live), file sizes > 0 |
| animation | native Animation GIF, image sequence frames, custom pipeline GIF ≥ 8 frames (PIL frame count), MP4 > 5 KB (ffmpeg), parametric sweep animation, preview frame |
| knowledge/library | docs_get/list/search, library index ≥ 2000 models, library_search, load + run a quick application-library model |
| resources | `comsol://` resources return valid JSON |

### L3 — integrated end-to-end workflows (MCP tools only)
Run through the MCP stdio client (like an AI agent), not direct Java:

1. **3D heat sink/conduction**: model → params → geometry (block + fins) →
   material → heat transfer BCs → mesh → stationary solve → global/point eval →
   surface plot PNG → CSV → save. (~30-60 s)
2. **Structural cantilever**: fixed constraint + load → solve → displacement →
   plot + image.
3. **Micromixer / channel flow**: laminar flow water, inlet/outlet, solve →
   velocity eval → streamline plot → animation of concentration/time.
4. **Capacitor (electrostatics)**: two electrodes, potential/ground, solve →
   capacitance via energy integral → field plot.
5. **Application-library real projects** (official COMSOL 6.4 models, e.g. from
   `research/test_cases.json`): heat transient, structural/electrostatics,
   flow/acoustics, parametric sweep. Load via `library_*` / `model_load`, solve,
   evaluate, animate. At least 5 models across categories; report timings.
6. **Internet projects**: attempt to fetch 1-3 publicly downloadable COMSOL
   models from comsol.com; if not accessible, state it and use the installed
   official application library (2,081 models) as real-project coverage.

### L4 — robustness & performance
* invalid inputs → `ok:false` + actionable `hint` (unknown model, wrong property,
  unknown node path, invalid type, solving without mesh, bad entity id),
* async solve job: submit → status → wait → result; cancel a multi-step job,
* concurrent calls: 5 parallel tool calls while a solve runs; server responds,
* session restart mid-workflow; `session_kill` recovery path,
* memory/CPU: no runaway COMSOL processes left after tests; `--check` startup < 10 s,
* latency: session_status/tree_children/parameter_set p50/p95; solve overhead,
* artifact/cleanup: workspace paths created, files non-empty, no partial files.

## Acceptance

* All L0/L1/L2 scripts PASS.
* L3 workflows produce real artifacts: `.mph`, PNG (valid), GIF with ≥ 5 frames,
  MP4 (> 5 KB, when ffmpeg available), CSV with numeric rows, report file.
* L4 has zero unhandled crashes; known limitations documented (e.g. cooperative
  cancellation of monolithic solves, report formats available headless).
* `docs/TEST_REPORT.md` includes the exact commands and observed outputs.
