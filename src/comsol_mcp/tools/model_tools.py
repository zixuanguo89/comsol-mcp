"""MCP tools: model lifecycle (create/load/save/clone/inspect)."""

from __future__ import annotations

from pathlib import Path

from .common import App, add_tool, dumps, ok, run_tool


def register(server, app: App) -> None:
    def model_create(name: str | None = None, dimension: int = 3,
                     component: str = "comp1", geometry: str = "geom1",
                     axisymmetric: bool = False) -> str:
        """Create a new empty COMSOL model with a component and a geometry sequence.

        Args:
            name: model name (None = automatic "Model N").
            dimension: geometry dimension: 3 (3D), 2 (2D) or 1 (1D).
            component: component tag (default comp1).
            geometry: geometry sequence tag (default geom1).
            axisymmetric: mark a 2D geometry as axisymmetric (r-z formulation,
                the r=0 edge is the symmetry axis).  Use this instead of creating
                a second geometry when the model is 2D axisymmetric.
        """
        return run_tool(lambda: {"model": app.models.create(
                                     name, dimension=dimension, component=component,
                                     geometry=geometry, axisymmetric=axisymmetric),
                                 "models": app.models.sync_from_client(), "current": app.models.current_name()},
                        context="model_create")

    def model_load(path: str, name: str | None = None) -> str:
        """Load a .mph model file into COMSOL.

        Args:
            path: absolute path to the .mph file.
            name: optional name to register the model under.
        """
        return run_tool(lambda: {"model": app.models.load(path, name=name),
                                 "models": app.models.list(), "current": app.models.current_name()},
                        context="model_load")

    def model_save(model: str | None = None, path: str | None = None,
                   versioned: bool = False, tag: str | None = None) -> str:
        """Save a model to an .mph file.

        Args:
            model: model name/tag (None = current model).
            path: target file path. When omitted, saves into the workspace model root.
            versioned: add a timestamp suffix (keeps previous versions).
            tag: custom suffix instead of the timestamp.
        """
        return run_tool(lambda: app.models.save(model, path, versioned=versioned, tag=tag),
                        context="model_save")

    def model_list() -> str:
        """List all models currently loaded in COMSOL and mark the current one."""
        return run_tool(lambda: {"models": app.models.list(),
                                 "current": app.models.current_name()}, context="model_list")

    def model_set_current(model: str | None = None) -> str:
        """Select the current model (used by tools that omit the ``model`` argument)."""
        return run_tool(lambda: app.models.set_current(model), context="model_set_current")

    def model_describe(model: str | None = None) -> str:
        """Describe a model: components, physics, materials, meshes, studies, results."""
        return run_tool(lambda: app.models.describe(model), context="model_describe")

    def model_clone(model: str | None = None, new_name: str | None = None) -> str:
        """Clone a model under a new name (saved/loaded through a temporary file)."""
        return run_tool(lambda: {"model": app.models.clone(model, new_name),
                                 "models": app.models.list()}, context="model_clone")

    def model_rename(model: str | None = None, new_name: str = "") -> str:
        """Rename a loaded model."""
        return run_tool(lambda: app.models.rename(model, new_name), context="model_rename")

    def model_snapshot(model: str | None = None, tag: str | None = None) -> str:
        """Save an internal snapshot of a model (used before risky changes).

        Snapshots live in the scratch directory and can be reloaded with ``model_load``.
        """
        return run_tool(lambda: {"ok": True, "snapshot": app.models.snapshot(model, tag)},
                        context="model_snapshot")

    def model_remove(model: str | None = None) -> str:
        """Remove a model from COMSOL memory (does not delete files on disk)."""
        return run_tool(lambda: app.models.remove(model), context="model_remove")

    def model_problems(model: str | None = None) -> str:
        """List model problems/warnings reported by COMSOL (physics, mesh, solver)."""
        def _problems():
            m = app.models.get(model)
            return {"problems": m.problems()}
        return run_tool(_problems, context="model_problems")

    def model_parameters_dump(model: str | None = None) -> str:
        """Return all model parameters as {name: expression} plus evaluated values."""
        def _params():
            m = app.models.get(model)
            raw = m.parameters()
            evaluated = {}
            for name in raw:
                try:
                    evaluated[name] = m.parameter(name, evaluate=True)
                except Exception:
                    evaluated[name] = None
            return {"parameters": raw, "evaluated": evaluated}
        return run_tool(_params, context="model_parameters_dump")

    def model_open_gui(model: str | None = None, path: str | None = None) -> str:
        """Open a model in the COMSOL Desktop GUI (interactive inspection/editing).

        Saves the current in-memory state first (unless ``path`` is given), then
        launches ``comsol.exe -open <file>`` detached. Useful for a human to
        inspect what the AI built, or to continue interactively.
        """
        import subprocess
        from pathlib import Path
        settings = app.settings

        def _prepare():
            if path:
                target = str(Path(path).expanduser())
            else:
                saved = app.models.save(model)
                target = saved["path"]
            return target

        target = _prepare()
        root = settings.comsol_root
        if not root:
            return dumps({"ok": False, "error": "COMSOL root not configured.", "code": "no_comsol_root"})
        exe = Path(root)
        for candidate in (exe / "Multiphysics" / "bin" / "win64" / "comsol.exe", exe / "bin" / "win64" / "comsol.exe"):
            if candidate.exists():
                exe = candidate
                break
        if not Path(exe).exists():
            return dumps({"ok": False, "error": f"comsol.exe not found under {root}",
                          "code": "comsol_exe_not_found"})
        creationflags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen([str(exe), "-open", target], close_fds=True,
                                creationflags=creationflags)
        return dumps({"ok": True, "path": target, "pid": proc.pid,
                      "message": "COMSOL Desktop is starting with the model."})

    for fn in (model_create, model_load, model_save, model_list, model_set_current,
               model_describe, model_clone, model_rename, model_snapshot, model_remove,
               model_problems, model_parameters_dump, model_open_gui):
        add_tool(server, fn)
