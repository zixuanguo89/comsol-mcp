"""Helpers for COMSOL *Results* (datasets, numerical evaluation, tables, export).

Everything in this module works on raw ``com.comsol.clientapi`` objects obtained
from ``model.java.result()``.  The helpers were derived from live COMSOL 6.4
experiments; the quirks they encode are:

* ``numerical(tag).getData()`` only exists for the API-only field features
  ``Eval``, ``Interp`` and ``Global`` (data shape ``[expr][solnum][point]``).
  All "derived value" features (``IntVolume``, ``AvSurface``, ``MaxVolume``,
  ``EvalGlobal``, ``MassProperties``, ...) must be read with
  ``getReal()``/``getImag()`` (matrix ``[row][solution]``).
* Point-like derived features (``EvalPoint``) select *geometry points*; for
  arbitrary coordinates the API-only ``Interp`` feature is used, whose
  ``setInterpolationCoordinates`` expects a ``sdim x n_points`` matrix.
* Derived-value features have an **empty** selection right after creation
  (unlike the GUI, which defaults to "all domains"), so callers must apply a
  selection or the result is 0/NaN.
* The physical unit of an evaluation is exposed by the feature's ``unit``
  property after ``run()``; it is a string array per expression for most
  features and a single string for the ``Measure*`` features.
* ``Data`` export writes a comment header whose last ``%`` line lists the
  columns with units (e.g. ``% X,Y,Z,T (K)``).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from ..errors import ComsolMCPError, ExportError
from .jutil import jcast, jget, jprops, jstr

# ``to_py`` lives here because every result reader needs it.
def to_py(value: Any, *, max_items: int | None = None) -> Any:
    """Convert Java arrays / jpype values to plain JSON-safe Python objects."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        return value
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (list, tuple)):
        seq = list(value)
        if max_items is not None:
            seq = seq[:max_items]
        return [to_py(item) for item in seq]
    try:  # Java / jpype arrays are iterable
        items = list(value)
    except TypeError:
        items = None
    if items is not None:
        if max_items is not None:
            items = items[:max_items]
        return [to_py(item) for item in items]
    # Scalar Java wrappers (java.lang.Double/Integer/String, ...)
    for attr in ("doubleValue", "floatValue", "intValue", "longValue"):
        fn = getattr(value, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                pass
    return jstr(value)


# ---------------------------------------------------------------------------
# Numerical feature classification (verified against live COMSOL 6.4)
# ---------------------------------------------------------------------------

#: features whose result is read with getReal()/getImag(): matrix [row][solution]
SCALAR_TYPES: dict[str, dict[str, str]] = {
    "IntVolume": {"dim": "volume", "op": "integral", "label": "Volume integral"},
    "IntSurface": {"dim": "surface", "op": "integral", "label": "Surface integral"},
    "IntLine": {"dim": "line", "op": "integral", "label": "Line integral"},
    "AvVolume": {"dim": "volume", "op": "average", "label": "Volume average"},
    "AvSurface": {"dim": "surface", "op": "average", "label": "Surface average"},
    "AvLine": {"dim": "line", "op": "average", "label": "Line average"},
    "MaxVolume": {"dim": "volume", "op": "max", "label": "Volume maximum"},
    "MaxSurface": {"dim": "surface", "op": "max", "label": "Surface maximum"},
    "MaxLine": {"dim": "line", "op": "max", "label": "Line maximum"},
    "MinVolume": {"dim": "volume", "op": "min", "label": "Volume minimum"},
    "MinSurface": {"dim": "surface", "op": "min", "label": "Surface minimum"},
    "MinLine": {"dim": "line", "op": "min", "label": "Line minimum"},
    "StdDevVolume": {"dim": "volume", "op": "stddev", "label": "Volume standard deviation"},
    "StdDevSurface": {"dim": "surface", "op": "stddev", "label": "Surface standard deviation"},
    "StdDevLine": {"dim": "line", "op": "stddev", "label": "Line standard deviation"},
    "MeasureVolume": {"dim": "volume", "op": "measure", "label": "Volume measure"},
    "MeasureSurface": {"dim": "surface", "op": "measure", "label": "Surface measure"},
    "MeasureLine": {"dim": "line", "op": "measure", "label": "Line measure"},
    "MeasureDistance": {"dim": "point", "op": "measure", "label": "Distance measure"},
    "EvalPoint": {"dim": "point", "op": "eval", "label": "Point evaluation"},
    "EvalGlobal": {"dim": "global", "op": "eval", "label": "Global evaluation"},
    "EvalGlobalSweep": {"dim": "global", "op": "eval", "label": "Global sweep evaluation"},
    "EvalGlobalMatrix": {"dim": "global", "op": "eval", "label": "Global matrix evaluation"},
    "EvalPointMatrix": {"dim": "point", "op": "eval", "label": "Point matrix evaluation"},
    "MassProperties": {"dim": "volume", "op": "mass", "label": "Mass properties"},
}

#: API-only field features read with getData() (shape [expr][solnum][point])
FIELD_TYPES: dict[str, dict[str, str]] = {
    "Eval": {"dim": "volume", "label": "Field evaluation on solution"},
    "Interp": {"dim": "point", "label": "Interpolation at points / dataset"},
    "Global": {"dim": "global", "label": "Global field evaluation"},
}

#: features that take no expression (their value is a measure)
NO_EXPR_TYPES = {"MeasureVolume", "MeasureSurface", "MeasureLine", "MeasureDistance"}

#: features that require exactly two point entities
TWO_POINT_TYPES = {"MeasureDistance"}

#: default "all entities" selection is meaningful for these features
ALL_ENTITIES_TYPES = {
    "IntVolume", "IntSurface", "IntLine",
    "AvVolume", "AvSurface", "AvLine",
    "MaxVolume", "MaxSurface", "MaxLine",
    "MinVolume", "MinSurface", "MinLine",
    "StdDevVolume", "StdDevSurface", "StdDevLine",
    "MeasureVolume", "MeasureSurface", "MeasureLine",
    "MassProperties",
}

_KIND_TYPES: dict[tuple[str, str], str] = {
    ("integral", "volume"): "IntVolume",
    ("integral", "surface"): "IntSurface",
    ("integral", "line"): "IntLine",
    ("average", "volume"): "AvVolume",
    ("average", "surface"): "AvSurface",
    ("average", "line"): "AvLine",
    ("max", "volume"): "MaxVolume",
    ("max", "surface"): "MaxSurface",
    ("max", "line"): "MaxLine",
    ("min", "volume"): "MinVolume",
    ("min", "surface"): "MinSurface",
    ("min", "line"): "MinLine",
    ("stddev", "volume"): "StdDevVolume",
    ("stddev", "surface"): "StdDevSurface",
    ("stddev", "line"): "StdDevLine",
    ("measure", "volume"): "MeasureVolume",
    ("measure", "surface"): "MeasureSurface",
    ("measure", "line"): "MeasureLine",
    ("measure", "point"): "MeasureDistance",
}

DIMENSIONS = ("volume", "surface", "line", "point", "global")
OPERATIONS = ("integral", "average", "max", "min", "stddev", "measure")


def feature_for(operation: str, dimension: str) -> str:
    """Map an (operation, dimension) pair to the COMSOL numerical type (3D names)."""
    key = (operation.strip().lower(), dimension.strip().lower())
    try:
        return _KIND_TYPES[key]
    except KeyError as exc:
        raise ComsolMCPError(
            f"No COMSOL 6.4 numerical feature for operation='{operation}' "
            f"dimension='{dimension}'.",
            hint=f"Supported combinations: {sorted(_KIND_TYPES)}. "
                 "Use result_numerical_list / catalog_numerical_types to inspect available types.",
            code="invalid_eval_kind",
        ) from exc


#: user-facing geometric kind -> canonical semantic dimension
_SEMANTIC_ALIASES: dict[str, str] = {
    "volume": "volume", "volumes": "volume", "domain": "volume", "domains": "volume",
    "3d": "volume", "solid": "volume",
    "surface": "surface", "surfaces": "surface", "boundary": "surface",
    "boundaries": "surface", "face": "surface", "faces": "surface", "2d": "surface",
    "line": "line", "lines": "line", "edge": "line", "edges": "line",
    "curve": "line", "curves": "line", "1d": "line",
    "point": "point", "points": "point", "vertex": "point", "vertices": "point",
    "0d": "point",
}

#: semantic dimension -> concrete COMSOL entity family for a given model space dim.
#: 3D: domains=Volume, boundaries=Surface, edges=Line
#: 2D: domains=Surface, boundaries=Line (2D edges are points -> unsupported)
#: 1D: domains=Line (1D boundaries are points -> unsupported)
_CONCRETE_FOR_SPACE_DIM: dict[int, dict[str, str]] = {
    3: {"volume": "volume", "surface": "surface", "line": "line"},
    2: {"volume": "surface", "surface": "line", "line": "line"},
    1: {"volume": "line", "line": "line"},
}


def normalize_semantic_dimension(dimension: Any) -> str:
    """Normalise 'volume/domain', 'surface/boundary', 'line/edge', 'point' aliases."""
    key = str(dimension or "").strip().lower().replace(" ", "").replace("-", "")
    if key in _SEMANTIC_ALIASES:
        return _SEMANTIC_ALIASES[key]
    raise ComsolMCPError(
        f"Unknown entity kind '{dimension}'.",
        hint="Use 'volume'/'domain', 'surface'/'boundary', 'line'/'edge' or 'point'.",
        code="invalid_kind",
    )


def feature_for_dimension(operation: str, dimension: str, space_dim: int) -> str:
    """Dimension-aware (operation, geometric kind) -> COMSOL numerical type.

    COMSOL's Int*/Av*/Max*/Min*/StdDev*/Measure* families are named after the
    *3D* entity dimension, so in a 2D model a domain integral uses
    ``IntSurface`` and a boundary integral uses ``IntLine`` (verified live).
    """
    op = str(operation or "").strip().lower()
    if op not in ("integral", "average", "max", "min", "stddev", "measure"):
        raise ComsolMCPError(
            f"Unknown evaluation operation '{operation}'.",
            hint="Use integral, average, max, min, stddev or measure.",
            code="invalid_eval_kind",
        )
    semantic = normalize_semantic_dimension(dimension)
    if semantic == "point":
        if op == "measure":
            return "MeasureDistance"
        raise ComsolMCPError(
            f"'{op}' over point entities is not available in COMSOL 6.4.",
            hint="Only MeasureDistance supports point entities; for field values at "
                 "points use result_eval_point.",
            code="dimension_mismatch",
        )
    mapping = _CONCRETE_FOR_SPACE_DIM.get(int(space_dim))
    if mapping is None:
        raise ComsolMCPError(
            f"Unsupported model space dimension {space_dim} for '{op}'.",
            hint="Supported space dimensions are 1, 2 and 3.",
            code="dimension_mismatch",
        )
    concrete = mapping.get(semantic)
    if concrete is None:
        raise ComsolMCPError(
            f"'{op}' over {semantic} entities is not available in a {space_dim}D model.",
            hint=("In a 1D model only domain (line) entities are supported; boundaries "
                  "are points. In a 2D model domains are surfaces and boundaries are "
                  "lines."),
            code="dimension_mismatch",
        )
    return _KIND_TYPES[(op, concrete)]


# ---------------------------------------------------------------------------
# Space-dimension detection
# ---------------------------------------------------------------------------

def _component_geometry_sdim(model: Any, component: str | None,
                             geometry: str | None) -> int | None:
    """Return the space dimension of a component geometry (2D -> 2, ...)."""
    jm = model.java
    factories = []
    if component and geometry:
        factories.append(lambda: jm.component(str(component)).geom(str(geometry)))
    if geometry:
        factories.append(lambda: jm.geom(str(geometry)))
    for factory in factories:
        try:
            space_dim = int(factory().getSDim())
        except Exception:
            continue
        if 1 <= space_dim <= 3:
            return space_dim
    return None


def dataset_geometry(model: Any, dataset_tag: str) -> tuple[str | None, str | None]:
    """Return (component, geometry) tags a dataset refers to."""
    try:
        dataset = model.java.result().dataset(str(dataset_tag))
    except Exception:
        return None, None
    component = geometry = None
    for prop in ("comp", "geom"):
        try:
            value = to_py(jget(dataset, prop))
        except Exception:
            continue
        if isinstance(value, str) and value not in ("", "none"):
            if prop == "comp":
                component = value
            else:
                geometry = value
    return component, geometry


def default_result_dataset(model: Any) -> str | None:
    """Return the first Solution dataset (fallback: first dataset) of a model."""
    try:
        dataset_tags = tags(model.java.result().dataset())
    except Exception:
        return None
    if not dataset_tags:
        return None
    for dataset_tag in dataset_tags:
        try:
            dataset_type = jstr(model.java.result().dataset(dataset_tag).getType())
        except Exception:
            dataset_type = ""
        if dataset_type == "Solution":
            return dataset_tag
    return dataset_tags[0]


def model_space_dimension(model: Any, dataset: str | None = None) -> int:
    """Detect the geometry space dimension used for results evaluation.

    Resolution order: the given dataset's geometry -> the first Solution
    dataset's geometry -> the first component geometry -> first model geometry.
    Falls back to 3 when nothing can be inspected (e.g. no geometry yet).
    """
    if dataset:
        component, geometry = dataset_geometry(model, dataset)
        space_dim = _component_geometry_sdim(model, component, geometry)
        if space_dim:
            return space_dim
    fallback_dataset = default_result_dataset(model)
    if fallback_dataset and fallback_dataset != dataset:
        component, geometry = dataset_geometry(model, fallback_dataset)
        space_dim = _component_geometry_sdim(model, component, geometry)
        if space_dim:
            return space_dim
    try:
        for component in tags(model.java.component()):
            node = model.java.component(component)
            for geometry in tags(node.geom()):
                space_dim = _component_geometry_sdim(model, component, geometry)
                if space_dim:
                    return space_dim
    except Exception:
        pass
    try:
        for geometry in tags(model.java.geom()):
            space_dim = _component_geometry_sdim(model, None, geometry)
            if space_dim:
                return space_dim
    except Exception:
        pass
    return 3



def is_field_type(typ: str) -> bool:
    return typ in FIELD_TYPES


def is_scalar_type(typ: str) -> bool:
    return typ in SCALAR_TYPES


# ---------------------------------------------------------------------------
# Tags / lists
# ---------------------------------------------------------------------------

def tags(container: Any) -> list[str]:
    from .jutil import tags_of
    return tags_of(container)


def unique_tag(container: Any, prefix: str) -> str:
    """Return an unused tag in a COMSOL list container (ev1, ev2, ...)."""
    existing = set(tags(container))
    index = 1
    while f"{prefix}{index}" in existing:
        index += 1
    return f"{prefix}{index}"


def remove_if_present(container: Any, tag: str) -> None:
    try:
        container.remove(tag)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Feature configuration helpers
# ---------------------------------------------------------------------------

def set_expressions(feature: Any, expressions: Sequence[str]) -> list[str]:
    exprs = [str(e).strip() for e in expressions if str(e).strip()]
    if not exprs:
        raise ComsolMCPError("At least one expression is required.", code="no_expression")
    try:
        feature.set("expr", jcast(exprs))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not set expressions {exprs} on the numerical feature: {exc}",
            hint="Expressions are COMSOL result expressions, e.g. 'T', 'ht.ntflux', 'sqrt(u^2+v^2)'. "
                 "Check available expressions with result_available_expressions.",
            code="bad_expression",
        ) from exc
    return exprs


def set_dataset(feature: Any, dataset: str | None) -> str | None:
    if not dataset:
        return None
    try:
        feature.set("data", str(dataset))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not set dataset '{dataset}' on the numerical feature: {exc}",
            hint="List available datasets with dataset_list.",
            code="bad_dataset",
        ) from exc
    return str(dataset)


def apply_selection(feature: Any, entities: Any = None,
                    named_selection: str | None = None) -> dict:
    """Apply an entity selection to a numerical feature; return a description."""
    if not hasattr(feature, "selection"):
        if entities or named_selection:
            raise ComsolMCPError(
                "This numerical feature type does not support an entity selection.",
                hint="Global features (EvalGlobal/Global) evaluate in global scope; "
                     "use volume/surface/line/point feature types for selections.",
                code="no_selection",
            )
        return {"selection": None}
    selection = feature.selection()
    if named_selection:
        try:
            selection.named(str(named_selection))
            return {"named_selection": str(named_selection)}
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not apply named selection '{named_selection}': {exc}",
                hint="Named selections live in the model tree under 'selections'. "
                     "Use tree_children('selections') to list them.",
                code="bad_named_selection",
            ) from exc
    if entities is None or entities == "all" or entities == []:
        try:
            selection.all()
            return {"selection": "all"}
        except Exception as exc:
            if entities is None:
                return {"selection": None}
            raise ComsolMCPError(f"Could not select all entities: {exc}",
                                 code="selection_error") from exc
    ints = [int(e) for e in entities]
    try:
        selection.set(jcast(ints))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not select entities {ints}: {exc}",
            hint="Entity numbers are geometry entity indices of the feature dimension "
                 "(3=domains, 2=boundaries, 1=edges, 0=points in 3D).",
            code="selection_error",
        ) from exc
    return {"entities": ints}


def apply_solutions(feature: Any, solnum: Any = None) -> dict:
    """Restrict a numerical feature to specific solution numbers (1-based)."""
    if solnum is None or solnum == [] or solnum == "all":
        return {"solutions": "all"}
    if isinstance(solnum, (int, np.integer)):
        solnum = [int(solnum)]
    values = [int(s) for s in solnum]
    try:
        feature.set("innerinput", "manual")
    except Exception:
        pass
    try:
        feature.set("solnum", jcast(values))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not select solutions {values}: {exc}",
            hint="Solution numbers are 1-based (see result_solution_values); "
                 "parametric sweeps may need outerinput/outersolnum instead.",
            code="bad_solution_selection",
        ) from exc
    return {"solutions": values}


def set_table(feature: Any, table: str | None) -> str | None:
    if not table:
        return None
    try:
        feature.set("table", str(table))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not link numerical feature to table '{table}': {exc}",
            hint="Create the table first with result_table_create; list tables with table_list.",
            code="bad_table",
        ) from exc
    return str(table)


# ---------------------------------------------------------------------------
# Result reading
# ---------------------------------------------------------------------------

def _as_matrix(value: Any) -> np.ndarray:
    data = to_py(value)
    if data is None:
        return np.empty((0, 0), dtype=float)
    if not isinstance(data, list):
        return np.asarray([[data]], dtype=float)
    if len(data) == 0:
        return np.empty((0, 0), dtype=float)
    try:
        matrix = np.asarray(data, dtype=float)
    except (TypeError, ValueError):
        matrix = np.asarray(data, dtype=object)
    if matrix.ndim == 0:
        matrix = matrix.reshape(1, 1)
    elif matrix.ndim == 1:
        matrix = matrix.reshape(1, -1)
    return matrix


def read_real(feature: Any) -> np.ndarray:
    try:
        return _as_matrix(feature.getReal())
    except Exception as exc:
        raise ComsolMCPError(f"Could not read numerical result: {exc}",
                             hint="Call result_evaluate (it runs the feature first); "
                                  "if this persists check the expression and dataset.",
                             code="read_result_error") from exc


def read_imag(feature: Any) -> np.ndarray:
    try:
        return _as_matrix(feature.getImag())
    except Exception:
        return np.empty((0, 0), dtype=float)


def is_complex(feature: Any) -> bool:
    try:
        return bool(feature.isComplex())
    except Exception:
        return False


def read_units(feature: Any) -> list[str | None]:
    """Return the (per-expression) physical units COMSOL assigns to a result."""
    raw = None
    try:
        raw = jget(feature, "unit")
    except Exception:
        raw = None
    units = to_py(raw)
    if units is None:
        return []
    if isinstance(units, str):
        return [units or None]
    if isinstance(units, list):
        out: list[str | None] = []
        for item in units:
            if item is None or item == "":
                out.append(None)
            elif isinstance(item, str):
                out.append(item)
            else:
                out.append(str(item))
        return out
    return [str(units)]


def read_expressions(feature: Any) -> list[str]:
    try:
        raw = to_py(jget(feature, "expr"))
    except Exception:
        return []
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    return [str(item) for item in raw]


def read_dataset_tag(feature: Any) -> str | None:
    for prop in ("data", "dataset"):
        try:
            value = to_py(jget(feature, prop))
        except Exception:
            continue
        if isinstance(value, str) and value not in ("", "none", "parent"):
            return value
    return None


def read_type(feature: Any) -> str:
    try:
        return jstr(feature.getType())
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Payload normalisation
# ---------------------------------------------------------------------------

def _cap_rows(matrix: np.ndarray, max_items: int) -> list[list[Any]]:
    if matrix.size == 0:
        return []
    rows = matrix[:max_items]
    out: list[list[Any]] = []
    for row in rows:
        values = []
        for value in row[:max_items]:
            if isinstance(value, (float, np.floating)):
                values.append(float(value) if math.isfinite(float(value)) else None)
            elif isinstance(value, (int, np.integer)):
                values.append(int(value))
            else:
                try:
                    values.append(float(value))
                except (TypeError, ValueError):
                    values.append(None)
        out.append(values)
    return out


def scalar_payload(feature: Any, *, eval_type: str, expressions: Sequence[str] | None,
                   dataset: str | None, max_items: int = 400,
                   row_labels: Sequence[str] | None = None,
                   selection: dict | None = None) -> dict:
    """Normalise a getReal()-style numerical result to compact JSON."""
    real = read_real(feature)
    complex_result = is_complex(feature)
    units = read_units(feature)
    exprs = list(expressions) if expressions else read_expressions(feature)
    n_rows, n_cols = (real.shape + (0, 0))[:2] if real.size else (0, 0)
    if real.size and real.ndim == 2:
        n_rows, n_cols = real.shape
    else:
        n_rows, n_cols = 0, 0
    labels: list[str] = []
    if row_labels is not None:
        labels = [str(x) for x in row_labels][:max(n_rows, 0)]
    if not labels:
        if exprs and len(exprs) == n_rows:
            labels = [str(e) for e in exprs]
        elif n_rows:
            labels = [f"row{i + 1}" for i in range(n_rows)]
    payload: dict[str, Any] = {
        "eval_type": eval_type,
        "dataset": dataset,
        "expressions": exprs,
        "units": units,
        "complex": complex_result,
        "n_rows": n_rows,
        "n_solutions": n_cols,
        "rows": _cap_rows(real, max_items),
        "row_labels": labels,
    }
    if selection:
        payload["selection"] = selection
    if complex_result:
        payload["imag_rows"] = _cap_rows(read_imag(feature), max_items)
    if n_rows == 1 and n_cols == 1:
        payload["value"] = payload["rows"][0][0] if payload["rows"] else None
    elif n_rows == 1:
        payload["values"] = payload["rows"][0]
    if n_rows > max_items or n_cols > max_items:
        payload["truncated"] = True
    return payload


def field_payload(feature: Any, *, eval_type: str, expressions: Sequence[str] | None,
                  dataset: str | None, max_points: int = 200,
                  selection: dict | None = None) -> dict:
    """Normalise an ``Eval``/``Interp``/``Global`` getData() result."""
    try:
        data = to_py(feature.getData())
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not read field data (getData) from '{eval_type}': {exc}",
            hint="getData() is only available for the API-only features Eval, Interp and "
                 "Global. For integrals/averages/min/max use result_integrate, "
                 "result_average, result_minmax.",
            code="read_result_error",
        ) from exc
    units = read_units(feature)
    exprs = list(expressions) if expressions else read_expressions(feature)
    coords = _as_coords(feature)
    matrix = np.asarray(data, dtype=float) if data else np.empty((0, 0, 0))
    if matrix.ndim == 0:
        matrix = matrix.reshape(1, 1, 1)
    elif matrix.ndim == 1:
        matrix = matrix.reshape(1, 1, -1)
    elif matrix.ndim == 2:
        matrix = matrix.reshape(1, matrix.shape[0], matrix.shape[1])
    n_expr = matrix.shape[0] if matrix.ndim > 0 else 0
    n_sol = matrix.shape[1] if matrix.ndim > 1 else 0
    n_points = matrix.shape[2] if matrix.ndim > 2 else 0
    n_coords = n_points
    points: list[list[float]] = []
    if coords.size and coords.shape[1] == n_coords:
        for index in range(min(n_coords, max_points)):
            column = [float(coords[row, index]) for row in range(coords.shape[0])
                      if math.isfinite(float(coords[row, index]))]
            points.append(column)
    exprs_out: list[dict[str, Any]] = []
    truncated = n_points > max_points
    for ei in range(n_expr):
        unit = units[ei] if ei < len(units) else None
        expr_name = exprs[ei] if ei < len(exprs) else f"expr{ei + 1}"
        solutions = []
        for si in range(n_sol):
            values = matrix[ei, si, :]
            finite = values[np.isfinite(values)]
            solutions.append({
                "solnum": si + 1,
                "min": float(finite.min()) if finite.size else None,
                "max": float(finite.max()) if finite.size else None,
                "mean": float(finite.mean()) if finite.size else None,
                "values": [float(v) if math.isfinite(float(v)) else None
                           for v in values[:max_points]],
            })
        exprs_out.append({"expression": expr_name, "unit": unit,
                          "solutions": solutions})
    payload: dict[str, Any] = {
        "eval_type": eval_type,
        "dataset": dataset,
        "complex": is_complex(feature),
        "n_expressions": n_expr,
        "n_solutions": n_sol,
        "n_points": n_points,
        "coordinates": points,
        "expressions": exprs_out,
        "truncated": truncated,
    }
    if selection:
        payload["selection"] = selection
    return payload


def _as_coords(feature: Any) -> np.ndarray:
    try:
        coords = to_py(feature.getCoordinates())
    except Exception:
        return np.empty((0, 0), dtype=float)
    if not coords:
        return np.empty((0, 0), dtype=float)
    try:
        matrix = np.asarray(coords, dtype=float)
    except (TypeError, ValueError):
        return np.empty((0, 0), dtype=float)
    if matrix.ndim == 1:
        matrix = matrix.reshape(1, -1)
    return matrix


# ---------------------------------------------------------------------------
# Solutions / datasets
# ---------------------------------------------------------------------------

def dataset_solution_tag(model: Any, dataset_tag: str, depth: int = 0) -> str | None:
    """Resolve the solution tag a (possibly derived) dataset refers to."""
    if depth > 5:
        return None
    try:
        dataset = model.java.result().dataset(str(dataset_tag))
    except Exception:
        return None
    for prop in ("solution",):
        try:
            value = to_py(jget(dataset, prop))
        except Exception:
            continue
        if isinstance(value, str) and value not in ("", "none"):
            if value in tags(model.java.sol()):
                return value
    try:
        parent = to_py(jget(dataset, "data"))
    except Exception:
        parent = None
    if isinstance(parent, str) and parent not in ("", "none", "parent") and parent != dataset_tag:
        return dataset_solution_tag(model, parent, depth + 1)
    return None


def dataset_info(model: Any, dataset_tag: str) -> dict:
    """Describe one dataset: tag, label, COMSOL type, source and properties."""
    result = model.java.result()
    dataset = result.dataset(str(dataset_tag))
    info: dict[str, Any] = {
        "tag": jstr(dataset.tag()),
        "label": jstr(dataset.label()),
        "type": read_type(dataset),
        "solution": dataset_solution_tag(model, dataset_tag),
    }
    for prop in ("data", "geom", "comp", "frametype"):
        try:
            value = to_py(jget(dataset, prop))
        except Exception:
            continue
        if value not in (None, "", "none"):
            info[prop] = value
    return info


def solution_summary(model: Any, solution_tag: str) -> dict:
    """Return parameter/time values and level information of a solution object."""
    solution = model.java.sol(str(solution_tag))
    summary: dict[str, Any] = {"solution": str(solution_tag)}
    pvals: list[Any] = []
    try:
        pvals = to_py(solution.getPVals()) or []
        if not isinstance(pvals, list):
            pvals = [pvals]
    except Exception:
        pvals = []
    summary["n_solutions"] = len(pvals)
    summary["pvals"] = pvals
    for prop, getter in (("param_names", "getPNames"),):
        try:
            value = to_py(getattr(solution, getter)())
            summary[prop] = value if isinstance(value, list) else ([value] if value is not None else [])
        except Exception:
            summary[prop] = []
    levels: list[dict[str, Any]] = []
    try:
        info = solution.getSolutioninfo()
        count = int(info.getLevels())
        names = to_py(info.getLevelNames()) or []
        if not isinstance(names, list):
            names = [names]
        for index in range(1, count + 1):
            try:
                description = jstr(info.getLevelDescription(index))
            except Exception:
                description = ""
            levels.append({
                "name": names[index - 1] if index - 1 < len(names) else f"level{index}",
                "description": description,
            })
    except Exception:
        pass
    summary["levels"] = levels
    return summary


def has_solution(model: Any, solution_tag: str) -> bool:
    try:
        return str(solution_tag) in tags(model.java.sol())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Table reading
# ---------------------------------------------------------------------------

def table_payload(table: Any, *, max_rows: int = 100) -> dict:
    """Read a ``TableFeature`` as JSON (headers, real/imag data, row count)."""
    try:
        n_rows = int(table.getNRows())
    except Exception:
        n_rows = 0
    headers: list[str] = []
    try:
        headers = [jstr(h) for h in (table.getColumnHeaders() or [])]
    except Exception:
        try:
            headers = [jstr(h) for h in (to_py(table.getColumnHeaders()) or [])]
        except Exception:
            headers = []
    try:
        complex_table = bool(table.isComplex())
    except Exception:
        complex_table = False
    real = _as_matrix(table.getReal())
    payload: dict[str, Any] = {
        "tag": jstr(table.tag()),
        "label": jstr(table.label()),
        "n_rows": n_rows,
        "n_columns": int(real.shape[1]) if real.size and real.ndim == 2 else len(headers),
        "headers": headers,
        "complex": complex_table,
        "rows": _cap_rows(real, max_rows),
    }
    if complex_table:
        payload["imag_rows"] = _cap_rows(_as_matrix(table.getImag()), max_rows)
    if n_rows > max_rows:
        payload["truncated"] = True
    return payload


def table_tags(model: Any) -> list[str]:
    try:
        return tags(model.java.result().table())
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Data export file parsing
# ---------------------------------------------------------------------------

def parse_export_file(path: str | Path, *, preview_rows: int = 5) -> dict:
    """Parse a COMSOL text/CSV data export: units, columns, row count, preview."""
    file = Path(path)
    if not file.exists():
        raise ExportError(f"Export file was not written: {file}",
                          hint="Check the export feature properties (data, expr, filename) "
                               "and rerun; COMSOL reports errors in the export feature.")
    comments: list[str] = []
    data_lines: list[str] = []
    with file.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            stripped = line.strip("\r\n")
            if not stripped:
                continue
            if stripped.startswith("%"):
                comments.append(stripped)
            else:
                data_lines.append(stripped)
    columns: list[dict[str, Any]] = []
    for comment in reversed(comments):
        body = comment.lstrip("%").strip()
        if "," not in body:
            continue
        parts = [part.strip() for part in body.split(",")]
        if len(parts) < 2:
            continue
        parsed: list[dict[str, Any]] = []
        valid = True
        for part in parts:
            name, unit = part, None
            if part.endswith(")") and "(" in part:
                name, _, unit = part.rpartition("(")
                name = name.strip()
                unit = unit[:-1].strip() or None
            if not name:
                valid = False
                break
            parsed.append({"name": name, "unit": unit})
        if valid and parsed:
            columns = parsed
            break
    preview: list[list[Any]] = []
    for line in data_lines[:preview_rows]:
        fields = [field.strip() for field in line.split(",")]
        row: list[Any] = []
        for field in fields:
            try:
                row.append(float(field))
            except ValueError:
                row.append(field)
        preview.append(row)
    return {
        "path": str(file.resolve()),
        "size_bytes": file.stat().st_size,
        "n_rows": len(data_lines),
        "n_columns": len(columns) if columns else (len(preview[0]) if preview else 0),
        "columns": columns,
        "preview": preview,
    }


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

def bounding_box(model: Any) -> dict | None:
    """Bounding box of the model geometry (fallback for default sample points)."""
    try:
        components = tags(model.java.component())
        for component in components:
            geom_tags = tags(model.java.component(component).geom())
            for geom_tag in geom_tags:
                geom = model.java.component(component).geom(geom_tag)
                try:
                    box = geom.getBoundingBox()
                except Exception:
                    continue
                values = [float(box[i]) for i in range(6)]
                return {"xmin": values[0], "xmax": values[1], "ymin": values[2],
                        "ymax": values[3], "zmin": values[4], "zmax": values[5]}
    except Exception:
        return None
    return None


def center_point(model: Any) -> list[float]:
    """Return the geometric centre of the model (useful default probe point)."""
    box = bounding_box(model)
    if box is None:
        return [0.0, 0.0, 0.0]
    return [
        (box["xmin"] + box["xmax"]) / 2.0,
        (box["ymin"] + box["ymax"]) / 2.0,
        (box["zmin"] + box["zmax"]) / 2.0,
    ]


def cap(items: Sequence[Any], limit: int = 400) -> list[Any]:
    return list(items)[:limit]
