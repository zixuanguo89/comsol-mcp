"""MCP tools: studies, study steps/sweeps, solver configurations and solutions.

Covers the whole COMSOL study lifecycle:

* create studies and any of the 81 COMSOL 6.4 study-step types
  (``Stationary``, ``Transient``, ``Eigenfrequency``, ``Frequency``,
  ``ModeAnalysis``, ``Parametric``, ``MaterialSweep``, ``BatchSweep``, ...),
* ergonomic one-call helpers (``study_stationary``, ``study_transient``,
  ``study_eigenfrequency``, ``study_frequency``, ``study_parametric``),
* synchronous and asynchronous (background-job) solving with timings,
  generated solution/dataset/plot tags, solver warnings and computation info,
* low-level solver configurations (``model.sol``): list/create sequences, list/
  add/edit solver features (FullyCoupled, Segregated, Direct, Iterative, ...),
  run sequences,
* stored-solution inspection: type, DoFs, solution numbers/levels, datasets.

Solve jobs are submitted through :class:`core.executor.JobManager` and can be
polled with the existing ``job_status`` / ``job_wait`` tools or
``study_solve_wait``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..core import studies as studies_lib
from ..core import workspace
from ..errors import ComsolMCPError
from .common import App, add_tool, dumps, error, run_collect, run_tool


def register(server, app: App) -> None:
    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _model(ref: str | None = None):
        return app.models.get(ref)

    def _model_name(ref: str | None = None) -> str:
        return app.models.resolve(ref)["name"]

    def _step_specs(steps: Any) -> list[dict]:
        if steps is None:
            return []
        if isinstance(steps, str):
            return [{"type": steps}]
        if not isinstance(steps, (list, tuple)):
            raise ComsolMCPError("`steps` must be a list of step specs or type strings.",
                                code="invalid_argument")
        specs: list[dict] = []
        for item in steps:
            if isinstance(item, str):
                specs.append({"type": item})
            elif isinstance(item, dict):
                spec = dict(item)
                if not (spec.get("type") or spec.get("step_type")):
                    raise ComsolMCPError(
                        "Each step spec needs a 'type' (e.g. {'type': 'Stationary'}).",
                        code="invalid_argument")
                specs.append(spec)
            else:
                raise ComsolMCPError(
                    "Step specs must be dictionaries or type strings.",
                    code="invalid_argument")
        return specs

    def _create_steps(m, study_tag: str, specs: list[dict]) -> list[dict]:
        created: list[dict] = []
        for spec in specs:
            step_type = spec.get("type") or spec.get("step_type")
            info = studies_lib.add_step(
                m, study_tag, str(step_type),
                tag=spec.get("tag"),
                label=spec.get("label"),
                properties=spec.get("properties"),
            )
            created.append({"tag": info["tag"], "type": info["type"]})
        return created

    def _solve_summary(m, study_tag: str, result: dict) -> dict:
        stats = []
        for tag in result.get("solution_tags") or []:
            try:
                info = studies_lib.solution_info(m, tag)
                stats.append({
                    "tag": tag,
                    "type": info.get("type"),
                    "size": info.get("size"),
                    "dofs": info.get("dofs"),
                    "n_solutions": info.get("n_solutions"),
                    "datasets": info.get("datasets"),
                    "warnings": info.get("warnings"),
                    "errors": info.get("errors"),
                })
            except Exception:
                stats.append({"tag": tag, "error": "unreadable"})
        result["solution_stats"] = stats
        result["model"] = m.name()
        return result

    def _create_and_maybe_solve(*, solve: bool, generate_plots: bool,
                                model: str | None, create_fn,
                                extra: dict | None = None) -> str:
        def _run():
            m = _model(model)
            info = create_fn(m)
            data = {"model": m.name(), "study": info.get("tag"), **info}
            if extra:
                data.update(extra)
            if solve:
                data["solve"] = _solve_summary(
                    m, info["tag"],
                    studies_lib.run_study(m, info["tag"], generate_plots=generate_plots))
            return data
        return run_tool(_run, context="study_create_solve")

    # ------------------------------------------------------------------
    # Study listing / creation / inspection
    # ------------------------------------------------------------------
    def study_list(model: str | None = None) -> str:
        """List every study in a model with its steps, options, solutions and timings.

        Args:
            model: model name/tag (None = current model).
        """
        def _list():
            m = _model(model)
            items = studies_lib.study_list(m)
            return {"model": m.name(), "studies": items, "count": len(items)}
        return run_tool(_list, context="study_list")

    def study_create(study: str | None = None, steps: list[dict] | None = None,
                     label: str | None = None, model: str | None = None) -> str:
        """Create an empty study, optionally with study steps.

        Args:
            study: tag for the new study (None = automatic, e.g. "std1").
            steps: list of step specs, each
                ``{"tag": "stat", "type": "Stationary", "properties": {...}}``.
                ``type`` must be a COMSOL study-step type (call
                ``catalog_study_features`` for the full list of 81 types).
            label: optional display label (e.g. "Stationary heat transfer").
            model: model name/tag (None = current model).

        Example:
            steps=[{"tag": "time", "type": "Transient",
                    "properties": {"tlist": "range(0,0.1,1)"}},
                   {"tag": "stat", "type": "Stationary"}]
        """
        specs = _step_specs(steps)

        def _create():
            m = _model(model)
            info = studies_lib.create_study(m, study, label=label)
            created = _create_steps(m, info["tag"], specs)
            result = studies_lib.study_info(m, info["tag"], include_all_step_properties=True)
            result["model"] = m.name()
            result["created_steps"] = created
            return result
        return run_tool(_create, context="study_create")

    def study_add_step(study: str, step_type: str, tag: str | None = None,
                       label: str | None = None,
                       properties: dict[str, Any] | None = None,
                       model: str | None = None) -> str:
        """Add a study step to an existing study (any COMSOL 6.4 study-step type).

        Args:
            study: study tag.
            step_type: COMSOL study-step type, e.g. "Stationary", "Transient",
                "Eigenfrequency", "Frequency", "ModeAnalysis", "Parametric",
                "MaterialSweep", "BatchSweep", "Sensitivity", "Optimization".
            tag: step tag (None = automatic, e.g. "stat", "time", "eig").
            label: optional display label.
            properties: step properties to set, e.g.
                {"tlist": "range(0,0.1,1)"} for Transient,
                {"neigs": 6} for Eigenfrequency,
                {"plist": ["10", "20", "30"]} for Frequency.
            model: model name/tag (None = current model).
        """
        def _add():
            m = _model(model)
            info = studies_lib.add_step(m, study, step_type, tag=tag, label=label,
                                        properties=properties)
            info["model"] = m.name()
            info["steps"] = [s["tag"] for s in studies_lib.list_steps(m, study)]
            return info
        return run_tool(_add, context="study_add_step")

    def study_add_sweep(pname: str | list[str], plist: Any,
                        punit: str | list[str] | None = None,
                        sweep_type: str = "Parametric",
                        study: str | None = None,
                        step_tag: str | None = None,
                        properties: dict[str, Any] | None = None,
                        add_solver_step: bool = True,
                        solver_step_type: str = "Stationary",
                        solver_step_properties: dict[str, Any] | None = None,
                        model: str | None = None) -> str:
        """Add a sweep study step (parametric / material / batch / sensitivity / ...).

        The sweep step is inserted *before* the solving step; if ``study`` does
        not exist it is created. When the study has no other steps, a
        ``Stationary`` solver step is appended automatically.

        Args:
            pname: parameter name(s) to sweep, e.g. "k" or ["k", "Q0"].
            plist: parameter values: list like ["1", "2", "3"], a comma string
                "1,2,3", a ``range(...)`` expression, or a flat list for
                multi-parameter sweeps. Values may carry units ("1[W/(m*K)]").
            punit: optional unit(s) for the sweep values, e.g. "W/(m*K)".
            sweep_type: "Parametric" (default), "MaterialSweep", "BatchSweep",
                "ClusterSweep", "Sensitivity", "Optimization", ...
            study: study tag (None = auto-create one, e.g. "std_param1").
            step_tag: tag for the sweep step (None = automatic).
            properties: extra study-step properties to set on the sweep step.
            add_solver_step: append a solver step when the study has no other step.
            solver_step_type: type of that solver step (default "Stationary").
            solver_step_properties: properties for the appended solver step.
            model: model name/tag (None = current model).

        Example:
            study_add_sweep(pname="k", plist=["1", "5", "10"],
                            punit="W/(m*K)", study="std_parametric")
        """
        def _add():
            m = _model(model)
            if study:
                try:
                    studies_lib.get_study(m, study)
                    study_tag = str(study)
                except ComsolMCPError as exc:
                    if exc.code != "study_not_found":
                        raise
                    study_tag = studies_lib.create_study(m, str(study))["tag"]
            else:
                study_tag = studies_lib.create_study(m, None, base="std_sweep")["tag"]
            result = studies_lib.add_sweep(
                m, study_tag, sweep_type,
                pname=pname, plist=plist, punit=punit,
                properties=properties, tag=step_tag,
                add_solver_step=add_solver_step,
                solver_step_type=solver_step_type,
                solver_step_properties=solver_step_properties,
            )
            info = studies_lib.study_info(m, study_tag)
            info["model"] = m.name()
            info["sweep"] = result
            return info
        return run_tool(_add, context="study_add_sweep")

    def study_set_property(study: str, step: str,
                           properties: dict[str, Any],
                           model: str | None = None) -> str:
        """Set properties on a study step (time list, frequencies, eigenvalues, ...).

        Args:
            study: study tag.
            step: study-step tag (see study_steps).
            properties: property name -> value, e.g.
                {"tlist": "range(0,0.05,0.5)"} (Transient time list; string
                expressions are accepted and expanded by COMSOL),
                {"plist": ["10", "20", "30"], "punit": ["Hz"]} (frequency),
                {"neigs": 6, "shift": "10[Hz]"} (eigenfrequency),
                {"pname": ["k"], "plist": ["1", "5", "10"]} (parametric sweep).
            model: model name/tag (None = current model).

        Property values: strings for expressions, numbers for numeric fields,
        lists of strings for string arrays. Read current values with
        ``study_steps`` or ``tree_properties``.
        """
        def _set():
            m = _model(model)
            result = studies_lib.set_step_properties(m, study, step, properties)
            result["model"] = m.name()
            result["step"] = studies_lib.step_info(m, study, step)
            return result
        return run_tool(_set, context="study_set_property")

    def study_set_options(study: str | None = None,
                          gen_plots: bool | None = None,
                          gen_conv: bool | None = None,
                          store_solution: bool | None = None,
                          store_complete_history: bool | None = None,
                          gen_intermediate_plots: bool | None = None,
                          plot_undefined_values: bool | None = None,
                          model: str | None = None) -> str:
        """Configure study-level output options (default plots, convergence, storage).

        Args:
            study: study tag (None = the only study in the model).
            gen_plots: generate default plots after solving.
            gen_conv: store convergence plots.
            store_solution: store the solution in the study node.
            store_complete_history: record the complete solver history.
            gen_intermediate_plots: generate intermediate plots during solving.
            plot_undefined_values: plot undefined values.
            model: model name/tag (None = current model).
        """
        options = {
            "gen_plots": gen_plots,
            "gen_conv": gen_conv,
            "store_solution": store_solution,
            "store_complete_history": store_complete_history,
            "gen_intermediate_plots": gen_intermediate_plots,
            "plot_undefined_values": plot_undefined_values,
        }

        def _set():
            m = _model(model)
            result = studies_lib.set_study_options(m, study, **options)
            info = studies_lib.study_info(m, result["study"], include_steps=False)
            info["model"] = m.name()
            return info
        return run_tool(_set, context="study_set_options")

    def study_properties(study: str | None = None, model: str | None = None) -> str:
        """Detailed description of one study: steps, options, solutions, timings.

        Args:
            study: study tag (None = the only study in the model).
            model: model name/tag (None = current model).
        """
        def _props():
            m = _model(model)
            info = studies_lib.study_info(m, study, include_all_step_properties=True)
            info["model"] = m.name()
            return info
        return run_tool(_props, context="study_properties")

    def study_steps(study: str | None = None,
                    include_properties: bool = True,
                    property_names: list[str] | None = None,
                    include_all_properties: bool = False,
                    model: str | None = None) -> str:
        """List the steps of a study with their type, active state and key properties.

        Args:
            study: study tag (None = the only study in the model).
            include_properties: include the curated key properties
                (tlist, pname, plist, neigs, shift, plot, stol, ...).
            property_names: explicit list of property names to include instead.
            include_all_properties: return *all* step properties (large, ~200 each).
            model: model name/tag (None = current model).
        """
        def _steps():
            m = _model(model)
            std = studies_lib.get_study(m, study)
            study_tag = str(std.tag())
            if include_all_properties:
                items = studies_lib.list_steps(m, study_tag,
                                               include_all_properties=True)
            elif include_properties:
                items = studies_lib.list_steps(m, study_tag,
                                               property_names=property_names)
            else:
                items = studies_lib.list_steps(m, study_tag, property_names=[])
            return {"model": m.name(), "study": study_tag, "steps": items,
                    "count": len(items)}
        return run_tool(_steps, context="study_steps")

    def study_remove(study: str, model: str | None = None) -> str:
        """Remove a study from the model tree (its solver sequences are kept).

        Args:
            study: study tag.
            model: model name/tag (None = current model).
        """
        def _remove():
            m = _model(model)
            result = studies_lib.remove_study(m, study)
            result["model"] = m.name()
            return result
        return run_tool(_remove, context="study_remove")

    def study_duplicate(study: str, new_tag: str | None = None,
                        model: str | None = None) -> str:
        """Duplicate a study node (best effort - unsupported by COMSOL 6.4 API).

        Args:
            study: tag of the study to duplicate.
            new_tag: tag for the copy (None = automatic "<study>_copy").
            model: model name/tag (None = current model).

        Note: the COMSOL 6.4 client API rejects Study.duplicate()/copy() with
        "unsupported operation"; this tool then returns an actionable error and
        suggests ``model_clone``. It is kept for future COMSOL versions.
        """
        def _dup():
            m = _model(model)
            result = studies_lib.duplicate_study(m, study, new_tag)
            result["model"] = m.name()
            return result
        return run_tool(_dup, context="study_duplicate")

    # ------------------------------------------------------------------
    # Solving
    # ------------------------------------------------------------------
    def study_solve(study: str | None = None, generate_plots: bool = False,
                    run_no_gen: bool = False, model: str | None = None) -> str:
        """Solve a study synchronously and report timings, solutions and messages.

        Long solves block the COMSOL worker; use ``study_solve_async`` for
        simulations longer than ~30 s. Every call reports the wall-clock
        ``elapsed_s``, the attached solver sequence tags, new datasets/plots,
        COMSOL's own ``last_computation_time`` and solver warnings/errors.

        Args:
            study: study tag (None = the only study in the model).
            generate_plots: switch on the "Plot" option of every study step so
                that default plot groups are created (otherwise the client API
                creates none).
            run_no_gen: use ``study.runNoGen()`` (reuse existing solver
                sequences instead of regenerating them).
            model: model name/tag (None = current model).

        Returns: study, model, elapsed_s, solution_tags, new_datasets, new_plots,
        solution_stats (type/size/DoFs/solution counts), last_computation_time/
        date/version, warnings and errors.
        """
        def _solve():
            m = _model(model)
            result = studies_lib.run_study(m, study, generate_plots=generate_plots,
                                           run_no_gen=run_no_gen)
            study_tag = result["study"]
            return _solve_summary(m, study_tag, result)
        return run_tool(_solve, context="study_solve")

    def study_solve_async(study: str | None = None,
                          studies: list[str] | None = None,
                          generate_plots: bool = False,
                          save_model: bool = True,
                          model: str | None = None) -> str:
        """Start a background solve job and return immediately with a ``job_id``.

        Poll progress with ``job_status`` / ``study_solve_wait`` / ``job_wait``.
        The job solves one study or a list of studies sequentially; the saved
        model (.mph) and a JSON solve log are attached as job artifacts.

        Cancellation is cooperative (``job_cancel``): it is honored *between*
        studies/steps; a single monolithic COMSOL solve cannot be interrupted
        (use ``session_kill`` as the hard-stop escape hatch).

        Args:
            study: one study tag to solve (None = all studies of the model).
            studies: list of study tags to solve sequentially (alternative to
                ``study``; use it to get cancellation between parameter points).
            generate_plots: generate default plot groups after each solve.
            save_model: save the model to ``<artifacts>/.../<model>.mph`` and
                attach it to the job (default true).
            model: model name/tag (None = current model).

        Example:
            job = study_solve_async(study="std_time")
            # then: study_solve_wait(job["job_id"], timeout_s=180)
        """
        if study is not None and studies is not None:
            return error(ComsolMCPError(
                "Pass either `study` or `studies`, not both.", code="invalid_argument"),
                context="study_solve_async")
        if isinstance(studies, str):  # tolerate a single string
            studies = [studies]

        def _preflight():
            m = _model(model)
            model_name = _model_name(model)
            if studies is not None:
                targets = [str(s) for s in studies]
            elif study is not None:
                targets = [str(study)]
            else:
                targets = studies_lib.study_tags(m)
            if not targets:
                raise ComsolMCPError(
                    "The model has no studies to solve.",
                    hint="Create one with study_create / study_stationary / ...",
                    code="no_studies",
                )
            for target in targets:
                studies_lib.get_study(m, target)  # validates each tag
            return model_name, targets

        try:
            model_name, targets = run_collect(_preflight)
        except BaseException as exc:  # noqa: BLE001 - structured error
            return error(exc, context="study_solve_async")

        def _job(ctx):
            t_start = time.perf_counter()
            m = app.models.get(model_name)
            run_dir = workspace.run_dir(model_name, "study_solve")
            solved: list[dict] = []
            all_warnings: list[Any] = []
            artifact_info = _write_job_artifacts(
                ctx, m, model_name, run_dir, targets, solved, t_start,
                save_model=save_model, partial=True)
            for index, target in enumerate(targets):
                # Cooperative cancellation: stop between studies. (Note: the core
                # JobContext.check_cancelled() helper is buggy in this build, so we
                # check ``ctx.cancelled`` directly; JobManager marks the job
                # "cancelled" when the callback returns while cancellation was
                # requested.)
                if ctx.cancelled:
                    artifact_info = _write_job_artifacts(
                        ctx, m, model_name, run_dir, targets, solved, t_start,
                        save_model=save_model, partial=True)
                    break
                ctx.update(min(0.85, index / max(1, len(targets)) * 0.85),
                           f"Running study '{target}' ({index + 1}/{len(targets)})")
                result = studies_lib.run_study(m, target,
                                               generate_plots=generate_plots)
                solved.append(result)
                all_warnings.extend(result.get("warnings") or [])
                artifact_info = _write_job_artifacts(
                    ctx, m, model_name, run_dir, targets, solved, t_start,
                    save_model=save_model, partial=True)
            partial = ctx.cancelled
            artifact_info = _write_job_artifacts(
                ctx, m, model_name, run_dir, targets, solved, t_start,
                save_model=save_model, partial=partial)
            elapsed = round(time.perf_counter() - t_start, 3)
            if ctx.cancelled:
                ctx.update(None, "Cancelled cooperatively between studies.")
            else:
                ctx.update(1.0, f"Solved {len(solved)} study/studies")
            return {
                "model": model_name,
                "studies": solved,
                "warnings": all_warnings,
                "artifacts": artifact_info,
                "elapsed_s": elapsed,
                "cancelled": bool(ctx.cancelled),
            }

        job = app.jobs.submit(
            f"study solve: {', '.join(targets)}", _job,
            kind="study_solve", model=model_name)
        return dumps({
            "ok": True,
            "job_id": job.id,
            "status": job.status,
            "model": model_name,
            "studies": targets,
            "hint": ("Poll with study_solve_wait(job_id) / job_status; artefacts are "
                     "attached to the job when it finishes."),
        })

    def _write_job_artifacts(ctx, m, model_name: str, run_dir: Path,
                             studies_targets: list[str], solved: list[dict],
                             t_start: float, *, save_model: bool,
                             partial: bool) -> dict:
        """Write the JSON solve log and (optionally) the solved model as artifacts."""
        info: dict[str, Any] = {"log": None, "model": None}
        log = {
            "model": model_name,
            "requested_studies": studies_targets,
            "completed_studies": [r.get("study") for r in solved],
            "partial": bool(partial),
            "elapsed_s": round(time.perf_counter() - t_start, 3),
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "results": solved,
        }
        try:
            log_path = run_dir / "study_solve_log.json"
            log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2, default=str),
                                encoding="utf-8")
            ctx.artifact(log_path, "JSON study solve log")
            info["log"] = str(log_path)
        except Exception as exc:
            info["log_error"] = str(exc)
        if save_model:
            try:
                mph_path = run_dir / f"{workspace.sanitize(model_name)}.mph"
                app.models.save(model_name, str(mph_path))
                ctx.artifact(mph_path, "saved model after solving")
                info["model"] = str(mph_path)
            except Exception as exc:
                info["model_error"] = str(exc)
        return info

    def study_solve_wait(job_id: str, timeout_s: float = 120.0) -> str:
        """Wait for a background solve job (see study_solve_async) and return it.

        Args:
            job_id: job id returned by study_solve_async.
            timeout_s: maximum seconds to wait (default 120; use several polls
                for longer solves).

        Returns the job status/progress plus the solve result and artifacts when
        finished. Does not consume the COMSOL worker thread.
        """
        try:
            timeout = max(0.0, float(timeout_s))
        except (TypeError, ValueError):
            timeout = 120.0
        job = app.jobs.wait(job_id, timeout=timeout)
        if job is None:
            return dumps({"ok": False, "code": "job_not_found",
                          "error": f"Job '{job_id}' not found."})
        data = job.to_dict(include_result=True)
        data["ok"] = job.status == "success"
        return dumps(data)

    def study_log(study: str | None = None, model: str | None = None) -> str:
        """Computation timing / solver messages / solution statistics for a study.

        COMSOL 6.4's client API does not expose the textual solver log; this
        returns the machine-readable substitute: last computation time/date/
        version, expected computation time, per-solver-sequence warning/error/
        information messages, stored solution numbers/levels, and model problems.

        Args:
            study: study tag (None = the only study in the model).
            model: model name/tag (None = current model).
        """
        def _log():
            m = _model(model)
            result = studies_lib.study_log(m, study)
            result["model"] = m.name()
            return result
        return run_tool(_log, context="study_log")

    # ------------------------------------------------------------------
    # Ergonomic one-call study helpers
    # ------------------------------------------------------------------
    def study_stationary(study: str | None = None,
                         properties: dict[str, Any] | None = None,
                         solve: bool = True,
                         generate_plots: bool = False,
                         label: str | None = None,
                         model: str | None = None) -> str:
        """Create a Stationary study and (by default) solve it immediately.

        Args:
            study: study tag (None = automatic "std_stat1").
            properties: Stationary step properties (e.g. {"stol": 1e-4, "plot": "on"}).
            solve: run the study after creating it (default true).
            generate_plots: generate default plot groups.
            label: optional display label.
            model: model name/tag (None = current model).
        """
        return _create_and_maybe_solve(
            solve=solve, generate_plots=generate_plots, model=model,
            create_fn=lambda m: studies_lib.create_stationary_study(
                m, study=study, properties=properties, label=label))

    def study_transient(times: str = "range(0,0.1,1)",
                        study: str | None = None,
                        properties: dict[str, Any] | None = None,
                        solve: bool = True,
                        generate_plots: bool = False,
                        label: str | None = None,
                        model: str | None = None) -> str:
        """Create a time-dependent study with a time list and (by default) solve it.

        Args:
            times: COMSOL time list expression, e.g. "range(0,0.1,1)" (0 s to
                1 s in 0.1 s steps) or "range(0,0.05,0.5)". A list of values
                such as [0, 0.1, 0.2] is also accepted.
            study: study tag (None = automatic "std_time1").
            properties: extra Transient step properties (e.g. {"tunit": "s"}).
            solve: run the study after creating it (default true).
            generate_plots: generate default plot groups.
            label: optional display label.
            model: model name/tag (None = current model).
        """
        times_expr = times if isinstance(times, str) else ", ".join(str(t) for t in times)
        return _create_and_maybe_solve(
            solve=solve, generate_plots=generate_plots, model=model,
            create_fn=lambda m: studies_lib.create_transient_study(
                m, times=times_expr, study=study, properties=properties, label=label))

    def study_eigenfrequency(neigs: int = 6, shift: str | None = None,
                             eigmethod: str | None = None,
                             study: str | None = None,
                             properties: dict[str, Any] | None = None,
                             solve: bool = True,
                             generate_plots: bool = False,
                             label: str | None = None,
                             model: str | None = None) -> str:
        """Create an Eigenfrequency study (n eigenvalues) and (by default) solve it.

        Args:
            neigs: number of eigenvalues/modes to compute (default 6).
            shift: eigenvalue shift expression, e.g. "0" or "10[Hz]"
                (None = COMSOL default).
            eigmethod: eigenvalue solver method, e.g. "manual" or "iterative".
            study: study tag (None = automatic "std_eig1").
            properties: extra Eigenfrequency step properties.
            solve: run the study after creating it (default true).
            generate_plots: generate default plot groups.
            label: optional display label.
            model: model name/tag (None = current model).
        """
        return _create_and_maybe_solve(
            solve=solve, generate_plots=generate_plots, model=model,
            create_fn=lambda m: studies_lib.create_eigenfrequency_study(
                m, neigs=neigs, shift=shift, eigmethod=eigmethod,
                study=study, properties=properties, label=label))

    def study_frequency(frequencies: str | list[str] = "range(10,10,100)",
                        punit: str | None = None,
                        study: str | None = None,
                        properties: dict[str, Any] | None = None,
                        solve: bool = True,
                        generate_plots: bool = False,
                        label: str | None = None,
                        model: str | None = None) -> str:
        """Create a Frequency-domain (harmonic) study and (by default) solve it.

        Args:
            frequencies: frequency list: a "range(10,10,100)" expression (10 Hz
                to 100 Hz in 10 Hz steps), a list ["10", "20", "50"], or a
                comma string "10,20,50".
            punit: frequency unit, e.g. "Hz" (default COMSOL unit).
            study: study tag (None = automatic "std_freq1").
            properties: extra Frequency step properties.
            solve: run the study after creating it (default true).
            generate_plots: generate default plot groups.
            label: optional display label.
            model: model name/tag (None = current model).
        """
        return _create_and_maybe_solve(
            solve=solve, generate_plots=generate_plots, model=model,
            create_fn=lambda m: studies_lib.create_frequency_study(
                m, frequencies=frequencies, punit=punit, study=study,
                properties=properties, label=label))

    def study_parametric(pname: str | list[str], plist: Any,
                         punit: str | list[str] | None = None,
                         sweep_type: str = "Parametric",
                         study: str | None = None,
                         solver_step_type: str = "Stationary",
                         solver_step_properties: dict[str, Any] | None = None,
                         solve: bool = True,
                         generate_plots: bool = False,
                         label: str | None = None,
                         model: str | None = None) -> str:
        """Create a parameter sweep study (Parametric step + solver) and solve it.

        Args:
            pname: parameter name(s) to sweep, e.g. "k" or ["k", "Q0"].
            plist: parameter values, e.g. ["1", "5", "10"], "1,5,10" or
                "range(1,1,10)". Values may include units ("1[W/(m*K)]").
            punit: optional unit(s) for the values, e.g. "W/(m*K)".
            sweep_type: "Parametric" (default), "MaterialSweep", "BatchSweep", ...
            study: study tag (None = automatic "std_param1").
            solver_step_type: physical solver step appended after the sweep
                (default "Stationary"; use "Transient" for transient sweeps).
            solver_step_properties: properties for that solver step.
            solve: run the study after creating it (default true).
            generate_plots: generate default plot groups.
            label: optional display label.
            model: model name/tag (None = current model).
        """
        return _create_and_maybe_solve(
            solve=solve, generate_plots=generate_plots, model=model,
            create_fn=lambda m: studies_lib.create_parametric_study(
                m, pname=pname, plist=plist, punit=punit, sweep_type=sweep_type,
                study=study, solver_step_type=solver_step_type,
                solver_step_properties=solver_step_properties, label=label))

    def study_enable_physics(study: str, step: str | None = None,
                             physics: list[str] | None = None,
                             enabled: bool = True,
                             model: str | None = None) -> str:
        """Enable/disable physics interfaces for a study step ("Solve for" list).

        Args:
            study: study tag.
            step: study-step tag (None = the first step).
            physics: physics tags or paths, e.g. ["ht"] or ["/physics/ht"]
                (None = every physics interface in the model).
            enabled: true = solve for the physics, false = deactivate it.
            model: model name/tag (None = current model).
        """
        def _enable():
            m = _model(model)
            result = studies_lib.enable_physics(m, study, step=step, physics=physics,
                                                enabled=enabled)
            result["model"] = m.name()
            return result
        return run_tool(_enable, context="study_enable_physics")

    # ------------------------------------------------------------------
    # Solver configurations (model.sol)
    # ------------------------------------------------------------------
    def solver_sequence_list(model: str | None = None) -> str:
        """List the solver sequences ("Solver Configurations") of the model.

        Args:
            model: model name/tag (None = current model).
        """
        def _list():
            m = _model(model)
            items = [studies_lib.sequence_info(m, tag, include_features=True,
                                               feature_depth=1)
                     for tag in studies_lib.solver_sequence_tags(m)[:200]]
            return {"model": m.name(), "sequences": items, "count": len(items)}
        return run_tool(_list, context="solver_sequence_list")

    def solver_sequence_create(study: str | None = None, mode: str = "auto",
                               sequence_tag: str | None = None,
                               sequence_type: str = "all",
                               solver_feature_types: list[str] | None = None,
                               attach: bool = True,
                               model: str | None = None) -> str:
        """Create a solver sequence for a study (automatic or explicit/manual).

        Args:
            study: study tag (None = the only study in the model).
            mode: "auto" (Study.createAutoSequences; COMSOL default settings) or
                "manual" (explicit StudyStep + Variables + solver feature sequence).
            sequence_tag: tag for a manual sequence (None = automatic "sol1", ...).
            sequence_type: for mode="auto": "all" (default), "sol" or "jobs".
            solver_feature_types: for mode="manual": extra feature types to add
                inside each solver feature, e.g. ["Direct", "FullyCoupled"].
            attach: attach the manual sequence to the study (default true).
            model: model name/tag (None = current model).
        """
        def _create():
            m = _model(model)
            result = studies_lib.create_sequence(
                m, study if study else studies_lib.get_study(m).tag(),
                mode=mode, tag=sequence_tag, sequence_type=sequence_type,
                solver_feature_types=solver_feature_types, attach=attach)
            result["model"] = m.name()
            return result
        return run_tool(_create, context="solver_sequence_create")

    def solver_sequence_remove(sequence: str, model: str | None = None) -> str:
        """Remove a solver sequence (solution object) from the model.

        Args:
            sequence: solver sequence tag (e.g. "sol1").
            model: model name/tag (None = current model).
        """
        def _remove():
            m = _model(model)
            result = studies_lib.remove_sequence(m, sequence)
            result["model"] = m.name()
            return result
        return run_tool(_remove, context="solver_sequence_remove")

    def solver_feature_list(sequence: str | None = None,
                            parent: str | None = None,
                            depth: int = 2,
                            model: str | None = None) -> str:
        """List the solver-configuration feature tree of a solver sequence.

        Args:
            sequence: solver sequence tag (None = the only one).
            parent: optional feature path to start from, e.g. "s1".
            depth: recursion depth for nested features (default 2).
            model: model name/tag (None = current model).
        """
        def _list():
            m = _model(model)
            sol = studies_lib.get_sequence(m, sequence)
            seq_tag = str(sol.tag())
            items = studies_lib.list_solver_features(m, seq_tag, parent=parent, depth=depth)
            return {"model": m.name(), "sequence": seq_tag, "parent": parent,
                    "features": items, "count": len(items)}
        return run_tool(_list, context="solver_feature_list")

    def solver_feature_add(feature_type: str, sequence: str | None = None,
                           tag: str | None = None, parent: str | None = None,
                           properties: dict[str, Any] | None = None,
                           model: str | None = None) -> str:
        """Add a solver-configuration feature to a solver sequence.

        Args:
            sequence: solver sequence tag (None = the only one).
            feature_type: COMSOL solver feature type: "FullyCoupled",
                "Segregated", "Direct", "Iterative", "Multigrid", "SOR",
                "Jacobi", "IncompleteLU", "Stationary", "Time", "Eigenvalue",
                "StudyStep", "Variables", ... (catalog_types("solver")).
            tag: feature tag (None = automatic from the type, e.g. "fc1").
            parent: parent feature path (None = the sequence root). Linear
                solvers/coupling features usually belong inside a solver feature,
                e.g. parent="s1".
            properties: feature properties to set, e.g.
                {"linsolver": "pardiso"} for a Direct feature.
            model: model name/tag (None = current model).
        """
        def _add():
            m = _model(model)
            sol = studies_lib.get_sequence(m, sequence)
            result = studies_lib.add_solver_feature(
                m, str(sol.tag()), feature_type, tag=tag, parent=parent,
                properties=properties)
            result["model"] = m.name()
            result["features"] = studies_lib.list_solver_features(
                m, result["sequence"], parent=parent, depth=1)
            return result
        return run_tool(_add, context="solver_feature_add")

    def solver_feature_set(feature: str, properties: dict[str, Any],
                           sequence: str | None = None,
                           model: str | None = None) -> str:
        """Set properties of a solver-configuration feature.

        Args:
            sequence: solver sequence tag (None = the only one).
            feature: feature path inside the sequence, e.g. "s1" or "s1/fc1".
            properties: property name -> value, e.g. {"linsolver": "pardiso"},
                {"maxiter": 200}, {"stol": 1e-4}.
            model: model name/tag (None = current model).
        """
        def _set():
            m = _model(model)
            sol = studies_lib.get_sequence(m, sequence)
            result = studies_lib.set_solver_feature_properties(
                m, str(sol.tag()), feature, properties or {})
            result["model"] = m.name()
            return result
        return run_tool(_set, context="solver_feature_set")

    def solver_feature_properties(feature: str, sequence: str | None = None,
                                  include_properties: bool = True,
                                  model: str | None = None) -> str:
        """Show type, messages and properties of a solver-configuration feature.

        Args:
            sequence: solver sequence tag (None = the only one).
            feature: feature path inside the sequence, e.g. "s1", "s1/fc1", "v1".
            include_properties: include the full property dict (default true).
            model: model name/tag (None = current model).
        """
        def _info():
            m = _model(model)
            sol = studies_lib.get_sequence(m, sequence)
            result = studies_lib.solver_feature_info(
                m, str(sol.tag()), feature, include_properties=include_properties)
            result["model"] = m.name()
            return result
        return run_tool(_info, context="solver_feature_properties")

    def solver_feature_remove(feature: str, sequence: str | None = None,
                              model: str | None = None) -> str:
        """Remove a solver-configuration feature (COMSOL 6.4 limitation).

        Args:
            sequence: solver sequence tag (None = the only one).
            feature: feature path inside the sequence, e.g. "s1/d2".
            model: model name/tag (None = current model).

        Note: COMSOL 6.4's client API refuses to delete solver-configuration
        features ("cannot remove feature"); this tool reports that as a
        documented limitation. To restructure a solver sequence, remove and
        recreate it (solver_sequence_remove + solver_sequence_create).
        """
        def _remove():
            m = _model(model)
            sol = studies_lib.get_sequence(m, sequence)
            result = studies_lib.remove_solver_feature(m, str(sol.tag()), feature)
            result["model"] = m.name()
            return result
        return run_tool(_remove, context="solver_feature_remove")

    def solver_run(sequence: str | None = None, mode: str = "all",
                   from_feature: str | None = None,
                   to_feature: str | None = None,
                   generate_plots: bool = False,
                   model: str | None = None) -> str:
        """Run a solver sequence (runAll / runFrom / runFromTo).

        Args:
            sequence: solver sequence tag (None = the only one).
            mode: "all" (default, SolverSequence.runAll), "from" (runFrom),
                or "from_to" (runFromTo).
            from_feature: feature tag to start from (mode="from"/"from_to"),
                e.g. "st1" or "s1".
            to_feature: feature tag to stop at (mode="from_to").
            generate_plots: ask runAll to create plots (where supported).
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            result = studies_lib.run_sequence(m, sequence, mode=mode,
                                              from_feature=from_feature,
                                              to_feature=to_feature,
                                              generate_plots=generate_plots)
            result["model"] = m.name()
            return result
        return run_tool(_run, context="solver_run")

    def solver_configure(sequence: str | None = None,
                         feature: str | None = None,
                         properties: dict[str, Any] | None = None,
                         add_feature_type: str | None = None,
                         add_tag: str | None = None,
                         parent: str | None = None,
                         model: str | None = None) -> str:
        """Generic solver-configuration access: list features, add one, set properties.

        One tool for all low-level solver edits:
        * with just ``sequence`` -> feature tree of the sequence;
        * with ``add_feature_type`` -> create a feature (optionally under ``parent``);
        * with ``feature`` + ``properties`` -> edit an existing feature.

        Args:
            sequence: solver sequence tag (None = the only one).
            feature: existing feature path to edit, e.g. "s1/d2".
            properties: properties to set on ``feature`` (or on the new feature).
            add_feature_type: feature type to create, e.g. "Direct", "FullyCoupled".
            add_tag: tag for the new feature (None = automatic).
            parent: parent feature path for the new feature (None = sequence root).
            model: model name/tag (None = current model).
        """
        def _configure():
            m = _model(model)
            sol = studies_lib.get_sequence(m, sequence)
            seq_tag = str(sol.tag())
            result: dict[str, Any] = {"model": m.name(), "sequence": seq_tag,
                                      "created": None, "applied": None}
            if add_feature_type:
                created = studies_lib.add_solver_feature(
                    m, seq_tag, add_feature_type, tag=add_tag, parent=parent,
                    properties=properties)
                result["created"] = created
                result["applied"] = created.get("applied_properties")
            elif feature and properties is not None:
                applied = studies_lib.set_solver_feature_properties(
                    m, seq_tag, feature, properties)
                result["applied"] = applied.get("applied")
                result["feature"] = feature
            elif properties is not None and not feature:
                raise ComsolMCPError(
                    "Setting properties requires a `feature` path.",
                    hint='Pass feature="s1" (or "s1/d2") together with properties.',
                    code="invalid_argument")
            result["sequence_info"] = studies_lib.sequence_info(
                m, seq_tag, include_features=False)
            result["features"] = studies_lib.list_solver_features(
                m, seq_tag, parent=parent if add_feature_type else None, depth=2)
            return result
        return run_tool(_configure, context="solver_configure")

    # ------------------------------------------------------------------
    # Solutions
    # ------------------------------------------------------------------
    def solution_list(model: str | None = None) -> str:
        """List stored solutions with type, DoFs, solution counts, datasets, messages.

        Args:
            model: model name/tag (None = current model).
        """
        def _list():
            m = _model(model)
            items = studies_lib.solution_list(m)
            return {"model": m.name(), "solutions": items, "count": len(items)}
        return run_tool(_list, context="solution_list")

    def solution_info(solution: str | None = None, model: str | None = None) -> str:
        """Detailed information about one stored solution.

        Includes: solution type (Stationary/Time/Parametric/Eigenfrequency/...),
        solver-sequence tag/type, attached study, storage size, DoF count,
        dependent fields and their DoFs, solution loop levels (t, k, lambda),
        solution numbers, parameter values, result datasets that use it, and
        solver warning/error messages.

        Args:
            solution: solution tag (e.g. "sol1"; None = the only solution).
            model: model name/tag (None = current model).
        """
        def _info():
            m = _model(model)
            result = studies_lib.solution_info(m, solution)
            result["model"] = m.name()
            return result
        return run_tool(_info, context="solution_info")

    def solution_select(solution: str, dataset: str | None = None,
                        model: str | None = None) -> str:
        """Point a result dataset at a stored solution (dataset "solution" property).

        Args:
            solution: solution tag (e.g. "sol1").
            dataset: result dataset tag (e.g. "dset1"; None = the only dataset).
            model: model name/tag (None = current model).
        """
        def _select():
            m = _model(model)
            result = studies_lib.select_solution_dataset(m, solution, dataset)
            result["model"] = m.name()
            return result
        return run_tool(_select, context="solution_select")

    def solution_remove(solution: str, model: str | None = None) -> str:
        """Remove a stored solution (solver sequence) from the model.

        Args:
            solution: solution tag (e.g. "sol1").
            model: model name/tag (None = current model).
        """
        def _remove():
            m = _model(model)
            result = studies_lib.remove_solution(m, solution)
            result["model"] = m.name()
            return result
        return run_tool(_remove, context="solution_remove")

    # ------------------------------------------------------------------
    # Register everything
    # ------------------------------------------------------------------
    tools = (
        # studies
        study_list, study_create, study_add_step, study_add_sweep,
        study_set_property, study_set_options, study_properties, study_steps,
        study_solve, study_solve_async, study_solve_wait, study_log,
        study_remove, study_duplicate, study_enable_physics,
        # ergonomic studies
        study_stationary, study_transient, study_eigenfrequency,
        study_frequency, study_parametric,
        # solver configuration
        solver_sequence_list, solver_sequence_create, solver_sequence_remove,
        solver_feature_list, solver_feature_add, solver_feature_set,
        solver_feature_properties, solver_feature_remove, solver_run,
        solver_configure,
        # solutions
        solution_list, solution_info, solution_select, solution_remove,
    )
    for fn in tools:
        add_tool(server, fn)
