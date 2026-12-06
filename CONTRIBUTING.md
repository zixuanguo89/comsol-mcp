# Contributing to comsol-mcp

Thanks for your interest! This is an independent open-source MCP server for
COMSOL Multiphysics. Contributions are welcome — bug reports, new tools, docs,
and test cases.

## Requirements

* Windows 10/11 (primary target; client–server mode is cross-platform in principle
  but only Windows + COMSOL 6.4 has been tested)
* COMSOL Multiphysics **6.x** installed locally (a valid licence is required;
  all add-on modules are optional but unlock more physics interfaces)
* Python **3.10+** with `mph`, `jpype1`, `mcp>=2`, `numpy`, `Pillow`
  (`pip install -e ".[dev]"`), optional `imageio` + `imageio-ffmpeg` for MP4 output

```powershell
git clone <your-fork>
cd comsol-mcp
python -m pip install -e ".[dev]"
copy config\claude_desktop_config.json %APPDATA%\Claude\claude_desktop_config.json  # optional
python -m comsol_mcp --check
```

## Repository layout

```
src/comsol_mcp/          server package (server.py, config.py, catalog.py, core/, tools/)
src/comsol_mcp/catalogs/ shipped type catalogs extracted from the COMSOL installation
src/comsol_mcp/knowledge/ curated guides served by the docs_* tools
tests/unit/              pure-Python tests (no COMSOL needed)
tests/live/              integration tests against real COMSOL (each starts its own session)
scripts/                 dev server, catalog generator, tool-reference generator, test runner
docs/                    user guide, tool reference, architecture, test report
```

## Architecture in one minute

* `server.py` creates an `MCPServer` (mcp>=2) and **auto-discovers** every module in
  `comsol_mcp/tools/` that defines `register(server, app)`.
* All COMSOL access is serialized through a single-thread executor
  (`core/executor.py`); long solves are background jobs.
* `core/jutil.py` wraps MPh/JPype conversions (`jcast`, `jset`, `jget`) — always use
  these for property writes to avoid JPype overload ambiguity.
* `core/tree.py` provides generic model-tree navigation used by the `tree_*` tools.
* The COMSOL model lives in a separate `comsolmphserver` process (client–server mode),
  so a solver crash cannot kill the MCP server.

## Adding a tool

1. Create `src/comsol_mcp/tools/<domain>_tools.py`:

```python
from .common import App, add_tool, run_tool

def register(server, app: App) -> None:
    def my_domain_do_something(value: float, model: str | None = None) -> str:
        """One-line description shown to the LLM.

        Args:
            value: what the number means and its unit.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            # ... use m.java / core.jutil ...
            return {"value": value, "tag": "..."}
        return run_tool(_run)

    add_tool(server, my_domain_do_something)
```

2. Rules: sync tool functions; return `run_tool(...)`; JSON results must be bounded;
   file artifacts go under `app.settings.artifact_root` and return absolute paths;
   discover type strings with `catalog_*` helpers in `catalog.py`; use
   `tree.props`/`tree.children_of` instead of guessing property names.
3. No edits to `server.py` are needed — just restart the server.

## Testing

```powershell
# pure logic, no COMSOL required
python -m pytest tests/unit -q

# one MCP stdio smoke test (starts a private COMSOL session)
python tests/live/mcp_smoke.py

# one domain's live test
python tests/live/test_geometry.py
python tests/live/test_animation.py

# end-to-end scenarios (each starts its own MCP server + COMSOL session)
python tests/live/e2e_heat.py
python tests/live/e2e_animation.py
```

Notes:
* A COMSOL server accepts **one client at a time** — each test process starts and
  stops its own COMSOL server (`tests/live/harness.py`).
* Keep live tests small (coarse meshes, 0.1 m-scale geometry) so they run in
  seconds; the full live suite takes a few minutes.
* Add assertions on real numbers/artifacts (Pillow for images, frame counts for GIF,
  CSV parsing for data).

## Before opening a PR

* `python -m pytest tests/unit -q` passes.
* Your live test passes and the output is included in the PR description.
* Docstrings: first paragraph is the tool description; include units and an example
  value; use an `Args:` section.
* No COMSOL licence files, proprietary model files, or machine-specific absolute
  paths in the diff.
* Update `docs/TOOL_REFERENCE.md` if you added tools:
  `python scripts/gen_tool_reference.py`.

## Reporting bugs

Include: COMSOL version/build, Python version, the MCP tool name + arguments, the
full JSON response (`ok:false` responses include a `code` and often a `hint`), and a
minimal reproduction. For solver issues add the model problems
(`model_problems`) and the study log (`study_log`).

## License

By contributing you agree that your contributions are licensed under the MIT
License (see [LICENSE](LICENSE)).
COMSOL is a trademark of COMSOL AB; this project is not affiliated with COMSOL AB.
