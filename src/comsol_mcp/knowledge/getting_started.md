# Getting Started with the COMSOL MCP Server

This server drives a locally installed **COMSOL Multiphysics 6.4** through its Java
API (MPh/JPype). You do not need to open the COMSOL GUI: everything — geometry,
materials, physics, mesh, studies, results, plots, animations, exports and reports —
is controlled through MCP tools that speak JSON.

## Requirements

* COMSOL Multiphysics 6.4 installed at `C:\Program Files\COMSOL\COMSOL64`
  (the path is auto-detected; override with `COMSOL_MCP_COMSOL_ROOT`).
* A valid COMSOL license (any module used by the model must be licensed).
* Python 3.10+ with `mcp`, `mph`, `jpype1`, `numpy`, `Pillow` (already installed for
  this deployment).

## First steps (in this order)

1. `comsol_capabilities` — server version, catalog sizes, session state, workspace paths.
   This call does not start COMSOL.
2. `health_check` — verify Python packages, COMSOL installation, license access and
   workspace writability. Fix anything it reports before modelling.
3. `session_start` — start (or connect to) COMSOL. First start takes 10–30 s; later calls
   are instant. `session_status` shows the version, licensed modules, port and uptime.
4. `model_create(dimension=3)` — create the current model with `comp1` + `geom1`.
   Use `dimension=2` or `dimension=1` for smaller/faster models.
5. Build the model in the standard COMSOL order (see `workflow_overview`),
   solve, inspect results, then `model_save(path=...)`.

## Session management rules

* Call `session_status` before a batch of work; start COMSOL only when needed.
* The COMSOL session is a single shared process: all tool calls are serialised on one
  worker thread, so parallel MCP calls queue up instead of corrupting the model.
* `session_stop` stops the client and the server it owns; `session_restart` recovers
  from a hung server. `session_kill` is the emergency escape hatch for a stuck process.
* Never start a second COMSOL server manually while the MCP server is running.

## Where files go

| Kind | Location |
|---|---|
| Saved models | `<workdir>/models` (`model_save` default) |
| Artifacts (PNG, GIF, MP4, CSV, report) | `<workdir>/artifacts/<model>/<timestamp>_<kind>/` |
| Scratch / snapshots | `<workdir>/.scratch` |
| Logs | `<workdir>/logs/comsol_mcp.log` |

The default `<workdir>` is `comsol_workspace` next to the server process' working
directory. `comsol_capabilities` and `server_info` print the exact paths. All export
tools return **absolute paths** so you can open the files or attach them directly.

## A 10-line first run (3D heat conduction)

```
session_start
model_create(dimension=3, name="FirstHeat")
parameter_set({"L":"0.1[m]","T0":"293.15[K]","q0":"1e4[W/m^2]"})
geom_primitive(kind="Block", size=["L","L","L"])
geom_build
mat_add("Copper")
phys_add(type="HeatTransfer", geom="geom1")
phys_add_bc(interface="ht", bc="temperature", selection=[1], properties={"T0":"T0"})
phys_add_bc(interface="ht", bc="heat_flux", selection=[6], properties={"q0":"q0"})
mesh_create_sequence; mesh_auto_size(6); mesh_build
study_create(steps=[{"type":"Stationary"}]); study_solve()
result_eval_global(["T"]); plot_quick("T", plot_type="surface")
```

Exact signature details live in each tool's description; the guides below explain the
concepts behind them.

## Conventions used by all tools

* Model references: `model` argument takes a model name or COMSOL tag (`mod1`), or `None`
  for the current model. `model_list` shows what is loaded.
* Tags vs labels: **tags** (`ht`, `blk1`, `std1`) are what tools use; labels are GUI text.
* Expressions include units in brackets: `"0.1[m]"`, `"300[K]"`, `"1e4[W/m^2]"`.
* Entity numbers are per-dimension: in 3D, domains = dim 3, boundaries = dim 2,
  edges = dim 1, points = dim 0. In 2D, domains = 2, boundaries = 1, points = 0.
* Every tool returns compact JSON. Failures return `{"ok": false, "code": ..., "error": ...,
  "hint": ...}` — read `hint` first, it usually names the next tool to call.

## Built-in knowledge

* `docs_list` / `docs_get(name=...)` — 13 curated guides (this file included).
* `docs_search(query=..., scope="guides"|"help")` — search the guides, or the complete
  offline COMSOL HTML documentation installed on this machine.
* `docs_workflow(goal=...)` — recommended tool sequence for a modelling goal.
* `library_search` / `library_load` — 2,081 installed COMSOL example models to learn
  from or reuse as a starting point.
