"""Live test: model-library browser + load/run and knowledge tools on real COMSOL.

Runs against a PRIVATE isolated COMSOL 6.4 server started by ``tests/live/harness.py``
(the shared dev server only supports one client at a time).  Exercises the actual MCP
tool implementations:

* docs_list / docs_get / docs_search (guides + installed HTML help) / docs_workflow
* library_search / library_describe / library_list / library_stats (catalog only)
* library_load  — load an installed example model and inspect it
* library_run   — load + solve a quick model, save a solved copy into the workspace

The live test targets ``heat_conduction_in_slab`` (1D transient, stored run time
0.9 s) which is one of the 41 curated quick models.

Run with ``python tests/live/test_library.py``.  Expected runtime < 60 s after the
private COMSOL server has started (~10-25 s).
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "live"))
try:  # printable unicode on Windows consoles
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from harness import LiveSession  # noqa: E402

from comsol_mcp.config import load_settings  # noqa: E402
from comsol_mcp.core.executor import ComsolExecutor, JobManager  # noqa: E402
from comsol_mcp.core.models import ModelManager  # noqa: E402
from comsol_mcp.tools import common, knowledge_tools, library_tools  # noqa: E402
from comsol_mcp.tools.common import App  # noqa: E402


class FakeServer:
    """Captures the ``register``-ed tool functions without a real MCP server."""

    def __init__(self) -> None:
        self.tools: dict = {}

    def add_tool(self, fn, name=None, description=None, **kwargs) -> None:
        self.tools[name or fn.__name__] = fn


class HarnessSessionManager:
    """Minimal SessionManager-compatible adapter around a harness LiveSession.

    The harness owns the private COMSOL server + client; the MCP tools only need
    ``ensure()``/``client``/``status()`` from their session object, so we inject this
    adapter instead of starting a second client (COMSOL allows one client per process).
    """

    def __init__(self, live: LiveSession) -> None:
        self._live = live
        self.state = "connected"
        self.mode = live.mode

    @property
    def client(self):
        return self._live.client

    def connected(self) -> bool:
        return True

    def ensure(self):
        return self._live.client

    def status(self, elapsed_s=None) -> dict:
        data = {"ok": True, "state": "connected", "connected": True, "mode": self.mode,
                "version": str(self._live.client.version), "port": self._live.client.port,
                "models": sorted(self._live.client.names())}
        if elapsed_s is not None:
            data["start_elapsed_s"] = elapsed_s
        return data

    def start(self, **kwargs) -> dict:
        return self.status()

    def stop(self, **kwargs) -> dict:
        return {"ok": True, "state": "connected", "connected": True}


def main() -> int:
    failures: list[str] = []

    def check(name: str, condition: bool, detail: object = "") -> None:
        if condition:
            print(f"  PASS {name}")
        else:
            failures.append(f"{name}: {detail}")
            print(f"  FAIL {name}  {detail}")

    def call(tools: dict, tool_name: str, *args, **kwargs) -> dict:
        started = time.time()
        raw = tools[tool_name](*args, **kwargs)
        assert isinstance(raw, str), f"{tool_name} did not return a JSON string"
        data = json.loads(raw)
        print(f"    {tool_name}({', '.join(map(str, args))}) -> ok={data.get('ok')} "
              f"[{time.time() - started:.1f}s]")
        return data

    total_start = time.time()
    with LiveSession("library", create_model=False) as live:
        print(f"private COMSOL server ready in {live.connect_time:.1f}s "
              f"(mode={live.mode}, version={live.client.version})")
        settings = load_settings()
        settings.autostart = False
        executor = ComsolExecutor()
        adapter = HarnessSessionManager(live)
        app = App(settings=settings, session=adapter, executor=executor,
                  jobs=JobManager(executor), models=ModelManager(adapter))
        previous_app = common.APP
        common.APP = app
        try:
            server = FakeServer()
            knowledge_tools.register(server, app)
            library_tools.register(server, app)
            tools = server.tools

            # ------------------------------------------------------------------
            print("\n[1] knowledge tools")
            docs = call(tools, "docs_list")
            check("docs_list returns 13 guides",
                  docs.get("ok") and docs.get("count") == 13, docs.get("count"))
            check("docs_list reports help documentation",
                  docs.get("help_docs", {}).get("available") is True, docs.get("help_docs"))

            guide = call(tools, "docs_get", "physics_guide")
            check("docs_get(physics_guide) has real content",
                  guide.get("ok") and len(guide.get("content", "")) > 2000,
                  len(guide.get("content", "")))
            check("physics guide mentions BC aliases",
                  "HeatFluxBoundary" in guide.get("content", ""))

            guide_hits = call(tools, "docs_search", "heat flux boundary",
                              scope="guides", limit=3)
            check("docs_search(scope=guides) finds hits",
                  guide_hits.get("ok") and guide_hits.get("total_hits", 0) > 0,
                  guide_hits.get("total_hits"))
            check("guide search ranks physics_guide",
                  any(item["guide"] == "physics_guide"
                      for item in guide_hits.get("results", [])),
                  [item["guide"] for item in guide_hits.get("results", [])])

            t0 = time.time()
            help_hits = call(tools, "docs_search", "jacobian", scope="help", limit=3)
            help_elapsed = time.time() - t0
            check("docs_search(scope=help) finds installed COMSOL docs",
                  help_hits.get("ok") and help_hits.get("total_hits", 0) > 0,
                  help_hits.get("total_hits"))
            check("help search is fast (< 6 s first call)",
                  help_elapsed < 6.0, f"{help_elapsed:.1f}s")
            first_help = (help_hits.get("results") or [{}])[0]
            check("help result has title/path/snippet",
                  all(first_help.get(key) for key in ("title", "path", "snippet")),
                  list(first_help))

            workflow = call(tools, "docs_workflow", "steady heat transfer")
            check("docs_workflow recommends steady_heat_transfer",
                  workflow.get("matched") and
                  workflow.get("workflow", {}).get("name") == "steady_heat_transfer",
                  workflow.get("workflow", {}).get("name"))

            # ------------------------------------------------------------------
            print("\n[2] model library browsing")
            search = call(tools, "library_search", "heat transfer", limit=5)
            check("library_search('heat transfer') returns results",
                  search.get("ok") and search.get("total_hits", 0) > 10,
                  search.get("total_hits"))
            check("library_search results carry ids/physics",
                  bool(search.get("results")) and bool(search["results"][0].get("id")),
                  search.get("results", [{}])[0])
            print("      top result:", search["results"][0]["id"])

            filtered = call(tools, "library_search", None, physics="SolidMechanics",
                            study_type="Stationary", quick_only=True, limit=5)
            check("library_search(physics+study+quick filters) returns results",
                  filtered.get("ok") and filtered.get("total_hits", 0) > 10,
                  filtered.get("total_hits"))
            check("filtered results are quick models",
                  all((item.get("time_s") is not None and item["time_s"] < 60)
                      or item.get("size_mb", 0) < 10
                      for item in filtered.get("results", [])),
                  filtered.get("results"))

            listing = call(tools, "library_list", module="Heat_Transfer_Module", limit=5)
            check("library_list(module=Heat_Transfer_Module) groups models",
                  listing.get("ok") and listing.get("total", 0) > 100
                  and len(listing.get("groups", [])) == 1,
                  (listing.get("total"), listing.get("groups")))
            stats = call(tools, "library_stats")
            check("library_stats reports >= 2000 models",
                  stats.get("ok") and stats.get("models", 0) >= 2000, stats.get("models"))

            described = call(tools, "library_describe", "heat_conduction_in_slab")
            check("library_describe identifies physics/studies",
                  described.get("ok")
                  and "HeatTransfer" in described.get("physics", [])
                  and "Transient" in described.get("studies", []),
                  (described.get("physics"), described.get("studies")))
            doc = described.get("doc") or {}
            check("library_describe finds the model documentation PDF",
                  bool(doc.get("available") and doc.get("pdf")
                       and Path(doc["pdf"]).is_file()), doc)
            check("library_describe includes the curated test-case metadata",
                  described.get("curated_test_case", {}).get("tier") == "core",
                  described.get("curated_test_case"))

            # ------------------------------------------------------------------
            print("\n[3] library_load (real COMSOL)")
            loaded = call(tools, "library_load", "heat_conduction_in_slab",
                          name="lib_load_slab")
            check("library_load succeeded", loaded.get("ok") is True, loaded.get("error"))
            if loaded.get("ok"):
                model_info = loaded.get("model") or {}
                check("model registered in COMSOL session",
                      model_info.get("name") == "lib_load_slab"
                      and app.models.current_name() == "lib_load_slab",
                      (model_info, app.models.current_name()))
                description = loaded.get("description") or {}
                check("loaded model is inspectable (physics + studies + solutions)",
                      bool(description.get("physics"))
                      and bool(description.get("studies"))
                      and bool(description.get("solutions")),
                      {key: description.get(key) for key in
                       ("physics", "studies", "solutions")})
                print("      model tree:", description.get("physics"),
                      description.get("studies"), description.get("solutions"))

            # ------------------------------------------------------------------
            print("\n[4] library_run (load + solve + save, real COMSOL)")
            run = call(tools, "library_run", "heat_conduction_in_slab",
                       name="lib_run_slab")
            check("library_run succeeded", run.get("ok") is True,
                  (run.get("error"), run.get("hint")))
            if run.get("ok"):
                timing = run.get("timing") or {}
                saved = run.get("saved") or {}
                saved_path = Path(saved.get("path", ""))
                check("library_run saved a solved .mph copy",
                      saved_path.is_file() and saved_path.stat().st_size > 100_000,
                      (saved, saved_path))
                check("library_run produced a solution", bool(run.get("solutions")),
                      run.get("solutions"))
                check("library_run reports study tags/timing",
                      bool(run.get("studies")) and timing.get("solve_s", 999) < 120,
                      (run.get("studies"), timing))
                check("saved model is inside the workspace artifact root",
                      str(saved_path).startswith(str(Path(settings.artifact_root))),
                      saved_path)
                print(f"      solved {run['library']['id']} in {timing.get('solve_s')}s; "
                      f"saved {saved_path} ({saved.get('size')} bytes)")

            # ------------------------------------------------------------------
            print("\n[5] error handling")
            bad = call(tools, "library_load", "/no/such/model_does_not_exist.mph")
            check("invalid library reference -> structured error",
                  bad.get("ok") is False and bad.get("code") and bad.get("hint"),
                  bad)
            bad_run = call(tools, "library_run", "definitely_not_a_model_xyz")
            check("invalid library_run reference -> structured error",
                  bad_run.get("ok") is False and bad_run.get("code"), bad_run)
        finally:
            common.APP = previous_app

    elapsed = time.time() - total_start
    print()
    if failures:
        print(f"FAIL: {len(failures)} check(s) failed ({elapsed:.1f}s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"PASS: model library + knowledge tools live test ({elapsed:.1f}s including "
          f"private COMSOL server start)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        print("FAIL: unhandled exception\n" + traceback.format_exc())
        raise SystemExit(1)
