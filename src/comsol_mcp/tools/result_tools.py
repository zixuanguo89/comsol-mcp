"""MCP tools: Results -datasets, derived-value evaluation, tables, data export.

All tools work on a loaded model (``model`` argument, default = current model).
Evaluations use the COMSOL 6.4 clientapi "Derived Values" features
(``model.result().numerical()``); datasets use ``model.result().dataset()``;
tables use ``model.result().table()`` and data export uses
``model.result().export()``.

Live-verified COMSOL 6.4 facts baked into this module:

* Valid evaluation feature types are exactly the ones in
  ``catalog.numerical_types()`` -``EvalSurface``/``EvalVolume``/``EvalLine``
  and ``MaxMin*`` do **not** exist. Volume/surface/line operations are the
  ``Int*``/``Av*``/``Max*``/``Min*``/``StdDev*``/``Measure*`` families.
* Field values at arbitrary points use the API-only ``Interp`` feature
  (``setInterpolationCoordinates`` expects a ``sdim x n_points`` matrix).
  ``EvalPoint`` works only on *geometry point* entities, not on coordinates.
* ``EvalGlobal`` evaluates expressions in the **global scope** (parameters,
  global variables, global ODE variables). A field variable such as ``T`` is
  not defined there; use the volume/surface/line/point tools instead.
* Units come from the feature's ``unit`` property after ``run()`` and are
  reported in every payload.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .. import catalog
from ..core import results as R
from ..core import workspace
from ..core.jutil import jcast, jget, jset, jprops, jstr, label_of, tag_of, tags_of
from ..errors import ComsolMCPError, ExportError, PropertyError
from .common import App, add_tool, dumps, ok, run_tool, short_exc

#: aliases accepted by result_evaluate / result_eval_all_solutions.
#: Values that are ``(operation, entity_kind)`` tuples are resolved against the
#: model space dimension (3D: volume=domains/surface=boundaries/line=edges,
#: 2D: volume=domains->Surface family, surface/line=boundaries->Line family);
#: plain strings are fixed COMSOL numerical types.
EVAL_ALIASES: dict[str, Any] = {
    "global": "EvalGlobal",
    "eval_global": "EvalGlobal",
    "api_global": "Global",
    "point": "Interp",
    "points": "Interp",
    "interp": "Interp",
    "eval_point": "EvalPoint",
    "field": "Eval",
    "eval": "Eval",
    "domain": "Eval",
    "int_volume": ("integral", "volume"),
    "integrate_volume": ("integral", "volume"),
    "int_domain": ("integral", "volume"),
    "int_surface": ("integral", "surface"),
    "integrate_surface": ("integral", "surface"),
    "int_boundary": ("integral", "surface"),
    "int_line": ("integral", "line"),
    "integrate_line": ("integral", "line"),
    "int_edge": ("integral", "line"),
    "av_volume": ("average", "volume"),
    "average_volume": ("average", "volume"),
    "av_domain": ("average", "volume"),
    "av_surface": ("average", "surface"),
    "average_surface": ("average", "surface"),
    "av_boundary": ("average", "surface"),
    "av_line": ("average", "line"),
    "average_line": ("average", "line"),
    "av_edge": ("average", "line"),
    "max_volume": ("max", "volume"),
    "max_domain": ("max", "volume"),
    "max_surface": ("max", "surface"),
    "max_boundary": ("max", "surface"),
    "max_line": ("max", "line"),
    "max_edge": ("max", "line"),
    "min_volume": ("min", "volume"),
    "min_domain": ("min", "volume"),
    "min_surface": ("min", "surface"),
    "min_boundary": ("min", "surface"),
    "min_line": ("min", "line"),
    "min_edge": ("min", "line"),
    "stddev_volume": ("stddev", "volume"),
    "stddev_domain": ("stddev", "volume"),
    "stddev_surface": ("stddev", "surface"),
    "stddev_boundary": ("stddev", "surface"),
    "stddev_line": ("stddev", "line"),
    "stddev_edge": ("stddev", "line"),
    "measure_volume": ("measure", "volume"),
    "measure_domain": ("measure", "volume"),
    "measure_surface": ("measure", "surface"),
    "measure_boundary": ("measure", "surface"),
    "measure_line": ("measure", "line"),
    "measure_edge": ("measure", "line"),
    "measure_distance": ("measure", "point"),
    "mass": "MassProperties",
    "mass_properties": "MassProperties",
    "eval_global_sweep": "EvalGlobalSweep",
}

_DATASET_PREFIXES = {
    "Solution": "dset", "CutPlane": "cpl", "CutLine2D": "cln", "CutLine3D": "cln",
    "CutPoint1D": "cpt", "CutPoint2D": "cpt", "CutPoint3D": "cpt",
    "Grid1D": "grid", "Grid2D": "grid", "Grid3D": "grid",
    "Surface": "surf", "Volume": "vol", "Embed1D": "emb", "Embed2D": "emb",
    "Mirror2D": "mir", "Mirror3D": "mir", "Extrude1D": "ext", "Extrude2D": "ext",
    "Revolve1D": "rev", "Revolve2D": "rev", "Sector2D": "sec", "Sector3D": "sec",
    "TimeAverage": "tavg", "TimeIntegral": "tint", "Integral": "intg", "Average": "avg",
    "Maximum": "maxi", "Minimum": "mini", "Filter": "filt", "Partition": "part",
    "Join": "join", "Transformation2D": "trans", "Transformation3D": "trans",
}


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def register(server, app: App) -> None:
    # ------------------------------------------------------------------
    # Internal helpers (run inside the COMSOL executor through run_tool)
    # ------------------------------------------------------------------
    def _max_items() -> int:
        try:
            return max(10, int(app.settings.max_output_items) or 400)
        except Exception:
            return 400

    def _model(ref: str | None):
        return app.models.get(ref)

    def _result(ref: str | None):
        return _model(ref).java.result()

    def _validate_dataset_type(typ: str) -> str:
        valid = catalog.dataset_types()
        if typ not in valid:
            raise ComsolMCPError(
                f"Unknown dataset type '{typ}' in COMSOL 6.4.",
                hint=f"Valid dataset types ({len(valid)}): {valid}",
                code="invalid_dataset_type",
            )
        return typ

    def _validate_numerical_type(typ: str) -> str:
        valid = catalog.numerical_types()
        if typ not in valid:
            raise ComsolMCPError(
                f"Unknown numerical feature type '{typ}' in COMSOL 6.4.",
                hint=f"Valid evaluation types ({len(valid)}): {valid}. "
                     "Note: EvalSurface/EvalVolume/EvalLine/MaxMin* do not exist; "
                     "use Int*/Av*/Max*/Min*/StdDev*/Measure* families.",
                code="invalid_numerical_type",
            )
        return typ

    def _resolve_eval_type(eval_type: str, model_obj: Any = None,
                           dataset: str | None = None) -> str:
        """Resolve an alias (dimension-aware) or an exact COMSOL numerical type."""
        raw = str(eval_type).strip()
        key = raw.lower().replace("-", "_").replace(" ", "_")
        for candidate in catalog.numerical_types():
            if candidate.lower() == key:
                return candidate  # explicit type strings are kept as-is
        if key in EVAL_ALIASES:
            alias = EVAL_ALIASES[key]
            if isinstance(alias, tuple):
                operation, dimension = alias
                space_dim = (R.model_space_dimension(model_obj, dataset)
                             if model_obj is not None else 3)
                return R.feature_for_dimension(operation, dimension, space_dim)
            return alias
        raise ComsolMCPError(
            f"Unknown evaluation type '{eval_type}'.",
            hint=f"Aliases: {sorted(EVAL_ALIASES)}; exact COMSOL types: {catalog.numerical_types()}",
            code="invalid_numerical_type",
        )

    def _space_dim(model_obj: Any, dataset: str | None = None) -> int:
        """Model geometry space dimension (1/2/3) for dimension-aware type mapping."""
        try:
            return int(R.model_space_dimension(model_obj, dataset))
        except Exception:
            return 3

    def _semantic_type(model_obj: Any, operation: str, dimension: str,
                       dataset: str | None = None) -> tuple[str, int]:
        """Map (operation, geometric kind) to the concrete type for this model."""
        space_dim = _space_dim(model_obj, dataset)
        return R.feature_for_dimension(operation, dimension, space_dim), space_dim


    def _require_expressions(expressions: Any) -> list[str]:
        exprs = [str(item) for item in (expressions or []) if str(item).strip()]
        if not exprs:
            raise ComsolMCPError(
                "At least one expression is required.",
                hint='Pass expressions=["T"] (any COMSOL result expression). '
                     "Check valid expressions with result_available_expressions.",
                code="no_expression")
        return exprs

    def _eval_hint(typ: str, exc: BaseException) -> str:
        text = str(exc)
        lower = text.lower()
        localized_global = "\u5168\u5c40" in text          # "global"
        looks_global_field = ".t" in lower and "comp1." in lower
        if typ in ("EvalGlobal", "EvalGlobalSweep", "Global") and (
                looks_global_field or localized_global or "global scope" in lower):
            return ("EvalGlobal evaluates GLOBAL-scope expressions only (parameters, global "
                    "variables, global ODE variables). Field variables such as 'T' are not "
                    "defined in global scope - use result_eval_point, result_integrate, "
                    "result_average or result_minmax instead.")
        if "\u9009\u62e9" in text or "selection" in lower:  # "selection"
            return ("No entities are selected. Pass entities=[...] or named_selection='sel1'; "
                    "entity numbers are geometry indices of the feature dimension "
                    "(3=domains, 2=boundaries, 1=edges, 0=points in 3D).")
        if "\u6570\u636e\u96c6\u7c7b\u578b\u65e0\u6548" in text or "invalid dataset type" in lower:
            return ("That feature type does not accept this dataset. 'Eval' needs a dataset "
                    "that maps directly to a solution (Solution/Filter/Partition); use 'Interp' "
                    "for CutPlane/CutLine/CutPoint datasets.")
        if "\u672a\u77e5" in text or "unknown" in lower or "undefined" in lower:
            return ("Unknown property/expression. Check the expression with "
                    "result_available_expressions and the dataset with dataset_list; "
                    "result_numerical_list shows existing derived-value features.")
        return ("Check the expression (result_available_expressions), the dataset "
                "(dataset_list) and the entity selection. Use result_numerical_list to inspect "
                "features and tree_properties for exact property names.")

    def _create_numerical(result: Any, typ: str, prefix: str = "ev") -> tuple[Any, str]:
        container = result.numerical()
        tag = R.unique_tag(container, prefix)
        feature = container.create(tag, typ)
        return feature, tag

    def _apply_properties(feature: Any, properties: dict[str, Any] | None) -> dict:
        applied: dict[str, Any] = {}
        if not properties:
            return applied
        available: list[str] = []
        try:
            available = sorted(str(p) for p in feature.properties())
        except Exception:
            pass
        for name, value in properties.items():
            try:
                jset(feature, str(name), value)
                applied[str(name)] = value
            except Exception as exc:
                raise PropertyError(
                    f"Could not set property '{name}' on the numerical feature: {exc}",
                    path=f"evaluation feature {feature.tag() if hasattr(feature, 'tag') else ''}",
                    available=available,
                ) from exc
        return applied

    def _configure(feature: Any, typ: str, *,
                   dataset: str | None, expressions: Sequence[str] | None,
                   entities: Any, named_selection: str | None,
                   solnum: Any, table: str | None,
                   properties: dict[str, Any] | None,
                   allow_default_all: bool = True) -> dict:
        """Apply dataset/expressions/selection/solution/table settings."""
        dataset_tag = None
        if dataset:
            dataset_tag = R.set_dataset(feature, dataset)
        else:
            dataset_tag = R.read_dataset_tag(feature)
        if expressions and typ not in R.NO_EXPR_TYPES:
            R.set_expressions(feature, expressions)
        _apply_properties(feature, properties)
        selection: dict | None = None
        if typ not in R.FIELD_TYPES and typ not in (
                "EvalGlobal", "EvalGlobalSweep", "EvalGlobalMatrix"):
            if typ in R.TWO_POINT_TYPES:
                if entities is None and not named_selection:
                    raise ComsolMCPError(
                        f"'{typ}' needs exactly two point entities.",
                        hint="Pass entities=[p1, p2] (geometry point numbers, dimension 0).",
                        code="selection_required",
                    )
                selection = R.apply_selection(feature, entities, named_selection)
            elif (typ in R.ALL_ENTITIES_TYPES and allow_default_all
                  and entities is None and not named_selection):
                selection = R.apply_selection(feature, "all", None)
            elif entities is not None or named_selection:
                selection = R.apply_selection(feature, entities, named_selection)
        solution_selection = R.apply_solutions(feature, solnum)
        table_tag = R.set_table(feature, table)
        return {"dataset": dataset_tag, "selection": selection,
                "solutions": solution_selection, "table": table_tag}

    def _solution_labels(model: Any, dataset_tag: str | None,
                         count: int, solnum: Any) -> list[dict] | None:
        if not dataset_tag or solnum is not None or count <= 0:
            return None
        solution_tag = R.dataset_solution_tag(model, dataset_tag)
        if not solution_tag:
            return None
        try:
            info = R.solution_summary(model, solution_tag)
        except Exception:
            return None
        pvals = info.get("pvals") or []
        if len(pvals) < count:
            return None
        return [{"solnum": index + 1, "value": pvals[index]} for index in range(count)]

    def _dataset_solution_count(model: Any, dataset_tag: str | None) -> int:
        if not dataset_tag:
            return 0
        solution_tag = R.dataset_solution_tag(model, dataset_tag)
        if not solution_tag:
            return 0
        try:
            return int(R.solution_summary(model, solution_tag).get("n_solutions") or 0)
        except Exception:
            return 0

    def _scalar_eval(typ: str, *, model: str | None, dataset: str | None,
                     expressions: Sequence[str] | None, entities: Any,
                     named_selection: str | None, solnum: Any, table: str | None,
                     properties: dict[str, Any] | None, tag_prefix: str = "ev",
                     allow_default_all: bool = True) -> tuple[dict, dict]:
        m = _model(model)
        feature, tag = _create_numerical(m.java.result(), typ, tag_prefix)
        configured = _configure(feature, typ, dataset=dataset, expressions=expressions,
                                entities=entities, named_selection=named_selection,
                                solnum=solnum, table=table, properties=properties,
                                allow_default_all=allow_default_all)
        try:
            feature.run()
            payload = R.scalar_payload(
                feature, eval_type=typ, expressions=expressions,
                dataset=configured["dataset"], max_items=_max_items(),
                selection=configured["selection"])
        except Exception as exc:
            raise ComsolMCPError(
                f"Evaluation with '{typ}' failed: {short_exc(exc, 700)}",
                hint=_eval_hint(typ, exc), code="evaluation_failed") from exc
        payload["feature"] = tag
        n_solutions = int(payload.get("n_solutions") or 0)
        labels = (_solution_labels(m, configured["dataset"], n_solutions, solnum)
                  if n_solutions > 1 else None)
        if labels:
            payload["solutions"] = labels
        if table:
            try:
                feature.setResult()
                table_feature = m.java.result().table(str(table))
                payload["table"] = R.table_payload(table_feature, max_rows=50)
            except Exception as exc:
                payload["table_error"] = short_exc(exc, 300)
        return payload, {"feature": tag, "configured": configured}

    def _field_eval(typ: str, *, model: str | None, dataset: str | None,
                    expressions: Sequence[str], coords: Sequence[Sequence[float]] | None,
                    solnum: Any, max_points: int | None = None,
                    properties: dict[str, Any] | None = None,
                    tag_prefix: str = "ev") -> dict:
        m = _model(model)
        feature, tag = _create_numerical(m.java.result(), typ, tag_prefix)
        if dataset:
            R.set_dataset(feature, dataset)
        else:
            dataset = R.read_dataset_tag(feature)
        R.set_expressions(feature, expressions)
        _apply_properties(feature, properties)
        if coords:
            _set_interp_coordinates(feature, coords)
        if typ == "Interp" and solnum is None:
            # Interp defaults to the first solution only; select all of them.
            count = _dataset_solution_count(m, dataset)
            if count > 1:
                try:
                    feature.set("solnum", jcast(list(range(1, count + 1))))
                except Exception:
                    pass
        R.apply_solutions(feature, solnum)
        limit = int(max_points or min(_max_items(), 500))
        try:
            feature.run()
            payload = R.field_payload(feature, eval_type=typ, expressions=expressions,
                                      dataset=dataset, max_points=max(limit, 1))
        except Exception as exc:
            raise ComsolMCPError(
                f"Field evaluation with '{typ}' failed: {short_exc(exc, 700)}",
                hint=_eval_hint(typ, exc), code="evaluation_failed") from exc
        payload["feature"] = tag
        return payload

    def _set_interp_coordinates(feature: Any, coords: Sequence[Sequence[float]]) -> list[list[float]]:
        points: list[list[float]] = []
        for point in coords:
            try:
                values = [float(value) for value in point]
            except (TypeError, ValueError) as exc:
                raise ComsolMCPError(
                    f"Invalid point coordinate {point!r}: coordinates must be numeric.",
                    code="bad_coordinates") from exc
            if not values:
                raise ComsolMCPError("Empty point coordinate.", code="bad_coordinates")
            points.append(values)
        sdim = len(points[0])
        if sdim not in (1, 2, 3):
            raise ComsolMCPError(
                f"Coordinates have {sdim} components; expected 1, 2 or 3.",
                hint="Pass [[x, y, z], ...] for 3D models or [[x, y], ...] for 2D models.",
                code="bad_coordinates")
        if any(len(point) != sdim for point in points):
            raise ComsolMCPError("All coordinates must have the same number of components.",
                                 code="bad_coordinates")
        matrix = [[points[index][row] for index in range(len(points))]
                  for row in range(sdim)]
        try:
            feature.setInterpolationCoordinates(jcast(matrix))
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not set interpolation coordinates: {exc}",
                hint="Interp coordinates are passed as a sdim x n_points matrix; "
                     "3 components are expected for 3D solution datasets.",
                code="bad_coordinates") from exc
        return points

    def _kind_from(kind: str | None, valid: Sequence[str], default: str) -> str:
        value = (kind or default).strip().lower()
        names = list(valid)
        for name in names:
            if value == name or value.startswith(name[:3]) and len(value) <= len(name):
                return name
        if value in names:
            return value
        raise ComsolMCPError(
            f"Invalid kind '{kind}'.",
            hint=f"Valid values: {list(names)}",
            code="invalid_kind")

    # ==================================================================
    # Datasets
    # ==================================================================
    def dataset_list(model: str | None = None) -> str:
        """List all result datasets (tag, label, COMSOL type, source dataset/solution).

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            result = m.java.result()
            items = []
            for tag in tags_of(result.dataset()):
                try:
                    items.append(R.dataset_info(m, tag))
                except Exception as exc:  # noqa: BLE001 - one bad dataset must not kill the list
                    items.append({"tag": tag, "error": short_exc(exc, 200)})
            return {"datasets": items, "count": len(items)}
        return run_tool(_run, context="dataset_list")

    def dataset_create(type: str, tag: str | None = None, source: str | None = None,
                       properties: dict[str, Any] | None = None,
                       model: str | None = None) -> str:
        """Create a result dataset (data source for plots/evaluations/exports).

        Common types: Solution, CutPlane, CutLine3D, CutPoint3D, Grid3D, Surface,
        Volume, Embed2D, Mirror3D, Extrude2D, Revolve2D, Sector3D, Filter, Join,
        TimeAverage, Integral, Average, Maximum, Minimum.
        Full list: ``catalog_dataset_types``.

        Args:
            type: dataset type string, e.g. "CutPlane".
            tag: dataset tag (None = auto, e.g. cpl1). Must be unique.
            source: source dataset tag for derived datasets (e.g. "dset1"); for
                type="Solution" this is the solution tag (e.g. "sol1").
            properties: additional properties, e.g. {"quickplane": "xy",
                "quickz": "0.01"}. Plane coordinates use quickx/quicky/quickz.
            model: model name/tag (None = current model).
        """
        def _run():
            typ = _validate_dataset_type(str(type))
            m = _model(model)
            result = m.java.result()
            container = result.dataset()
            prefix = _DATASET_PREFIXES.get(typ, "ds")
            dataset_tag = str(tag) if tag else R.unique_tag(container, prefix)
            try:
                dataset = container.create(dataset_tag, typ)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Could not create dataset '{dataset_tag}' of type '{typ}': {short_exc(exc, 500)}",
                    hint="Types must come from catalog_dataset_types; tags must be unique.",
                    code="dataset_create_failed") from exc
            applied: dict[str, Any] = {}
            if source:
                prop = "solution" if typ == "Solution" else "data"
                try:
                    jset(dataset, prop, str(source))
                    applied[prop] = str(source)
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Could not set source '{source}' on {typ} dataset: {short_exc(exc, 400)}",
                        hint="For type='Solution' pass the solution tag (result_solution_values "
                             "lists them); otherwise pass the parent dataset tag ('dset1').",
                        code="bad_dataset_source") from exc
            for name, value in (properties or {}).items():
                try:
                    jset(dataset, str(name), value)
                    applied[str(name)] = value
                except Exception as exc:
                    available: list[str] = []
                    try:
                        available = sorted(str(p) for p in dataset.properties())
                    except Exception:
                        pass
                    raise PropertyError(
                        f"Could not set property '{name}' on dataset '{dataset_tag}': "
                        f"{short_exc(exc, 400)}", path=f"datasets/{dataset_tag}",
                        available=available) from exc
            info = R.dataset_info(m, dataset_tag)
            info["properties"] = _compact(jprops(dataset))
            info["applied"] = applied
            return info
        return run_tool(_run, context="dataset_create")

    def dataset_info(tag: str, include_properties: bool = True,
                     model: str | None = None) -> str:
        """Describe one dataset: type, label, source solution, and all properties.

        Args:
            tag: dataset tag, e.g. "dset1" or "cpl1" (see dataset_list).
            include_properties: include the full COMSOL property dictionary.
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            info = R.dataset_info(m, str(tag))
            if include_properties:
                dataset = m.java.result().dataset(str(tag))
                info["properties"] = _compact(jprops(dataset))
            return info
        return run_tool(_run, context="dataset_info")

    def dataset_set_property(tag: str, name: str, value: Any,
                             model: str | None = None) -> str:
        """Set one property on an existing dataset (generic escape hatch).

        Args:
            tag: dataset tag (e.g. "cpl1").
            name: COMSOL property name (dataset_info lists valid ones), e.g. "quickz".
            value: property value ("0.01", 0.01, ["0","1"], ...).
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            dataset = m.java.result().dataset(str(tag))
            try:
                jset(dataset, str(name), value)
            except Exception as exc:
                available: list[str] = []
                try:
                    available = sorted(str(p) for p in dataset.properties())
                except Exception:
                    pass
                raise PropertyError(
                    f"Could not set property '{name}' on dataset '{tag}': {short_exc(exc, 400)}",
                    path=f"datasets/{tag}", available=available) from exc
            info = R.dataset_info(m, str(tag))
            info["properties"] = _compact(jprops(dataset))
            return info
        return run_tool(_run, context="dataset_set_property")

    def dataset_remove(tag: str, model: str | None = None) -> str:
        """Remove a result dataset by tag (does not affect the solution data).

        Args:
            tag: dataset tag to remove, e.g. "cpl1" (see dataset_list).
            model: model name/tag (None = current model).
        """
        def _run():
            result = _result(model)
            result.dataset().remove(str(tag))
            return {"removed": str(tag), "datasets": tags_of(result.dataset())}
        return run_tool(_run, context="dataset_remove")

    # ==================================================================
    # Derived values: listing / generic creation
    # ==================================================================
    def result_numerical_list(model: str | None = None) -> str:
        """List derived-value ("Numerical") evaluation features in the model.

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            result = _result(model)
            items = []
            for tag in tags_of(result.numerical()):
                feature = result.numerical(tag)
                item: dict[str, Any] = {
                    "tag": tag,
                    "label": jstr(feature.label()),
                    "type": R.read_type(feature),
                    "dataset": R.read_dataset_tag(feature),
                    "expressions": R.read_expressions(feature),
                }
                try:
                    table = jget(feature, "table")
                    if table and table != "new":
                        item["table"] = table
                except Exception:
                    pass
                items.append(item)
            return {"numerical": items, "count": len(items)}
        return run_tool(_run, context="result_numerical_list")

    def result_create(type: str, tag: str | None = None, dataset: str | None = None,
                      expressions: list[str] | None = None, entities: Any = None,
                      named_selection: str | None = None, solnum: Any = None,
                      table: str | None = None, properties: dict[str, Any] | None = None,
                      run: bool = False, model: str | None = None) -> str:
        """Create a raw derived-value feature (advanced; low-level escape hatch).

        Prefer result_evaluate / result_integrate / result_average / result_minmax
        for normal use. ``type`` is one of ``catalog_numerical_types`` (e.g.
        "IntVolume", "EvalGlobal", "MassProperties", "Eval", "Interp", "Global").

        Args:
            type: numerical feature type.
            tag: feature tag (None = auto "evN").
            dataset: dataset tag to evaluate on (None = COMSOL default).
            expressions: COMSOL result expressions, e.g. ["T", "ht.ntflux"].
            entities: entity selection (list of ints), or "all".
            named_selection: name of a model selection to use instead of entities.
            solnum: 1-based solution number(s) to evaluate (None = all).
            table: table tag to store the result in (result_table_create).
            properties: raw COMSOL properties to set (dataset_info/tree_properties).
            run: run the feature immediately (default False).
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            typ = _resolve_eval_type(str(type), m, dataset)
            _validate_numerical_type(typ)
            result = m.java.result()
            feature, feature_tag = _create_numerical(
                result, typ, "ev" if typ not in R.FIELD_TYPES else "fx")
            configured = _configure(feature, typ, dataset=dataset, expressions=expressions,
                                    entities=entities, named_selection=named_selection,
                                    solnum=solnum, table=table, properties=properties,
                                    allow_default_all=False)
            payload: dict[str, Any] = {
                "feature": feature_tag, "type": typ,
                "properties": _compact(jprops(feature)),
                **{key: configured[key] for key in ("dataset", "selection", "solutions")},
            }
            if run:
                try:
                    feature.run()
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Running '{typ}' failed: {short_exc(exc, 600)}",
                        hint=_eval_hint(typ, exc), code="evaluation_failed") from exc
                payload["ran"] = True
            return payload
        return run_tool(_run, context="result_create")

    def result_remove(tag: str, kind: str = "numerical",
                      model: str | None = None) -> str:
        """Remove an evaluation/table/export/dataset node by tag.

        Args:
            tag: node tag (e.g. "ev1", "tbl1", "data1", "cpl1").
            kind: "numerical" (derived values), "table", "export" or "dataset".
            model: model name/tag (None = current model).
        """
        def _run():
            result = _result(model)
            key = str(kind).strip().lower()
            containers = {
                "numerical": ("numerical", result.numerical()),
                "evaluation": ("numerical", result.numerical()),
                "table": ("table", result.table()),
                "export": ("export", result.export()),
                "dataset": ("dataset", result.dataset()),
            }
            if key not in containers:
                raise ComsolMCPError(f"Invalid kind '{kind}'.",
                                     hint="Use one of numerical, table, export, dataset.",
                                     code="invalid_kind")
            name, container = containers[key]
            container.remove(str(tag))
            return {"removed": str(tag), "kind": name,
                    f"{name}s": tags_of(container)}
        return run_tool(_run, context="result_remove")

    # ==================================================================
    # Generic evaluation
    # ==================================================================
    def result_evaluate(eval_type: str, expressions: list[str] | None = None,
                        dataset: str | None = None, entities: Any = None,
                        named_selection: str | None = None,
                        coords: list[list[float]] | None = None, solnum: Any = None,
                        table: str | None = None,
                        properties: dict[str, Any] | None = None,
                        model: str | None = None) -> str:
        """Generic result evaluation with an explicit evaluation type.

        One tool for all COMSOL 6.4 evaluation types. ``eval_type`` accepts
        friendly aliases (below) or an exact type string from
        ``catalog_numerical_types``.

        Aliases: global, point/interp (arbitrary coordinates), eval_point
        (geometry points), field/domain (whole solution field), int_volume,
        int_surface, int_line, av_volume, av_surface, av_line, max_volume,
        max_surface, max_line, min_volume, min_surface, min_line, stddev_*,
        measure_volume, measure_surface, measure_line, measure_distance,
        mass/mass_properties, api_global.

        Units are reported per expression; complex results include imaginary
        rows. Results are capped at ``max_output_items``.

        Args:
            eval_type: alias or exact numerical type (e.g. "av_volume", "EvalGlobal").
            expressions: COMSOL result expressions, e.g. ["T"] or ["ht.ntflux"].
                Required except for the Measure* types.
            dataset: dataset tag (None = feature default, usually the first solution
                dataset). For "field" use a solution dataset; for "point" use a
                solution dataset and pass coords.
            entities: entity numbers of the feature dimension (3=domains,
                2=boundaries, 1=edges, 0=points in 3D), or "all" (default for
                volume/surface/line integrals/averages/min/max/measures).
            named_selection: named selection tag instead of entities.
            coords: for "point"/"interp": [[x, y, z], ...] evaluation coordinates.
            solnum: 1-based solution number(s), e.g. [2] or [1,2,3] (None = all).
            table: table tag to store the result in (adds "table" payload).
            properties: extra raw COMSOL properties.
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            typ = _resolve_eval_type(str(eval_type), m, dataset)
            if typ in R.FIELD_TYPES:
                exprs = [str(e) for e in (expressions or [])]
                if not exprs:
                    raise ComsolMCPError("expressions are required for field evaluation.",
                                         hint='Example: expressions=["T"].',
                                         code="no_expression")
                if coords and typ != "Interp":
                    raise ComsolMCPError(
                        f"'{typ}' evaluates the field on its dataset; use eval_type='point' "
                        "(Interp) for arbitrary coordinates.",
                        code="bad_eval_type")
                payload = _field_eval(typ, model=model, dataset=dataset, expressions=exprs,
                                      coords=coords, solnum=solnum,
                                      properties=properties)
                payload["kind"] = "field"
                return payload
            if typ in R.NO_EXPR_TYPES:
                exprs = None
            else:
                exprs = [str(e) for e in (expressions or [])] or None
                if not exprs:
                    raise ComsolMCPError(
                        f"expressions are required for '{typ}'.",
                        hint='Example: expressions=["T"] for a heat-transfer model.',
                        code="no_expression")
            payload, meta = _scalar_eval(
                typ, model=model, dataset=dataset, expressions=exprs,
                entities=entities, named_selection=named_selection, solnum=solnum,
                table=table, properties=properties)
            payload["kind"] = "scalar"
            try:
                payload["space_dim"] = _space_dim(m, payload.get("dataset") or dataset)
            except Exception:
                pass
            return payload
        return run_tool(_run, context="result_evaluate")

    # ==================================================================
    # Specific evaluations
    # ==================================================================
    def result_eval_global(expressions: list[str], dataset: str | None = None,
                           solnum: Any = None, table: str | None = None,
                           model: str | None = None) -> str:
        """Evaluate GLOBAL-scope expressions (parameters, global variables).

        EvalGlobal works in the model's *global* scope: parameters, global
        variables/expressions, global ODE variables. Field variables (e.g. "T"
        of a 3D heat model) are NOT defined in global scope -use
        result_eval_point / result_integrate / result_average / result_minmax
        for fields. Example: expressions=["T0", "2*T0"] after setting parameter
        T0=400[K] returns [400.0, 800.0] with units [K, K].

        Args:
            expressions: global expressions, e.g. ["T0", "2*T0"].
            dataset: dataset tag (None = default solution dataset).
            solnum: 1-based solution number(s) (None = all).
            table: table tag to store the result in.
            model: model name/tag (None = current model).
        """
        return run_tool(
            lambda: _scalar_eval(
                "EvalGlobal", model=model, dataset=dataset,
                expressions=_require_expressions(expressions),
                entities=None, named_selection=None, solnum=solnum,
                table=table, properties=None, tag_prefix="egl")[0],
            context="result_eval_global")

    def result_eval_point(expressions: list[str],
                          coords: list[list[float]] | None = None,
                          dataset: str | None = None, entities: Any = None,
                          named_selection: str | None = None, solnum: Any = None,
                          model: str | None = None) -> str:
        """Evaluate expressions at arbitrary coordinates (or at geometry points).

        Coordinate evaluation uses the API-only ``Interp`` feature (verified
        working on Solution and CutLine/CutPlane datasets). Geometry-point
        evaluation uses ``EvalPoint`` with point entity numbers.

        Args:
            expressions: expressions to evaluate, e.g. ["T"].
            coords: [[x, y, z], ...] coordinates (3 components for 3D, 2 for 2D).
                Evaluated with Interp; results include the coordinates.
            dataset: dataset tag; for coords usually the solution dataset (e.g.
                "dset1", or "dset2" for a transient solution at all times).
            entities: geometry point numbers for EvalPoint (e.g. [1, 2]); use
                instead of coords. Point entities have dimension 0.
            named_selection: named point selection for EvalPoint.
            solnum: 1-based solution number(s) (None = all solutions).
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            exprs = [str(e) for e in expressions or []]
            if not exprs:
                raise ComsolMCPError("expressions are required.",
                                     hint='Example: expressions=["T"].',
                                     code="no_expression")
            if coords:
                payload = _field_eval("Interp", model=model, dataset=dataset,
                                      expressions=exprs, coords=coords,
                                      solnum=solnum,
                                      max_points=min(_max_items(), 500))
                payload["kind"] = "field"
                return payload
            if entities is None and not named_selection:
                raise ComsolMCPError(
                    "Provide coords=[[x, y, z], ...] or entities=[point numbers].",
                    hint="For arbitrary coordinates pass coords; for geometry vertices "
                         "pass point entity numbers (dimension 0).",
                    code="no_target")
            payload, _meta = _scalar_eval(
                "EvalPoint", model=model, dataset=dataset, expressions=exprs,
                entities=entities, named_selection=named_selection, solnum=solnum,
                table=None, properties=None, tag_prefix="ept",
                allow_default_all=False)
            payload["kind"] = "scalar"
            return payload
        return run_tool(_run, context="result_eval_point")

    def result_eval_volume(expressions: list[str], dataset: str | None = None,
                           max_points: int = 200, solnum: Any = None,
                           model: str | None = None) -> str:
        """Evaluate a field on all mesh nodes of a solution dataset (pointwise).

        API-only ``Eval`` feature: returns the expression sampled at every mesh
        node of the dataset (not an integral). Output includes per-expression
        min/max/mean and a capped value list. For volume integrals/averages use
        result_integrate(result_kind="volume") / result_average.

        Args:
            expressions: expressions to evaluate, e.g. ["T"].
            dataset: dataset tag that maps directly to a solution ("dset1").
            max_points: cap on returned points (default 200).
            solnum: 1-based solution number(s) (None = all).
            model: model name/tag (None = current model).
        """
        return run_tool(
            lambda: _field_eval("Eval", model=model, dataset=dataset,
                                expressions=[str(e) for e in expressions or []],
                                coords=None, solnum=solnum, max_points=max_points),
            context="result_eval_volume")

    def result_eval_surface(expressions: list[str], dataset: str,
                            solnum: Any = None, max_points: int = 200,
                            model: str | None = None) -> str:
        """Evaluate a field on a surface/cut-plane dataset (pointwise values on it).

        Uses the API-only ``Interp`` feature with the given dataset (create it
        with dataset_create, e.g. type="CutPlane"). Returns coordinates and
        values at the dataset points plus min/max/mean per expression.

        Args:
            expressions: expressions to evaluate, e.g. ["T"].
            dataset: CutPlane/Surface dataset tag (e.g. "cpl1").
            solnum: 1-based solution number(s) (None = all).
            max_points: cap on returned points (default 200).
            model: model name/tag (None = current model).
        """
        return run_tool(
            lambda: _field_eval("Interp", model=model, dataset=dataset,
                                expressions=[str(e) for e in expressions or []],
                                coords=None, solnum=solnum, max_points=max_points),
            context="result_eval_surface")

    def result_eval_line(expressions: list[str], dataset: str | None = None,
                         entities: Any = None, named_selection: str | None = None,
                         kind: str = "average", solnum: Any = None,
                         max_points: int = 200, model: str | None = None) -> str:
        """Evaluate on a line: pointwise along a CutLine dataset or line integrals.

        * dataset given (e.g. a CutLine3D dataset): Interp at all line points,
          returns coordinates + values + min/max/mean.
        * entities/named_selection given: line entities (dimension 1) evaluated
          with the ``kind`` operation: "integral" (IntLine), "average" (AvLine),
          "max"/"min", "stddev", "measure".

        Args:
            expressions: expressions, e.g. ["T"].
            dataset: CutLine3D dataset tag for pointwise sampling along the line.
            entities: line entity numbers (None = all line entities with kind op).
            named_selection: named line selection.
            kind: "integral" (default for entities is average), "average", "max",
                "min", "stddev", "measure".
            solnum: 1-based solution number(s) (None = all).
            max_points: cap on returned points for dataset sampling.
            model: model name/tag (None = current model).
        """
        def _run():
            exprs = [str(e) for e in expressions or []]
            if not exprs:
                raise ComsolMCPError("expressions are required.",
                                     hint='Example: expressions=["T"].',
                                     code="no_expression")
            if dataset:
                payload = _field_eval("Interp", model=model, dataset=dataset,
                                      expressions=exprs, coords=None, solnum=solnum,
                                      max_points=max_points)
                payload["kind"] = "field"
                return payload
            m = _model(model)
            operation = (kind or "average").strip().lower()
            if operation in ("integral", "average", "max", "min", "stddev", "measure"):
                typ, space_dim = _semantic_type(m, operation, "line")
            else:
                typ = _resolve_eval_type(kind, m)
                space_dim = _space_dim(m)
            payload, _meta = _scalar_eval(
                typ, model=model, dataset=None, expressions=exprs if typ not in R.NO_EXPR_TYPES else None,
                entities=entities, named_selection=named_selection, solnum=solnum,
                table=None, properties=None, tag_prefix="eln")
            payload["kind"] = "scalar"
            payload["space_dim"] = space_dim
            return payload
        return run_tool(_run, context="result_eval_line")

    # ==================================================================
    # Integrals / averages / min-max / measures
    # ==================================================================
    def result_integrate(expressions: list[str], kind: str = "volume",
                         dataset: str | None = None, entities: Any = None,
                         named_selection: str | None = None, solnum: Any = None,
                         table: str | None = None, model: str | None = None) -> str:
        """Integrate expressions over domains, boundaries or edges.

        Dimension-aware COMSOL types (verified): 3D -> IntVolume (domains) /
        IntSurface (boundaries) / IntLine (edges); 2D -> IntSurface (domains) /
        IntLine (boundaries). Physical unit includes the integration measure,
        e.g. "m^3*K" for T over a 3D volume or "m^2*K" over a 2D domain.

        Args:
            expressions: expressions to integrate, e.g. ["T"].
            kind: "volume"/"domain" (domains), "surface"/"boundary"
                (boundaries) or "line"/"edge" (edges; 2D: boundaries).
            dataset: dataset tag (None = default solution dataset).
            entities: entity numbers of the resolved dimension (3=domains,
                2=boundaries, 1=edges in 3D; 2D: 2=domains, 1=boundaries);
                default = all entities of that dimension.
            named_selection: named selection instead of entities.
            solnum: 1-based solution number(s) (None = all).
            table: table tag to store the result in.
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            typ, space_dim = _semantic_type(m, "integral", kind, dataset)
            payload, _meta = _scalar_eval(
                typ, model=model, dataset=dataset,
                expressions=_require_expressions(expressions), entities=entities,
                named_selection=named_selection, solnum=solnum, table=table,
                properties=None, tag_prefix="int")
            payload["space_dim"] = space_dim
            return payload
        return run_tool(_run, context="result_integrate")

    def result_average(expressions: list[str], kind: str = "volume",
                       dataset: str | None = None, entities: Any = None,
                       named_selection: str | None = None, solnum: Any = None,
                       table: str | None = None, model: str | None = None) -> str:
        """Average expressions over domains, boundaries or edges.

        Dimension-aware COMSOL types (verified): 3D -> AvVolume / AvSurface /
        AvLine; 2D -> AvSurface (domains) / AvLine (boundaries).

        Args:
            expressions: expressions to average, e.g. ["T"].
            kind: "volume"/"domain", "surface"/"boundary" or "line"/"edge"
                (2D: boundaries).
            dataset: dataset tag (None = default solution dataset).
            entities: entity numbers of the resolved dimension (default = all).
            named_selection: named selection instead of entities.
            solnum: 1-based solution number(s) (None = all).
            table: table tag to store the result in.
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            typ, space_dim = _semantic_type(m, "average", kind, dataset)
            payload, _meta = _scalar_eval(
                typ, model=model, dataset=dataset,
                expressions=_require_expressions(expressions), entities=entities,
                named_selection=named_selection, solnum=solnum, table=table,
                properties=None, tag_prefix="avg")
            payload["space_dim"] = space_dim
            return payload
        return run_tool(_run, context="result_average")

    def result_minmax(expressions: list[str], kind: str = "volume",
                      mode: str = "both", dataset: str | None = None,
                      entities: Any = None, named_selection: str | None = None,
                      solnum: Any = None, model: str | None = None) -> str:
        """Maximum and/or minimum of expressions over domains/boundaries/edges.

        Dimension-aware COMSOL types (verified): 3D -> MaxVolume/MaxSurface/
        MaxLine (Min* alike); 2D -> MaxSurface (domains) / MaxLine (boundaries).

        Args:
            expressions: expressions, e.g. ["T"].
            kind: "volume"/"domain", "surface"/"boundary" or "line"/"edge"
                (2D: boundaries).
            mode: "both" (default), "max" or "min".
            dataset: dataset tag (None = default solution dataset).
            entities: entity numbers of the resolved dimension (default = all).
            named_selection: named selection instead of entities.
            solnum: 1-based solution number(s) (None = all).
            model: model name/tag (None = current model).
        """
        def _run():
            wanted = str(mode or "both").strip().lower()
            if wanted not in ("both", "max", "min"):
                raise ComsolMCPError("mode must be 'both', 'max' or 'min'.",
                                     code="invalid_mode")
            operations = ["max", "min"] if wanted == "both" else [wanted]
            m = _model(model)
            exprs = _require_expressions(expressions)
            out: dict[str, Any] = {}
            collection: dict[str, Any] = {}
            space_dim = _space_dim(m, dataset)
            for operation in operations:
                typ = R.feature_for_dimension(operation, kind, space_dim)
                payload, _meta = _scalar_eval(
                    typ, model=model, dataset=dataset,
                    expressions=exprs, entities=entities,
                    named_selection=named_selection, solnum=solnum, table=None,
                    properties=None, tag_prefix=operation)
                units = payload.get("units")
                out[operation] = (payload["value"] if "value" in payload
                                  else payload.get("values", payload.get("rows")))
                collection[operation] = {"value": out[operation], "units": units,
                                         "feature": payload.get("feature"),
                                         "type": typ}
            result = {"mode": wanted, "kind": kind, "results": collection,
                      "dataset": dataset or R.default_result_dataset(m),
                      "space_dim": space_dim,
                      "n_solutions": len(collection[operations[0]].get("units") or [])
                      or None}
            return result
        return run_tool(_run, context="result_minmax")

    def result_mass_properties(dataset: str | None = None, entities: Any = None,
                               named_selection: str | None = None,
                               expressions: list[str] | None = None,
                               solnum: Any = None, table: str | None = None,
                               model: str | None = None) -> str:
        """Volume, mass (and center-of-mass unit) of selected domains.

        Uses the COMSOL ``MassProperties`` feature (verified working with the
        default three-expression set ``["1", "comp1.spatial.rho", "1/1[m^2]"]``).
        Returned rows are [volume, mass]; units ["m^3", "kg"]. The third unit
        ("m") belongs to the (optional) center-of-mass expression.

        Args:
            dataset: dataset tag (None = default solution dataset).
            entities: domain numbers (default = all domains).
            named_selection: named domain selection instead of entities.
            expressions: optional explicit 3 expressions (volume, mass, arm);
                default is COMSOL's density-based set. Must have length 3.
            solnum: 1-based solution number(s) (None = all).
            table: table tag to store the result in.
            model: model name/tag (None = current model).
        """
        def _run():
            if expressions is not None and len(expressions) != 3:
                raise ComsolMCPError(
                    "MassProperties needs exactly 3 expressions: [volume integrand, "
                    "mass density, center-of-mass arm].",
                    hint='Use expressions=["1", "comp1.spatial.rho", "1/1[m^2]"] (default).',
                    code="bad_expression")
            payload, meta = _scalar_eval(
                "MassProperties", model=model, dataset=dataset,
                expressions=expressions, entities=entities,
                named_selection=named_selection, solnum=solnum, table=table,
                properties=None, tag_prefix="mass")
            rows = payload.get("rows") or []
            volumes = rows[0] if len(rows) > 0 else []
            masses = rows[1] if len(rows) > 1 else []
            payload["volume"] = volumes[0] if len(volumes) == 1 else volumes
            payload["mass"] = masses[0] if len(masses) == 1 else masses
            payload["row_labels"] = ["volume", "mass"]
            units = payload.get("units") or []
            payload["unit_map"] = {
                "volume": units[0] if len(units) > 0 else "m^3",
                "mass": units[1] if len(units) > 1 else "kg",
            }
            payload.pop("value", None)
            payload.pop("values", None)
            return payload
        return run_tool(_run, context="result_mass_properties")

    def result_measure(kind: str = "volume", dataset: str | None = None,
                       entities: Any = None, named_selection: str | None = None,
                       solnum: Any = None, table: str | None = None,
                       model: str | None = None) -> str:
        """Measure volume / area / line length / distance between two points.

        Dimension-aware COMSOL types (verified): 3D -> MeasureVolume (domains) /
        MeasureSurface (boundaries) / MeasureLine (edges); 2D -> MeasureSurface
        (domain area) / MeasureLine (boundary length). "distance" always uses
        MeasureDistance with exactly two point entities.

        Args:
            kind: "volume"/"domain", "surface"/"boundary", "line"/"edge" or
                "distance" ("distance" needs exactly two point entities).
            dataset: dataset tag (None = default solution dataset).
            entities: entity numbers; for "distance" exactly two point entities.
            named_selection: named selection instead of entities.
            solnum: 1-based solution number(s) (None = all).
            table: table tag to store the result in.
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            key = str(kind).strip().lower()
            dimension = "point" if key == "distance" else key
            typ, space_dim = _semantic_type(m, "measure", dimension, dataset)
            payload, _meta = _scalar_eval(
                typ, model=model, dataset=dataset, expressions=None,
                entities=entities, named_selection=named_selection, solnum=solnum,
                table=table, properties=None, tag_prefix="meas")
            payload["kind"] = "measure"
            payload["space_dim"] = space_dim
            return payload
        return run_tool(_run, context="result_measure")

    def result_stddev(expressions: list[str], kind: str = "volume",
                      dataset: str | None = None, entities: Any = None,
                      named_selection: str | None = None, solnum: Any = None,
                      model: str | None = None) -> str:
        """Standard deviation of expressions over domains/boundaries/edges.

        Dimension-aware COMSOL types (verified): 3D -> StdDevVolume /
        StdDevSurface / StdDevLine; 2D -> StdDevSurface (domains) /
        StdDevLine (boundaries).

        Args:
            expressions: expressions, e.g. ["T"].
            kind: "volume"/"domain", "surface"/"boundary" or "line"/"edge"
                (2D: boundaries).
            dataset: dataset tag (None = default solution dataset).
            entities: entity numbers of the resolved dimension (default = all).
            named_selection: named selection instead of entities.
            solnum: 1-based solution number(s) (None = all).
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            typ, space_dim = _semantic_type(m, "stddev", kind, dataset)
            payload, _meta = _scalar_eval(
                typ, model=model, dataset=dataset,
                expressions=_require_expressions(expressions), entities=entities,
                named_selection=named_selection, solnum=solnum, table=None,
                properties=None, tag_prefix="std")
            payload["space_dim"] = space_dim
            return payload
        return run_tool(_run, context="result_stddev")

    # ==================================================================
    # Tables
    # ==================================================================
    def table_list(model: str | None = None) -> str:
        """List result tables (tag, label, rows, columns).

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            result = _result(model)
            items = []
            for tag in tags_of(result.table()):
                try:
                    table = result.table(tag)
                    items.append(R.table_payload(table, max_rows=0) | {"rows": None})
                except Exception as exc:  # noqa: BLE001
                    items.append({"tag": tag, "error": short_exc(exc, 200)})
            return {"tables": items, "count": len(items)}
        return run_tool(_run, context="table_list")

    def result_table_create(tag: str | None = None,
                            headers: list[str] | None = None,
                            rows: list[list[float]] | None = None,
                            model: str | None = None) -> str:
        """Create a result table, optionally with column headers and numeric rows.

        Tables are normally filled by evaluation features: pass the table tag to
        result_integrate/result_average/result_minmax (``table="tbl1"``). This
        tool also allows creating a table with explicit data.

        Args:
            tag: table tag (None = auto "tblN").
            headers: column headers, e.g. ["t", "T_avg"] (units may be appended
                in parentheses like "T (K)").
            rows: numeric rows, e.g. [[0, 293.15], [1, 310.2]].
            model: model name/tag (None = current model).
        """
        def _run():
            result = _result(model)
            container = result.table()
            table_tag = str(tag) if tag else R.unique_tag(container, "tbl")
            try:
                table = container.create(table_tag, "Table")
            except Exception as exc:
                raise ComsolMCPError(
                    f"Could not create table '{table_tag}': {short_exc(exc, 400)}",
                    hint="Table tags must be unique; see table_list.",
                    code="table_create_failed") from exc
            if headers:
                try:
                    table.setColumnHeaders(jcast([str(h) for h in headers]))
                except Exception as exc:
                    raise ComsolMCPError(f"Could not set table headers: {short_exc(exc, 300)}",
                                         code="table_write_failed") from exc
            applied_rows = 0
            for row in rows or []:
                try:
                    table.addRow(jcast([float(value) for value in row]))
                    applied_rows += 1
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Could not add row {row!r} to table '{table_tag}': {short_exc(exc, 300)}",
                        hint="Rows must be lists of finite numbers.", code="table_write_failed") from exc
            payload = R.table_payload(table, max_rows=_max_items())
            payload["applied_rows"] = applied_rows
            return payload
        return run_tool(_run, context="result_table_create")

    def result_table_read(tag: str | None = None, max_rows: int = 100,
                          model: str | None = None) -> str:
        """Read a result table: column headers, real (and imaginary) rows.

        Args:
            tag: table tag (None = use the most recently created table).
            max_rows: cap on returned rows (default 100).
            model: model name/tag (None = current model).
        """
        def _run():
            result = _result(model)
            available = tags_of(result.table())
            if not available:
                raise ComsolMCPError("The model has no result tables.",
                                     hint="Create/derive one with result_table_create or pass "
                                          "table='tbl1' to an evaluation tool.",
                                     code="no_tables")
            table_tag = str(tag) if tag else available[-1]
            if table_tag not in available:
                raise ComsolMCPError(
                    f"Table '{table_tag}' does not exist.",
                    hint=f"Available tables: {available}", code="table_not_found")
            payload = R.table_payload(result.table(table_tag),
                                      max_rows=max(1, int(max_rows)))
            payload["available"] = available
            return payload
        return run_tool(_run, context="result_table_read")

    # ==================================================================
    # Data export
    # ==================================================================
    def result_export_data(expressions: list[str], dataset: str | None = None,
                           filename: str | None = None,
                           coords: list[list[float]] | None = None,
                           solnum: Any = None, model: str | None = None) -> str:
        """Export expression data to a CSV/TXT file (COMSOL Data export).

        Writes mesh-node/dataset-point values with a COMSOL comment header that
        contains the units (e.g. ``% X,Y,Z,T (K)``). Files are written into the
        artifact workspace unless ``filename`` is absolute. The response
        includes the path, column names with units, row count and a preview.

        Args:
            expressions: expressions to export, e.g. ["T"].
            dataset: dataset tag (None = default solution dataset). CutPlane /
                CutPoint datasets work and export their points.
            filename: output path; relative paths go to the artifact workspace.
                Extension .csv or .txt (default .csv).
            coords: optional explicit coordinates -> creates a temporary
                CutPoint3D dataset and exports the values at those points.
            solnum: 1-based solution number(s) (None = all); for multi-solution
                datasets every selected solution becomes a block in the file.
            model: model name/tag (None = current model).
        """
        def _run():
            exprs = [str(e) for e in expressions or []]
            if not exprs:
                raise ComsolMCPError("expressions are required for data export.",
                                     hint='Example: expressions=["T"].',
                                     code="no_expression")
            m = _model(model)
            result = m.java.result()
            export_dataset = dataset
            temporary_dataset = None
            if coords:
                points = _validate_points(coords)
                temp_tag = R.unique_tag(result.dataset(), "cpt")
                cutpoint = result.dataset().create(temp_tag, "CutPoint3D")
                if dataset:
                    jset(cutpoint, "data", str(dataset))
                jset(cutpoint, "pointx", [str(point[0]) for point in points])
                if len(points[0]) > 1:
                    jset(cutpoint, "pointy", [str(point[1]) for point in points])
                if len(points[0]) > 2:
                    jset(cutpoint, "pointz", [str(point[2]) for point in points])
                export_dataset = temp_tag
                temporary_dataset = temp_tag
            directory = workspace.run_dir(m.name(), "export")
            suffix = ".csv"
            if filename:
                suffix = Path(str(filename)).suffix or ".csv"
            target = workspace.resolve_output(filename, directory=directory,
                                              stem="result_data", ext=suffix)
            export_tag = R.unique_tag(result.export(), "data")
            try:
                export = result.export().create(export_tag, "Data")
                jset(export, "expr", [str(e) for e in exprs])
                if export_dataset:
                    jset(export, "data", str(export_dataset))
                jset(export, "filename", str(target))
                for prop, value in (("ifexists", "overwrite"), ("header", True),
                                    ("includecoords", True), ("fullprec", True)):
                    try:
                        jset(export, prop, value)
                    except Exception:
                        pass
                if solnum is not None:
                    values = [int(solnum)] if isinstance(solnum, (int, np.integer)) else \
                        [int(s) for s in solnum]
                    try:
                        jset(export, "innerinput", "manual")
                        jset(export, "solnum", values)
                    except Exception:
                        pass
                export.run()
            except ComsolMCPError:
                raise
            except Exception as exc:
                raise ExportError(
                    f"Data export failed: {short_exc(exc, 600)}",
                    hint="Check the dataset tag (dataset_list), expression validity "
                         "(result_available_expressions), and the filename.") from exc
            finally:
                if temporary_dataset:
                    R.remove_if_present(result.dataset(), temporary_dataset)
            parsed = R.parse_export_file(target, preview_rows=5)
            parsed["export"] = export_tag
            parsed["dataset"] = export_dataset
            parsed["expressions"] = exprs
            units = [column.get("unit") for column in parsed.get("columns", [])]
            if units:
                parsed["units"] = units
            return parsed
        return run_tool(_run, context="result_export_data")

    # ==================================================================
    # Solutions / multi-solution helpers
    # ==================================================================
    def result_solution_values(dataset: str | None = None,
                               model: str | None = None) -> str:
        """Return solution/time/parameter values behind result datasets.

        For each dataset the referenced solution is resolved and its stored
        parameter values are returned: time values for transient studies
        (``pvals``, e.g. [0, 0.5, 1, 2]) or parameter tuples for parametric
        sweeps, plus solution level names/descriptions.

        Args:
            dataset: dataset tag to inspect (None = all datasets).
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            result = m.java.result()
            available = tags_of(result.dataset())
            requested = [str(dataset)] if dataset else available
            if dataset and str(dataset) not in available:
                raise ComsolMCPError(f"Dataset '{dataset}' does not exist.",
                                     hint=f"Available datasets: {available}",
                                     code="dataset_not_found")
            datasets: list[dict] = []
            solutions: dict[str, dict] = {}
            for tag in requested:
                try:
                    info = R.dataset_info(m, tag)
                except Exception as exc:  # noqa: BLE001
                    datasets.append({"dataset": tag, "error": short_exc(exc, 200)})
                    continue
                datasets.append({"dataset": tag, **info})
                solution_tag = info.get("solution")
                if solution_tag and solution_tag not in solutions:
                    try:
                        solutions[solution_tag] = R.solution_summary(m, solution_tag)
                    except Exception as exc:  # noqa: BLE001
                        solutions[solution_tag] = {"solution": solution_tag,
                                                   "error": short_exc(exc, 200)}
            return {"datasets": datasets,
                    "solutions": [{"solution": tag, **info}
                                  for tag, info in solutions.items()],
                    "count": len(datasets)}
        return run_tool(_run, context="result_solution_values")

    def result_eval_all_solutions(expressions: list[str],
                                  eval_type: str = "average",
                                  kind: str = "volume",
                                  dataset: str | None = None,
                                  entities: Any = None,
                                  named_selection: str | None = None,
                                  model: str | None = None) -> str:
        """Evaluate an expression for every solution/time in a dataset.

        The evaluation matrix columns are the solutions of the dataset (e.g. a
        transient dataset with N stored times) and the response adds a compact
        ``solutions`` list mapping solnum -> time/parameter value.
        Defaults to a domain average (3D: AvVolume, 2D: AvSurface), which works
        for field variables; pass eval_type="global" for global-scope
        expressions.

        Args:
            expressions: expressions, e.g. ["T"].
            eval_type: alias like "average", "integral", "global", "max", "min"
                or an exact numerical type.
            kind: dimension for the alias: "volume"/"domain",
                "surface"/"boundary" or "line" (2D: boundaries).
            dataset: dataset containing all solutions (e.g. "dset2" after a
                transient solve). None = default dataset.
            entities: entity numbers of that dimension (default = all).
            named_selection: named selection instead of entities.
            model: model name/tag (None = current model).
        """
        def _run():
            m = _model(model)
            key = str(eval_type).strip().lower().replace("-", "_").replace(" ", "_")
            if key in ("average", "integral", "max", "min", "stddev", "measure"):
                typ, space_dim = _semantic_type(m, key, kind, dataset)
            elif key == "both":
                raise ComsolMCPError("Use result_minmax for max+min.",
                                     code="invalid_eval_type")
            else:
                typ = _resolve_eval_type(eval_type, m, dataset)
                space_dim = _space_dim(m, dataset)
            payload, meta = _scalar_eval(
                typ, model=model, dataset=dataset,
                expressions=_require_expressions(expressions), entities=entities,
                named_selection=named_selection, solnum=None, table=None,
                properties=None, tag_prefix="evs")
            solutions = _solution_labels(m, payload.get("dataset"),
                                         int(payload.get("n_solutions") or 0), None)
            if solutions:
                payload["solutions"] = solutions
            payload["kind"] = "all_solutions"
            payload["space_dim"] = space_dim
            return payload
        return run_tool(_run, context="result_eval_all_solutions")

    def result_available_expressions(candidates: list[str],
                                     dataset: str | None = None,
                                     coords: list[list[float]] | None = None,
                                     model: str | None = None) -> str:
        """Check which candidate expressions are valid, with their physical units.

        Each candidate is evaluated with the API-only ``Interp`` feature at a
        point (default: geometry centre), so field expressions are tested in
        their native spatial scope. Returns ok/error, unit and value per
        candidate -useful before wiring expressions into plots/exports.

        Args:
            candidates: candidate expressions, e.g. ["T", "ht.ntflux", "u", "1+"].
            dataset: dataset tag (None = first solution dataset).
            coords: point [[x, y, z]] used for the probe (default = geometry centre).
            model: model name/tag (None = current model).
        """
        def _run():
            names = [str(c) for c in candidates or []]
            if not names:
                raise ComsolMCPError("candidates is empty.",
                                     hint='Example: candidates=["T", "ht.ntflux"].',
                                     code="no_expression")
            m = _model(model)
            point_list = _validate_points(coords) if coords else [R.center_point(m)]
            point = point_list[0]
            feature, tag = _create_numerical(m.java.result(), "Interp", "chk")
            dataset_tag = dataset
            if dataset_tag:
                R.set_dataset(feature, dataset_tag)
            else:
                dataset_tag = R.read_dataset_tag(feature)
            _set_interp_coordinates(feature, [point])
            results: list[dict] = []
            for name in names:
                entry: dict[str, Any] = {"expression": name}
                try:
                    R.set_expressions(feature, [name])
                    feature.run()
                    real = R.read_real(feature)
                    units = R.read_units(feature)
                    value = None
                    if real.size:
                        try:
                            value = float(real.flat[0])
                        except (TypeError, ValueError):
                            value = None
                    entry.update({"ok": True, "unit": units[0] if units else None,
                                  "value": value})
                except Exception as exc:  # noqa: BLE001 - invalid expr is a normal outcome
                    entry.update({"ok": False, "error": short_exc(exc, 300)})
                results.append(entry)
            try:
                m.java.result().numerical().remove(tag)
            except Exception:
                pass
            return {"probe_point": point, "dataset": dataset_tag,
                    "expressions": results,
                    "ok_count": sum(1 for item in results if item.get("ok"))}
        return run_tool(_run, context="result_available_expressions")

    # ==================================================================
    # Registration
    # ==================================================================
    for fn in (
        dataset_list, dataset_create, dataset_info, dataset_set_property, dataset_remove,
        result_numerical_list, result_create, result_remove,
        result_evaluate, result_eval_global, result_eval_point,
        result_eval_volume, result_eval_surface, result_eval_line,
        result_integrate, result_average, result_minmax,
        result_mass_properties, result_measure, result_stddev,
        table_list, result_table_create, result_table_read,
        result_export_data, result_solution_values,
        result_eval_all_solutions, result_available_expressions,
    ):
        add_tool(server, fn)


# ---------------------------------------------------------------------------
# Module-level helpers used inside the closures above
# ---------------------------------------------------------------------------

def _validate_points(coords: Iterable[Iterable[float]]) -> list[list[float]]:
    points: list[list[float]] = []
    for point in coords:
        try:
            values = [float(value) for value in point]
        except (TypeError, ValueError) as exc:
            raise ComsolMCPError(
                f"Invalid coordinate {point!r}: coordinates must be numbers.",
                code="bad_coordinates") from exc
        if not values:
            raise ComsolMCPError("Empty coordinate.", code="bad_coordinates")
        points.append(values)
    if not points:
        raise ComsolMCPError("coords is empty.", code="bad_coordinates")
    width = len(points[0])
    if any(len(item) != width for item in points):
        raise ComsolMCPError("All coordinates must have the same dimension.",
                             code="bad_coordinates")
    return points


def _compact(properties: dict[str, Any], limit: int = 500) -> dict[str, Any]:
    """JSON-safe, size-capped property dictionary."""
    from ..core.jutil import jsonify

    data = jsonify(properties)
    if not isinstance(data, dict):
        return {"value": data}
    if len(data) <= limit:
        return data
    trimmed = dict(list(data.items())[:limit])
    trimmed["_truncated_keys"] = len(data) - limit
    return trimmed

