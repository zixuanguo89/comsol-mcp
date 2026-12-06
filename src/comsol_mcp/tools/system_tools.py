"""MCP tools: capabilities, catalogs, health checks and built-in knowledge."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

from .. import catalog
from ..config import settings as current_settings
from .common import App, add_tool, dumps, run_tool

INSTRUCTIONS = """# COMSOL Multiphysics MCP (273 tools, COMSOL 6.x)

This server drives the locally installed COMSOL Multiphysics through its Java
client API: full model building (geometry, materials, physics, multiphysics,
mesh), solving (all study types), results evaluation, plotting, simulation
animations (GIF/MP4), data/file/report export, plus the official COMSOL example
model library (2,081 models) and a curated knowledge base.

## Typical workflow
1. `session_start` (once per session; `session_status` to check) then
   `model_create(dimension=3)` (2 for 2D, 1 for 1D).
2. `parameter_set(...)` early; build geometry with `geom_primitive`,
   `geom_boolean`, `geom_transform`, `geom_extrude`, `geom_build`.
   Find entity numbers for boundary conditions with `geom_entity_info`
   (entity_dim: 3=domains, 2=boundaries, 1=edges) and
   `geom_selection_actions`.
3. Materials: `mat_library_search` -> `mat_add`, or `mat_create` for manual
   properties; assign with `mat_assign`.
4. Physics: `phys_add(type="HeatTransfer")`, then `phys_add_bc` (friendly
   aliases such as temperature/heat_flux/inlet/outlet/fixed/ground) or
   `phys_add_feature` + `phys_set_property` / `phys_set_selection`.
   Couplings: `multiphysics_add`.
5. Mesh: `mesh_create_sequence` -> `mesh_auto_size` / `mesh_set_size` ->
   `mesh_build` -> `mesh_stats`.
6. Study: `study_stationary` / `study_transient` / `study_eigenfrequency` /
   `study_frequency` / `study_parametric` (create + solve), or fine-grained
   `study_create` + `study_add_step` + `study_solve`. Long solves:
   `study_solve_async` then `job_status` / `study_solve_wait`.
7. Results: `result_eval_point`, `result_integrate`, `result_average`,
   `result_minmax`, `result_eval_global`, `result_export_data`,
   `result_eval_all_solutions`; datasets via `dataset_create`.
8. Visuals: `plot_quick(expr="T")` for a one-call rendered PNG;
   `plot_group_create` + `plot_add_feature` + `plot_export_image` for full
   control; `visual_view_image` shows an exported image inline.
9. Animation (flagship): `anim_quick(expr="T", formats=["gif","mp4"])` or
   `anim_create(plotgroup=...)`; native COMSOL animation via `anim_export`;
   `visual_view_animation` shows sampled frames inline.
10. Export/report: `export_model_file`, `export_model_java`, `export_mesh`,
    `export_geometry`, `report_create` + `report_add_section` +
    `report_generate` (HTML/DOCX). Save with `model_save`.

## Rules of thumb
- Always check `session_status`; call `session_start` if disconnected. One
  COMSOL server accepts one client only — never share a COMSOL server between
  MCP clients.
- Discover valid type strings with `catalog_*` tools (932 physics interfaces,
  7,343 physics features, 97 geometry features, 51 mesh features, 81 study
  steps): `catalog_physics_interfaces`, `catalog_physics_features`,
  `catalog_geometry_features`, `catalog_mesh_features`,
  `catalog_study_features`, `catalog_types`.
- Unsure about a node's property names? `tree_properties` / `tree_info` first,
  then `tree_set_property`; `tree_children` browses anything in the model tree.
- Need domain guidance? `docs_workflow(goal=...)`, `docs_get(name=...)`,
  `docs_search(query=...)`; need a real example project? `library_search` ->
  `library_describe` -> `library_load`/`library_run`.
- Entity dimensions: 3=domains, 2=boundaries/faces, 1=edges, 0=points (3D);
  in 2D: 2=domains, 1=boundaries, 0=points.
- Expressions carry units: "400[K]", "1e4[W/m^2]", "0.1[m]".
- Every export returns an absolute path under the workspace artifact_root.
- Ultimate escape hatch: `java_eval(code=...)` executes Python against the live
  Java API objects (model, jm, client, jcast/jset/jget, tree).
"""


def register(server, app: App) -> None:
    def comsol_capabilities() -> str:
        """Server capabilities: session state, licensed modules, catalogs, settings.

        Call this first to learn what is available without starting COMSOL.
        """
        settings = app.settings
        tool_count = 0
        domains: dict[str, int] = {}
        try:
            tools = list(server._tool_manager._tools)  # noqa: SLF001 - introspection
            tool_count = len(tools)
            for name in tools:
                domains[name.split("_")[0]] = domains.get(name.split("_")[0], 0) + 1
        except Exception:
            pass
        data = {
            "server": {"name": "comsol-mcp", "version": "1.0.0", "tool_count": tool_count,
                       "tool_profile": settings.tool_profile, "tool_domains": dict(sorted(domains.items()))},
            "session": app.session.status(),
            "licensed_modules_hint": "call session_start then session_status to list licensed products",
            "catalogs": catalog.summary(),
            "settings": {
                "comsol_root": settings.comsol_root,
                "workdir": settings.workdir,
                "artifact_root": settings.artifact_root,
                "model_root": settings.model_root,
                "default_cores": settings.cores,
                "autostart": settings.autostart,
                "solve_timeout_s": settings.solve_timeout,
                "tool_profile": settings.tool_profile,
            },
            "python": {"version": sys.version.split()[0], "platform": platform.platform()},
            "workflow": [
                "session_start -> model_create",
                "parameter_set -> geom_* -> mat_* -> phys_* -> mesh_*",
                "study_* -> result_* -> plot_* -> anim_* -> export_* -> model_save",
            ],
        }
        return dumps({"ok": True, **data})

    def health_check() -> str:
        """Check Python packages, COMSOL installation, license and workspace readiness."""
        problems: list[str] = []
        info = {}
        for module in ("mph", "jpype", "numpy", "PIL", "mcp"):
            try:
                imported = __import__(module)
                info[module] = getattr(imported, "__version__", "ok")
            except Exception as exc:
                info[module] = f"MISSING ({exc})"
                problems.append(f"Python package '{module}' unavailable")
        settings = current_settings()
        comsol = Path(settings.comsol_root) if settings.comsol_root else None
        info["comsol_root"] = str(comsol) if comsol else None
        info["comsol_found"] = bool(comsol and comsol.exists())
        if not info["comsol_found"]:
            problems.append("COMSOL installation not found; set COMSOL_MCP_COMSOL_ROOT")
        info["ffmpeg"] = settings.ffmpeg_path or None
        if not settings.ffmpeg_path:
            problems.append("ffmpeg not found: MP4 animation output will fall back to GIF")
        for key, path in (("workdir", settings.workdir), ("artifacts", settings.artifact_root),
                          ("models", settings.model_root)):
            try:
                Path(path).mkdir(parents=True, exist_ok=True)
                test = Path(path) / ".write_test"
                test.write_text("ok", encoding="utf-8")
                test.unlink()
                info[f"{key}_writable"] = True
            except Exception as exc:
                info[f"{key}_writable"] = False
                problems.append(f"{key} not writable: {exc}")
        session_info = app.session.status()
        info["session"] = {k: session_info[k] for k in
                           ("state", "connected", "version", "mode", "port", "modules")}
        return dumps({"ok": not problems, "problems": problems, "info": info})

    # ------------------------------------------------------------------
    # Catalogs
    # ------------------------------------------------------------------
    def catalog_physics_interfaces(dimension: str | None = None, query: str | None = None,
                                   limit: int = 200) -> str:
        """List COMSOL physics interface types (932 available in COMSOL 6.4).

        Args:
            dimension: geometry dimension filter: "3", "2", "1", "2DAxi", "Global".
            query: substring filter on type name or description (e.g. "heat", "electro").
            limit: maximum number of results.
        """
        return dumps({"ok": True,
                      "interfaces": catalog.physics_interfaces(dimension, query, limit)})

    def catalog_physics_features(interface: str, dimension: str | None = None,
                                 query: str | None = None) -> str:
        """List the feature types (boundary/domain conditions) allowed in a physics interface.

        Args:
            interface: interface type name, e.g. "HeatTransfer", "SolidMechanics",
                       "LaminarFlow", "Electrostatics", "PressureAcoustics".
            dimension: restrict to a dimension ("3", "2", ...) when ambiguous.
            query: substring filter (e.g. "flux", "inlet", "fixed").
        """
        return dumps({"ok": True,
                      "interface": interface,
                      "features": catalog.physics_features(interface, dimension, query)})

    def catalog_geometry_features(dimension: str = "3", query: str | None = None) -> str:
        """List geometry feature types available for a dimension (primitives, booleans, transforms, ...)."""
        return dumps({"ok": True, "features": catalog.geometry_features(dimension, query)})

    def catalog_mesh_features(dimension: str = "3", query: str | None = None) -> str:
        """List mesh feature types available for a dimension (FreeTet, Sweep, Size, BndLayer, ...)."""
        return dumps({"ok": True, "features": catalog.mesh_features(dimension, query)})

    def catalog_study_features(query: str | None = None) -> str:
        """List study step and study feature types (Stationary, Transient, Eigenfrequency, ...)."""
        return dumps({"ok": True, "features": catalog.study_features(query)})

    def catalog_types(category: str) -> str:
        """List a registry of result/mesh/solver types.

        Args:
            category: plot | plot_features | numerical | dataset | export | function | solver | common.
        """
        category_l = category.strip().lower()
        lookup = {
            "plot": lambda: [t["type"] for t in catalog.plot_groups()],
            "plotgroup": lambda: [t["type"] for t in catalog.plot_groups()],
            "plot_features": lambda: [t["type"] for t in catalog.plot_features()],
            "plot_feature": lambda: [t["type"] for t in catalog.plot_features()],
            "numerical": catalog.numerical_types,
            "evaluation": catalog.numerical_types,
            "dataset": catalog.dataset_types,
            "export": catalog.export_types,
            "function": catalog.function_types,
            "solver": catalog.solver_features,
            "common": catalog.common_features,
        }
        if category_l not in lookup:
            return dumps({"ok": False, "error": f"Unknown category '{category}'.",
                          "code": "unknown_category",
                          "hint": "Use one of: plot, plot_features, numerical, dataset, export, "
                                  "function, solver, common"})
        return dumps({"ok": True, "category": category_l, "types": lookup[category_l]()})

    def catalog_plot_features(query: str | None = None, kind: str | None = None) -> str:
        """List plot feature types (121 in COMSOL 6.4) and attribute features.

        Args:
            query: substring filter, e.g. "surface", "streamline", "arrow".
            kind: "plot" for primary plot features or "attribute" for attributes
                  (Color/Deform/Height/Filter/Transparency/...).
        """
        return dumps({"ok": True, "features": catalog.plot_features(query, kind)})

    def server_info() -> str:
        """Return server version, settings paths and workspace layout."""
        settings = app.settings
        return dumps({"ok": True, "version": "1.0.0",
                      "workdir": settings.workdir,
                      "artifact_root": settings.artifact_root,
                      "model_root": settings.model_root,
                      "scratch_root": settings.scratch_root,
                      "log_file": settings.log_file,
                      "comsol_root": settings.comsol_root,
                      "session": app.session.status()})

    for fn in (comsol_capabilities, health_check, catalog_physics_interfaces,
               catalog_physics_features, catalog_geometry_features,
               catalog_mesh_features, catalog_study_features, catalog_types,
               catalog_plot_features, server_info):
        add_tool(server, fn)
