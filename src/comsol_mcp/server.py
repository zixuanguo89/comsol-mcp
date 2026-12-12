"""MCP server assembly for the COMSOL Multiphysics integration."""

from __future__ import annotations

import importlib
import logging
import pkgutil
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .config import Settings, load_settings
from . import tools as tools_package
from .tools.common import App, init_app

VERSION = "1.1.0"
SERVER_NAME = "comsol-mcp"
_SKIP_MODULES = {"common"}

#: Curated subset exposed when ``COMSOL_MCP_TOOL_PROFILE=minimal``. Useful for
#: MCP clients with limited context budget; covers a complete everyday workflow.
MINIMAL_TOOLSET: set[str] = {
    # session / system / jobs
    "session_start", "session_status", "session_stop", "session_restart",
    "comsol_capabilities", "health_check",
    "job_list", "job_status", "job_wait", "job_cancel",
    # models / parameters / selections
    "model_create", "model_load", "model_save", "model_list", "model_set_current",
    "model_describe", "model_remove", "model_clone", "model_snapshot", "model_problems",
    "parameter_set", "parameter_get", "parameter_list", "function_create", "variable_set",
    "selection_create", "selection_list",
    # catalogs / docs / library / escape hatch
    "catalog_geometry_features", "catalog_mesh_features", "catalog_physics_features",
    "catalog_physics_interfaces", "catalog_study_features", "catalog_types",
    "docs_list", "docs_get", "docs_search", "docs_workflow",
    "library_search", "library_list", "library_describe", "library_load", "library_run",
    "library_stats", "java_eval",
    # geometry
    "geom_create", "geom_list", "geom_primitive", "geom_add", "geom_boolean",
    "geom_transform", "geom_extrude", "geom_revolve", "geom_sweep", "geom_fillet",
    "geom_chamfer", "geom_import", "geom_export", "geom_build", "geom_stats",
    "geom_entity_info", "geom_selection_actions", "geom_measure", "geom_validate",
    "geom_set_properties", "geom_get_properties",
    # materials / mesh
    "mat_library_search", "mat_add", "mat_create", "mat_list", "mat_properties",
    "mat_set_property", "mat_assign", "mat_remove",
    "mesh_create_sequence", "mesh_list", "mesh_auto_size", "mesh_set_size",
    "mesh_free_tet", "mesh_boundary_layers", "mesh_add_feature", "mesh_build",
    "mesh_stats", "mesh_quality", "mesh_export", "mesh_remove",
    # physics / multiphysics
    "phys_add", "phys_add_bc", "phys_add_feature", "phys_features", "phys_list",
    "phys_set_property", "phys_set_selection", "phys_remove", "phys_feature_types",
    "multiphysics_add", "multiphysics_list", "multiphysics_get_features",
    # studies / solutions
    "study_create", "study_add_step", "study_add_sweep", "study_set_property",
    "study_solve", "study_solve_async", "study_solve_wait", "study_log", "study_list",
    "study_steps", "study_stationary", "study_transient", "study_eigenfrequency",
    "study_frequency", "study_parametric", "solution_list", "solution_info",
    # results / datasets / tables
    "result_eval_global", "result_eval_point", "result_integrate", "result_average",
    "result_minmax", "result_mass_properties", "result_evaluate", "result_export_data",
    "result_table_create", "result_table_read", "result_solution_values",
    "result_eval_all_solutions", "result_numerical_list",
    "dataset_create", "dataset_list", "dataset_info",
    # plotting / export / report
    "plot_group_create", "plot_add_feature", "plot_set_properties", "plot_export_image",
    "plot_quick", "plot_run", "plot_list", "plot_features",
    "export_mesh", "export_geometry", "export_model_file", "export_model_java",
    "report_create", "report_add_section", "report_generate",
    # animation / media / visual
    "anim_quick", "anim_create", "anim_export", "anim_export_frames", "anim_preview",
    "anim_list", "anim_combine",
    "media_frames_to_gif", "media_frames_to_mp4", "media_info",
    "visual_view_image", "visual_view_animation",
    # generic tree
    "tree_children", "tree_info", "tree_properties", "tree_get_property",
    "tree_set_property", "tree_create", "tree_remove", "tree_find", "tree_dump",
}


def configure_logging(settings: Settings) -> None:
    root = logging.getLogger()
    if getattr(root, "_comsol_mcp_configured", False):
        return
    root.setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        Path(settings.log_file).parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(settings.log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except Exception:
        pass
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(formatter)
    root.addHandler(stderr_handler)
    root._comsol_mcp_configured = True  # type: ignore[attr-defined]


def _tool_modules():
    """Discover every module in ``comsol_mcp.tools`` exposing ``register(server, app)``."""
    modules = []
    for info in pkgutil.iter_modules(tools_package.__path__):
        if info.name in _SKIP_MODULES:
            continue
        try:
            module = importlib.import_module(f".tools.{info.name}", __package__)
        except Exception as exc:  # pragma: no cover - defensive
            logging.getLogger("comsol_mcp").error("Failed to import tool module %s: %s",
                                                  info.name, exc)
            continue
        if hasattr(module, "register"):
            modules.append(module)
    # system_tools last so capabilities can report the final tool count.
    modules.sort(key=lambda m: m.__name__.endswith("system_tools"))
    return modules


def build_server(settings: Settings | None = None) -> MCPServer:
    """Create and fully register the MCP server."""
    settings = settings or load_settings()
    configure_logging(settings)
    app: App = init_app(settings)
    server = MCPServer(
        name=SERVER_NAME,
        version=VERSION,
        instructions=_instructions(),
    )
    for module in _tool_modules():
        module.register(server, app)
    if settings.tool_profile == "compact":
        from .compact import expose
        server = expose(server, settings)
    else:
        _apply_tool_profile(server, settings)
    logging.getLogger("comsol_mcp").info("COMSOL MCP server %s ready (%d tools)", VERSION,
                                         _tool_count(server))
    return server


def _apply_tool_profile(server: MCPServer, settings: Settings) -> None:
    """Filter the registered tool surface according to the configured profile."""
    profile = (settings.tool_profile or "full").strip().lower()
    allow = [a.strip() for a in (settings.tool_allow or []) if a.strip()]
    deny = [d.strip() for d in (settings.tool_deny or []) if d.strip()]
    if profile == "full" and not allow and not deny:
        return
    names = list(getattr(server, "_tool_manager", None)._tools) if hasattr(server, "_tool_manager") else []

    def keep(name: str) -> bool:
        if any(name == item or name.startswith(item.rstrip("*")) for item in deny):
            return False
        if profile == "minimal":
            return name in MINIMAL_TOOLSET
        if profile == "full":
            return True
        # custom profile: allow-list of exact names or prefixes
        return any(name == item or name.startswith(item.rstrip("*")) for item in allow)

    removed = 0
    for name in names:
        if not keep(name):
            try:
                server.remove_tool(name)
                removed += 1
            except Exception:
                pass
    logging.getLogger("comsol_mcp").info(
        "Tool profile '%s': kept %d, removed %d tools", profile,
        _tool_count(server), removed)


def _instructions() -> str:
    try:
        from .tools import system_tools
        return system_tools.INSTRUCTIONS
    except Exception:
        return ""


def _tool_count(server: MCPServer) -> int:
    try:
        return len(server._tool_manager._tools)  # noqa: SLF001
    except Exception:
        return -1


def run_stdio() -> None:
    build_server().run("stdio")


def run_http(host: str = "127.0.0.1", port: int = 8765) -> None:
    server = build_server()
    server.run("streamable-http", host=host, port=port)
