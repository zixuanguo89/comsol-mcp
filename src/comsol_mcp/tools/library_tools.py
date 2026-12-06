"""MCP tools: browse, load and run the installed COMSOL application-library models.

The catalog (2,081 models installed with COMSOL 6.4) is loaded lazily from
``comsol_mcp/catalogs/model_library.json``; browsing/searching/describing works
without starting COMSOL.  ``library_load`` and ``library_run`` open models in the
running COMSOL session (start it with session_start first).

All library files under ``C:\\Program Files`` are read-only: tools never write
there. ``library_run`` saves a solved copy into the workspace artifact root (or a
user-supplied path).
"""

from __future__ import annotations

import time
from pathlib import Path

from .. import config
from ..core import model_library, workspace
from ..errors import ComsolMCPError, translate
from .common import App, add_tool, dumps, run_tool, short_exc


def _ok(data: dict) -> str:
    return dumps({"ok": True, **data})


def _error(exc: BaseException) -> str:
    return dumps(translate(exc).to_dict())


def _library() -> model_library.ModelLibrary:
    return model_library.library()


def _resolve(entry: dict) -> Path:
    path = Path(entry["path"]).expanduser()
    if not path.is_file():
        raise ComsolMCPError(
            f"Library model file not found: {path}",
            hint="The COMSOL installation may have moved. Set COMSOL_MCP_COMSOL_ROOT to the "
                 "current installation or regenerate the catalog with "
                 "`python scripts/build_model_library_index.py`.",
            code="library_file_missing",
        )
    return path


def register(server, app: App) -> None:
    # ------------------------------------------------------------------
    # Browsing (no COMSOL needed)
    # ------------------------------------------------------------------
    def library_list(module: str | None = None, dimension: str | None = None,
                     category: str | None = None, limit: int = 50,
                     offset: int = 0) -> str:
        """Browse installed COMSOL example models grouped by module.

        Args:
            module: module folder filter, substring/case-insensitive, e.g.
                "Heat_Transfer_Module", "ACDC", "Structural".
            dimension: "3D"/"3", "2D"/"2", "1D"/"1", or "unknown".
            category: category sub-folder filter, e.g. "Tutorials", "Verification",
                "Applications", "Phase_Change".
            limit: models returned per page (1-500, default 50).
            offset: page offset for paging through large result sets.
        """
        try:
            payload = _library().list_models(module=module, dimension=dimension,
                                             category=category, limit=limit, offset=offset)
            payload["catalog"] = _library().info()
            payload["hint"] = ("Groups show models per module. Use library_search for keyword/"
                              "physics search, library_describe for details, library_load to "
                              "open a model in COMSOL.")
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    def library_search(query: str | None = None, physics: str | None = None,
                       study_type: str | None = None, quick_only: bool = True,
                       module: str | None = None, dimension: str | None = None,
                       limit: int = 50) -> str:
        """Search the installed COMSOL model library (keyword + physics/study filters).

        Results are scored against title, physics interfaces, study steps, module and
        category. Use the returned ``id`` with ``library_describe``/``library_load``.

        Args:
            query: keywords matched against model title/physics/studies/path, e.g.
                "heat transfer", "conjugate heat transfer pipe", "eigenfrequency tuning
                fork", "brownian particle".
            physics: physics interface filter, e.g. "HeatTransfer", "SolidMechanics",
                "LaminarFlow", "Electrostatics" (substring, case-insensitive).
            study_type: study step filter: "Stationary", "Transient", "Frequency",
                "Eigenfrequency", "Parametric", "RayTracing", ...
            quick_only: only models expected to run in < 60 s (or < 10 MB when the
                stored run time is unknown). Default True; set False to include heavy models.
            module: optional module folder filter (e.g. "Heat_Transfer_Module").
            dimension: optional "1D"/"2D"/"3D" filter.
            limit: maximum results (1-500, default 50).
        """
        try:
            payload = _library().search(query, physics=physics, study_type=study_type,
                                        quick_only=quick_only, module=module,
                                        dimension=dimension, limit=limit)
            payload["hint"] = ("Model rows include size_mb/time_s (stored solver run time) so "
                              "you can judge cost. Next: library_describe(id=...) then "
                              "library_load(id=...).")
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    def library_describe(id_or_path: str) -> str:
        """Full metadata for one library model: physics, studies, documentation, cost.

        Args:
            id_or_path: library id from library_search/library_list (e.g.
                "Heat_Transfer_Module/Tutorials,_Conduction/heat_conduction_in_slab"),
                a unique model stem, or an absolute path to any .mph file.
        """
        try:
            payload = _library().describe(id_or_path)
            payload["hint"] = ("library_load(id=...) opens the model read-only in COMSOL; "
                              "library_run(id=...) loads, solves and saves a workspace copy.")
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    def library_categories() -> str:
        """Module and category counts for the installed COMSOL model library."""
        try:
            payload = _library().categories()
            payload["hint"] = "Filter with library_list(module=..., category=...)."
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    def library_stats() -> str:
        """Statistics of the installed model library: model counts, dimensions, study types."""
        try:
            payload = _library().stats()
            payload["hint"] = "library_search(study_type=...) filters by these study types."
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    # ------------------------------------------------------------------
    # Loading / running (COMSOL)
    # ------------------------------------------------------------------
    def library_load(id_or_path: str, name: str | None = None) -> str:
        """Load an installed COMSOL example model (.mph) into the running session.

        The original file is opened read-only; use model_save / library_run to write a
        copy into the workspace. Models with companion .mphbin data must be loaded from
        their installed path (this tool always does that).

        Args:
            id_or_path: model id (from library_search) or absolute .mph path.
            name: optional name for the loaded model (default: file stem).
        """
        def _load():
            library = _library()
            entry = library.resolve(id_or_path)
            path = _resolve(entry)
            try:
                record = app.models.load(str(path), name=name)
            except Exception as exc:  # noqa: BLE001 - enrich the load error
                raise ComsolMCPError(
                    f"COMSOL could not load library model '{entry.get('title')}': "
                    f"{short_exc(exc)}",
                    hint=("Check that the required module is licensed with session_status, "
                          "that the file still exists at its installed path, and that "
                          "companion .mphbin data next to the .mph is accessible. "
                          "library_describe(id) shows license_products and the doc PDF."),
                    code="library_load_failed",
                ) from exc
            description = None
            warnings: list[str] = []
            try:
                description = app.models.describe(record["name"])
            except Exception as exc:  # noqa: BLE001 - a model may load but not describe
                warnings.append(f"model loaded but description failed: {short_exc(exc)}")
            if entry.get("ext_data"):
                warnings.append("This model uses a companion .mphbin data file next to the "
                                ".mph; keep working from the installed path and save copies "
                                "into the workspace.")
            return {
                "model": record,
                "current": app.models.current_name(),
                "library": library.brief(entry),
                "description": description,
                "doc": (library.doc_paths(entry) if not entry.get("external_library")
                        else None),
                "warnings": warnings,
                "next": ("Inspect with model_describe/phys_list/study_list/tree_children; "
                         "solve with study_solve; save with model_save(path=...)."),
            }
        return run_tool(_load, context="library_load")

    def library_run(id_or_path: str, study: str | None = None,
                    save_path: str | None = None, name: str | None = None) -> str:
        """Load a library model, solve it, and save a solved copy to the workspace.

        Synchronous and blocking (all COMSOL work is serialised) -- intended for small
        models: check ``time_s`` in library_search/library_describe and prefer
        ``quick_only=true`` models for interactive use. Heavy models can take minutes.

        Args:
            id_or_path: model id (from library_search) or absolute .mph path.
            study: optional study tag/name to solve (e.g. "std1"); default = all studies.
            save_path: target .mph path; default = workspace artifact root
                ``<artifact_root>/<model>/<timestamp>_library_run/<model>_solved.mph``.
            name: optional model name in the COMSOL session (default: file stem).
        """
        def _run():
            library = _library()
            entry = library.resolve(id_or_path)
            path = _resolve(entry)
            t_load = time.perf_counter()
            try:
                record = app.models.load(str(path), name=name)
            except Exception as exc:  # noqa: BLE001
                raise ComsolMCPError(
                    f"COMSOL could not load library model '{entry.get('title')}': "
                    f"{short_exc(exc)}",
                    hint=("Check session_status for licensed modules, that the installed "
                          ".mph and any companion .mphbin data are accessible, and use "
                          "library_describe to inspect license_products."),
                    code="library_load_failed",
                ) from exc
            load_seconds = round(time.perf_counter() - t_load, 2)
            model = app.models.get(record["name"])

            def _study_tags() -> list[str]:
                try:
                    return [str(tag) for tag in model.java.study().tags()]
                except Exception:
                    try:
                        return [str(tag) for tag in model.studies()]
                    except Exception:
                        return []

            def _solution_tags() -> list[str]:
                try:
                    return [str(tag) for tag in model.java.sol().tags()]
                except Exception:
                    try:
                        return [str(tag) for tag in model.solutions()]
                    except Exception:
                        return []

            study_tags = _study_tags()
            target_study = study
            if study:  # accept either the study tag ("std1") or its label ("Study 1")
                for tag in study_tags:
                    if study == tag:
                        target_study = tag
                        break
                    try:
                        label = str(model.java.study(tag).label())
                    except Exception:
                        label = ""
                    if study == label:
                        target_study = tag
                        break
            t_solve = time.perf_counter()
            try:
                model.solve(target_study) if target_study else model.solve()
            except Exception as exc:  # noqa: BLE001
                raise ComsolMCPError(
                    f"Solving library model '{entry.get('title')}' failed: {short_exc(exc)}",
                    hint=("The model is loaded in the session (see model_list). Inspect it "
                          "with model_describe / model_problems / study_log, then re-solve "
                          "with study_solve. Missing module licenses are a common cause."),
                    code="library_solve_failed",
                ) from exc
            solve_seconds = round(time.perf_counter() - t_solve, 2)
            studies = []
            for tag in study_tags:
                item = {"tag": tag}
                try:
                    item["label"] = str(model.java.study(tag).label())
                except Exception:
                    pass
                try:
                    item["last_computation_time"] = str(model.java.study(tag)
                                                         .getLastComputationTime())
                except Exception:
                    pass
                studies.append(item)
            solutions = _solution_tags()
            try:
                components = model.components()
            except Exception:
                components = []
            if save_path:
                target = Path(save_path).expanduser()
                if not target.is_absolute():
                    target = Path(app.settings.artifact_root) / target
                if target.suffix.lower() != ".mph":
                    target = target.with_suffix(".mph")
            else:
                run_dir = workspace.run_dir(entry["id"].rsplit("/", 1)[-1], "library_run")
                target = run_dir / f"{entry['id'].rsplit('/', 1)[-1]}_solved.mph"
            install_root = str(app.settings.comsol_root or "")
            if install_root and str(target).lower().startswith(install_root.lower()):
                raise ComsolMCPError(
                    f"Refusing to save into the read-only COMSOL installation: {target}",
                    hint="Pass save_path inside the workspace (e.g. under "
                         f"{app.settings.artifact_root}) or omit it to use the default.",
                    code="readonly_target",
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                saved = app.models.save(record["name"], str(target))
            except Exception as exc:  # noqa: BLE001
                raise ComsolMCPError(
                    f"Model solved but could not be saved to {target}: {short_exc(exc)}",
                    hint="Choose a writable save_path (workspace models/artifacts directory).",
                    code="library_save_failed",
                ) from exc
            return {
                "model": record,
                "library": library.brief(entry),
                "components": components,
                "studies": studies,
                "solutions": solutions,
                "timing": {"load_s": load_seconds, "solve_s": solve_seconds},
                "saved": saved,
                "warnings": ([
                    "This model uses a companion .mphbin data file; the solved copy was "
                    "saved into the workspace."
                ] if entry.get("ext_data") else []),
                "next": ("Evaluate results with result_eval_*/plot_quick, or continue "
                         "working on the loaded model (see model_list)."),
            }
        return run_tool(_run, context="library_run")

    for fn in (library_list, library_search, library_describe, library_categories,
               library_stats, library_load, library_run):
        add_tool(server, fn)
