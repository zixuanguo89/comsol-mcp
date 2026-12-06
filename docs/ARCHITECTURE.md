# Architecture

## Design goals

1. **Completeness** — a COMSOL workflow needs hundreds of operations. Instead of
   hard-coding one tool per API call, the server provides three layers:
   * curated domain tools (`geom_*`, `phys_*`, `mesh_*`, `study_*`, `result_*`,
     `plot_*`, `anim_*`, `export_*`, ...) that are ergonomic for LLM agents,
   * a **generic model-tree layer** (`tree_*`) that can browse and edit *any*
     node of the COMSOL model tree using live property introspection,
   * a **raw escape hatch** (`java_eval`) that executes arbitrary Java API calls
     through JPype when even the generic layer is not enough.
2. **Discoverability** — the complete COMSOL 6.4 type registry (932 physics
   interfaces, 7,343 physics feature types, 97 geometry features, 51 mesh
   features, 81 study features, ...) is extracted from COMSOL's own completion
   databases and shipped with the package, so agents can discover valid type
   names before touching the model (`catalog_*` tools).
3. **Reliability** — all COMSOL API access is serialized through one worker
   thread; the COMSOL model lives in a separate `comsolmphserver` process so a
   solver crash cannot kill the MCP server; sessions can be restarted and
   reconnected; long solves run as cancellable background jobs; every failure
   is translated into a structured error with an actionable hint.
4. **Offline-first** — no network is needed: type catalogs, material library
   index, COMSOL model-library index and documentation are all extracted from
   the local COMSOL installation.

## Runtime topology

```
┌──────────────────────────┐    MCP (stdio / HTTP)   ┌─────────────────────────────┐
│  MCP client (DSH, Claude,│ <---------------------> │  comsol-mcp server process  │
│  Codex, opencode, ...)   │                         │                             │
└──────────────────────────┘                         │  MCPServer (mcp>=2)         │
                                                     │  ├── tools (auto-discovery) │
                                                     │  ├── resources comsol://    │
                                                     │  ├── App context            │
                                                     │  │   ├── SessionManager     │
                                                     │  │   ├── ModelManager       │
                                                     │  │   ├── ComsolExecutor ────┼──┐
                                                     │  │   └── JobManager         │  │
                                                     │  └── catalogs / knowledge   │  │
                                                     └─────────────────────────────┘  │
                                                                                      │ 1 worker thread
                                                                                      │ (serialized calls)
                                                                ┌─────────────────────┘
                                                                ▼
                                                   ┌───────────────────────────┐
                                                   │ JPype JVM + MPh client    │
                                                   │ ModelUtil.connect(...)    │
                                                   └─────────────┬─────────────┘
                                                                 │ COMSOL protocol
                                                                 ▼
                                                   ┌───────────────────────────┐
                                                   │ comsolmphserver.exe       │
                                                   │ (separate process, all    │
                                                   │  solving / rendering)     │
                                                   └───────────────────────────┘
```

* **Client–server mode** is the default (`COMSOL_MCP_SESSION_MODE=client-server`):
  the COMSOL server process is started with `-graphics` (needed for image and
  animation export) and `-multi on` when shared. It can be restarted without
  restarting the MCP server.
* **Stand-alone mode** (`stand-alone`) runs the model in-process (faster API
  round-trips, no external process). Good for pure API scraping; not needed
  for normal use.

## Key components

| Module | Responsibility |
|---|---|
| `config.py` | Settings from env (`COMSOL_MCP_*`) and JSON, path discovery, workspace layout |
| `errors.py` | Typed errors, COMSOL-message → actionable hint mapping, structured JSON |
| `catalog.py` | COMSOL type catalogs (shipped JSON) with search helpers |
| `core/jutil.py` | Python↔Java conversion (`jcast/jset/jget`), JSON normalisation, entity helpers |
| `core/session.py` | COMSOL server life-cycle: start / connect / stop / restart, module detection |
| `core/executor.py` | Single-thread executor (COMSOL is not thread-safe) + job manager |
| `core/models.py` | Model registry: create/load/save/clone/snapshot, current model, stale-state reset |
| `core/tree.py` | Universal tree navigation: path resolution (labels or tags), children, properties, create/remove, selections, find, dump |
| `core/workspace.py` | Artifact/run directories, safe file names |
| `tools/*.py` | MCP tool modules; each defines `register(server, app)` and is auto-discovered |
| `tools/common.py` | App context, `run_tool` (executor + error translation), `add_tool` |
| `tools/resources.py` | `comsol://` MCP resources (status, models, tree, parameters, workspace) |

## Threading model

* The MCP SDK runs synchronous tool functions in a worker thread pool.
* Every tool that touches COMSOL calls `run_tool(fn)`, which submits `fn` to the
  **single-threaded `ComsolExecutor`** and waits. This guarantees COMSOL calls
  never interleave.
* Long-running work (solves, animations, batch evaluations) is submitted as a
  `Job` via `JobManager`, which runs on the same executor thread but reports
  progress/artifacts and can be polled/cancelled through `job_*` tools.
* `session_status`, `job_status`, `job_list` do not need the executor when COMSOL
  is idle; they read cached state.

## Persistence / artifacts

```
<workdir>/
├── artifacts/<model>/<timestamp>_<operation>/   # plots, animations, CSV, reports
├── models/                                      # saved .mph files
├── logs/comsol_mcp.log
└── .scratch/                                    # snapshots, clone temp files
```

Exports always return absolute paths. Tools that produce images can also return
the image inline when the client supports MCP image content.

## Extending

Add a module `src/comsol_mcp/tools/<domain>_tools.py` with a
`register(server, app)` function; `server.py` auto-discovers it. See
`docs/DEVELOPMENT.md` for the full contract, testing harness and clientapi
quirks (`jcast` overloads, entity dimensions, per-format export filenames).
