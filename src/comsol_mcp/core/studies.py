"""Study, solver-sequence, and solution helpers for the COMSOL MCP server.

COMSOL's client API splits solving work across three model-tree areas:

``model.study(tag)``
    High-level "Study" nodes.  A study contains *study steps* (Stationary,
    Transient, Eigenfrequency, Parametric, ...).  ``study.run()`` automatically
    generates an attached solver sequence (``model.sol``) on first use and runs
    it.  This is the recommended, robust path for every study type.

``model.sol(tag)``
    Low-level *solver sequences* ("Solver Configurations" in the GUI).
    ``study.createAutoSequences("all")`` creates one; alternatively a sequence
    can be built explicitly (StudyStep + Variables + solver feature + attach)
    and then executed with ``runAll()``.

``SolutionInfo``
    ``solver_sequence.getSolutioninfo()`` describes the stored solutions: loop
    levels (``t`` for time, ``k`` for a parameter sweep, ``lambda`` for
    eigenvalues), the stored solution numbers, and parameter values.

Everything here is plain-Python glue around the Java clientapi; the MCP tool
wrappers live in ``tools/study_tools.py``.  Helper functions never raise raw
Java exceptions to the caller: model-tree/property problems are converted to
the structured errors in :mod:`comsol_mcp.errors`.

Notes on COMSOL 6.4 capabilities discovered while testing:

* The textual solver log shown in the GUI is **not** exposed by the client API.
  ``Study.getLastComputationTime()`` / ``getLastComputationDate()`` plus
  ``SolverSequence.getWarningMessage()/getErrorMessage()`` and the solver
  problem nodes are the available machine-readable substitute.
* Solver configuration features can be created and edited, but COMSOL 6.4
  refuses to *remove* them ("cannot remove feature"); the server reports this
  as a documented limitation.
* ``Study.duplicate()`` / ``copy()`` are rejected with "unsupported operation"
  by the COMSOL 6.4 client API, so ``study_duplicate`` is best-effort only.
"""

from __future__ import annotations

import time
from datetime import datetime
from difflib import get_close_matches
from typing import Any, Iterable

from .. import catalog
from ..errors import ComsolMCPError, NodeNotFoundError, PropertyError, SolveError
from .jutil import (
    jget,
    jprops,
    jset,
    jstr,
    jsonify,
    label_of,
    tag_of,
    type_of,
)

#: Study-step properties that are worth showing by default (the full property
#: list of a study step has ~200 entries).
KEY_STEP_PROPERTIES: tuple[str, ...] = (
    "tlist", "tunit", "tstepping", "timemethod",
    "pname", "plist", "punit", "sweeptype", "useparam", "plistarr",
    "neigs", "shift", "eigmethod", "searchx",
    "plot", "solvertype", "stol", "initmethod", "useinitsol", "reuse",
    "activate",
)

#: Solver feature type that implements the solve for each study-step type.
SOLVER_FEATURE_FOR_STEP: dict[str, str] = {
    "Stationary": "Stationary",
    "StationarySolid": "Stationary",
    "StationaryFluid": "Stationary",
    "StationaryFreeSurface": "Stationary",
    "StationaryPlugflow": "Stationary",
    "Transient": "Time",
    "TransientSolid": "Time",
    "TransientFluid": "Time",
    "ExplicitDynamics": "Time",
    "Eigenfrequency": "Eigenvalue",
    "Eigenvalue": "Eigenvalue",
    "LinearBuckling": "Eigenvalue",
    "ModeAnalysis": "Eigenvalue",
    "BoundaryModeAnalysis": "Eigenvalue",
    "Frequency": "Stationary",
    "FrequencyAdaptive": "Stationary",
    "FrequencyDomainSourceSweep": "Stationary",
    "Wavelength": "Stationary",
}

#: Generic feature types that may be added to the solver tree root.
ROOT_SOLVER_FEATURES: tuple[str, ...] = (
    "StudyStep", "Variables", "Stationary", "Time", "Eigenvalue", "Parametric",
    "Batch", "Optimization", "Sensitivity",
)

#: Feature types that are useful inside a solver feature (linear solver etc.).
NESTED_SOLVER_FEATURES: tuple[str, ...] = (
    "FullyCoupled", "Segregated", "SegregatedStep", "Direct", "Iterative",
    "Multigrid", "SOR", "SORLine", "SCGS", "Jacobi", "IncompleteLU", "Vanka",
    "KrylovPreconditioner", "DirectPreconditioner", "AWE", "FFT",
    "StoreSolution", "CopySolution", "StopCondition", "ErrorEstimation",
    "HardwareAcceleration",
)

#: Known COMSOL 6.4 solver-configuration feature types (API reference section 9).
#: The shipped ``sol`` catalog only contains the top-level sequence types, so this
#: list is used as an additive fallback when validating feature types.
KNOWN_SOLVER_FEATURES: tuple[str, ...] = (
    "StudyStep", "Variables", "Stationary", "StationaryAttrib", "Time",
    "TimeAttrib", "Parametric", "TimeParametric", "Eigenvalue",
    "EigenvalueAttrib", "EigenvalueParam", "FullyCoupled", "Segregated",
    "SegregatedStep", "Direct", "Iterative", "Multigrid", "SOR", "SORLine",
    "SCGS", "Jacobi", "IncompleteLU", "Vanka", "KrylovPreconditioner",
    "DomainDecomposition", "DomainSolver", "DirectPreconditioner",
    "CoarseSolver", "PreSmoother", "PostSmoother", "StoreSolution",
    "CopySolution", "StopCondition", "ErrorEstimation", "Adaption",
    "AutoRemesh", "FFT", "Optimization", "Sensitivity", "Field", "State",
    "ControlField", "ControlState", "LowerLimit", "UpperLimit", "LumpedStep",
    "Plugflow", "AWE", "Modal", "ModalReduction", "HardwareAcceleration",
    "Assemble", "StateSpace", "TimeDiscrete", "For", "EndFor",
    "ProperOrthogonalDecomposition", "CombineSolution",
)

_STEP_TYPE_MAP: dict[str, str] | None = None
_SOLVER_FEATURE_TYPE_MAP: dict[str, str] | None = None


# ---------------------------------------------------------------------------
# Small conversion helpers
# ---------------------------------------------------------------------------

def _int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(str(value))
    except Exception:
        return default


def _ints(value: Any) -> list[int]:
    try:
        return [int(str(v)) for v in value]
    except Exception:
        return []


def _floats(value: Any) -> list[float]:
    try:
        return [float(str(v)) for v in value]
    except Exception:
        return []


def _strs(value: Any) -> list[str]:
    try:
        return [str(v) for v in value]
    except Exception:
        return []


def _bool(value: Any) -> bool:
    try:
        return bool(value)
    except Exception:
        return False


def _iso_date(ms: Any) -> str | None:
    """Convert a COMSOL epoch-millisecond date to an ISO-8601 local string."""
    value = _int(ms)
    if value is None or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value / 1000.0).isoformat(timespec="seconds")
    except Exception:
        return None


def _short(value: Any, limit: int = 800) -> str:
    text = str(value or "").strip()
    return text[:limit] + ("..." if len(text) > limit else "")


# ---------------------------------------------------------------------------
# Type catalogs / validation
# ---------------------------------------------------------------------------

def _study_step_map() -> dict[str, str]:
    global _STEP_TYPE_MAP
    if _STEP_TYPE_MAP is None:
        mapping: dict[str, str] = {}
        for item in catalog.study_features():
            name = str(item.get("type") or "")
            if not name:
                continue
            mapping[name.lower()] = name
            prefix = str(item.get("tag_prefix") or "")
            if prefix:
                mapping.setdefault(prefix.lower(), name)
        _STEP_TYPE_MAP = mapping
    return _STEP_TYPE_MAP


def _solver_feature_map() -> dict[str, str]:
    global _SOLVER_FEATURE_TYPE_MAP
    if _SOLVER_FEATURE_TYPE_MAP is None:
        mapping: dict[str, str] = {}
        for name in KNOWN_SOLVER_FEATURES:
            mapping.setdefault(str(name).lower(), str(name))
        # Add whatever the shipped catalog knows (it may include newer types).
        for name in catalog.solver_features():
            mapping.setdefault(str(name).lower(), str(name))
        _SOLVER_FEATURE_TYPE_MAP = mapping
    return _SOLVER_FEATURE_TYPE_MAP


def normalize_step_type(step_type: str) -> str:
    """Validate/normalise a study-step type (e.g. 'stationary' -> 'Stationary')."""
    key = (step_type or "").strip()
    mapping = _study_step_map()
    found = mapping.get(key.lower())
    if found:
        return found
    suggestions = get_close_matches(key.lower(), list(mapping), n=5, cutoff=0.4)
    raise ComsolMCPError(
        f"Unknown study step type '{step_type}'.",
        hint=("Use one of the COMSOL 6.4 study step types, e.g. Stationary, Transient, "
              "Eigenfrequency, Frequency, ModeAnalysis, Parametric, MaterialSweep, "
              "BatchSweep, Sensitivity, Optimization. "
              f"Suggestions: {suggestions or ['Stationary', 'Transient']}."),
        code="invalid_step_type",
        details={"available": sorted({v for v in mapping.values()}), "suggestions": suggestions},
    )


def normalize_solver_feature_type(feature_type: str) -> str:
    """Validate/normalise a solver feature type (e.g. 'fullycoupled' -> 'FullyCoupled')."""
    key = (feature_type or "").strip()
    mapping = _solver_feature_map()
    found = mapping.get(key.lower())
    if found:
        return found
    suggestions = get_close_matches(key.lower(), list(mapping), n=5, cutoff=0.4)
    raise ComsolMCPError(
        f"Unknown solver feature type '{feature_type}'.",
        hint=("Valid examples: StudyStep, Variables, Stationary, Time, Eigenvalue, "
              "FullyCoupled, Segregated, Direct, Iterative, Multigrid. "
              f"Suggestions: {suggestions or ['FullyCoupled', 'Direct']}."),
        code="invalid_solver_feature_type",
        details={"available": sorted(mapping.values()), "suggestions": suggestions},
    )


def step_tag_prefix(step_type: str) -> str:
    """Return COMSOL's default tag prefix for a study-step type (e.g. 'stat')."""
    for item in catalog.study_features():
        if item.get("type") == step_type and item.get("tag_prefix"):
            return str(item["tag_prefix"])
    return step_type.lower()[:4]


def solver_feature_catalog() -> list[str]:
    """All solver feature types known to the shipped COMSOL 6.4 catalog."""
    return sorted(_solver_feature_map().values())


# ---------------------------------------------------------------------------
# Generic container helpers
# ---------------------------------------------------------------------------

def _java(model):
    return model.java


def unique_tag(container, base: str) -> str:
    """Return a unique tag inside a COMSOL model-entity list."""
    base = (base or "tag").strip() or "tag"
    try:
        return str(container.uniquetag(base))
    except Exception:
        pass
    tags = set(_strs(container.tags()))
    candidate = base
    index = 1
    while candidate in tags:
        index += 1
        candidate = f"{base}{index}"
    return candidate


def tags(model, group: str) -> list[str]:
    """Return tags of a top-level model group ('studies', 'solutions', ...)."""
    java = _java(model)
    accessor = {
        "studies": lambda: java.study(),
        "solutions": lambda: java.sol(),
        "datasets": lambda: java.result().dataset(),
        "plots": lambda: java.result(),
        "numerical": lambda: java.result().numerical(),
        "tables": lambda: java.result().table(),
        "exports": lambda: java.result().export(),
    }.get(group)
    if accessor is None:
        raise ComsolMCPError(f"Unknown model group '{group}'.", code="unknown_group")
    try:
        return _strs(accessor().tags())
    except Exception as exc:
        raise ComsolMCPError(f"Could not list '{group}': {exc}", code="list_failed") from exc


# ---------------------------------------------------------------------------
# Studies / study steps
# ---------------------------------------------------------------------------

def study_tags(model) -> list[str]:
    return tags(model, "studies")


def get_study(model, study: str | None = None):
    """Resolve a study tag to its Java node, with an actionable error."""
    available = study_tags(model)
    if not available:
        raise ComsolMCPError(
            "The model has no studies.",
            hint="Create one with study_create / study_stationary / study_transient ...",
            code="no_studies",
        )
    if study is None:
        if len(available) == 1:
            study = available[0]
        else:
            raise ComsolMCPError(
                "Multiple studies exist; specify which one.",
                hint=f"Available studies: {available}. Use study_list to inspect them.",
                code="study_ambiguous",
                details={"available": available},
            )
    study = str(study)
    if study not in available:
        raise ComsolMCPError(
            f"Study '{study}' does not exist.",
            hint=f"Available studies: {available}. Use study_list to inspect them.",
            code="study_not_found",
            details={"available": available},
        )
    return model.java.study(study)


def create_study(model, tag: str | None = None, *, label: str | None = None,
                 base: str = "std") -> dict:
    """Create an empty Study node and return its tag/label."""
    java = model.java
    container = java.study()
    existing = _strs(container.tags())
    if tag:
        tag = str(tag)
        if tag in existing:
            raise ComsolMCPError(
                f"Study '{tag}' already exists.",
                hint=f"Available studies: {existing}. Pick another tag or use study_remove.",
                code="study_exists",
                details={"available": existing},
            )
    else:
        tag = unique_tag(container, base)
    try:
        std = container.create(tag)
    except Exception as exc:
        raise ComsolMCPError(f"Could not create study '{tag}': {_short(exc)}",
                            code="study_create_failed") from exc
    if label:
        try:
            std.label(str(label))
        except Exception:
            pass
    return {"tag": tag, "label": label_of(std), "type": "Study"}


def _step_tags(model, study_tag: str) -> list[str]:
    std = get_study(model, study_tag)
    try:
        return _strs(std.feature().tags())
    except Exception:
        return []


def get_step(model, study_tag: str, step: str | None = None):
    """Resolve a study-step tag (or the study itself when ``step`` is None)."""
    std = get_study(model, study_tag)
    if step is None:
        return std
    available = _step_tags(model, study_tag)
    step = str(step)
    if step not in available:
        raise NodeNotFoundError(
            f"studies/{study_tag}/{step}",
            hint=f"Study '{study_tag}' steps: {available}. Use study_steps to inspect them.",
        )
    return std.feature(step)


def _step_physics_map(model, step) -> dict[str, bool] | None:
    """Return {physics path: solve-for-enabled} for the step, when available."""
    try:
        paths: list[str] = []
        comps = model.java.component()
        for ctag in _strs(comps.tags()):
            comp = comps.get(ctag)
            phys = comp.physics()
            for ptag in _strs(phys.tags()):
                paths.append(f"/physics/{ptag}")
    except Exception:
        return None
    if not paths:
        return None
    result: dict[str, bool] = {}
    for path in paths:
        try:
            result[path] = _bool(step.solveFor(path))
        except Exception:
            continue
    return result or None


def step_info(model, study_tag: str, step_tag: str, *,
              include_all_properties: bool = False,
              property_names: Iterable[str] | None = None) -> dict:
    """Describe one study step: type, active state, key properties, solve-for map."""
    step = get_step(model, study_tag, step_tag)
    data: dict[str, Any] = {
        "tag": step_tag,
        "label": label_of(step),
        "type": type_of(step) or jstr(step.getType()),
        "active": True,
    }
    try:
        data["active"] = _bool(step.isActive())
    except Exception:
        pass
    physics = _step_physics_map(model, step)
    if physics is not None:
        data["solve_for"] = physics
    props = _read_properties(step, include_all_properties=include_all_properties,
                             property_names=property_names)
    if props:
        data["properties"] = props
    return data


def _read_properties(node, *, include_all_properties: bool = False,
                     property_names: Iterable[str] | None = None) -> dict:
    """Read selected or all properties of a node, skipping unreadable ones."""
    if include_all_properties:
        return jprops(node)
    try:
        available = {str(p) for p in node.properties()}
    except Exception:
        available = set()
    names = list(property_names) if property_names is not None else list(KEY_STEP_PROPERTIES)
    out: dict[str, Any] = {}
    for name in names:
        if available and name not in available:
            continue
        try:
            out[name] = jsonify(jget(node, name))
        except Exception:
            continue
    return out


def list_steps(model, study_tag: str, *, include_all_properties: bool = False,
               property_names: Iterable[str] | None = None) -> list[dict]:
    """List the steps of a study (bounded to 500 entries)."""
    return [
        step_info(model, study_tag, step_tag,
                  include_all_properties=include_all_properties,
                  property_names=property_names)
        for step_tag in _step_tags(model, study_tag)[:500]
    ]


def set_node_properties(node, properties: dict[str, Any], *, path: str = "",
                        kind: str = "node") -> dict[str, Any]:
    """Set COMSOL properties with validation and actionable errors."""
    if not isinstance(properties, dict):
        raise ComsolMCPError("`properties` must be a mapping of name -> value.",
                            code="invalid_argument")
    available: list[str] = []
    try:
        available = sorted({str(p) for p in node.properties()})
    except Exception:
        pass
    unknown = [name for name in properties if available and name not in available]
    if unknown:
        suggestions = {}
        for name in unknown:
            suggestions[name] = get_close_matches(name, available, n=5, cutoff=0.4)
        raise PropertyError(
            f"Unknown {kind} property/properties {unknown}" + (f" on '{path}'" if path else "") + ".",
            path=path,
            available=available,
        )
    applied: dict[str, Any] = {}
    for name, value in properties.items():
        try:
            jset(node, name, value)
            applied[name] = jsonify(value)
        except Exception as exc:
            suggestions = get_close_matches(str(name), available, n=5, cutoff=0.4)
            raise PropertyError(
                f"Could not set property '{name}' on '{path or kind}': {_short(exc)}",
                path=path,
                available=suggestions or available,
            ) from exc
    return applied


def set_step_properties(model, study_tag: str, step_tag: str,
                        properties: dict[str, Any]) -> dict:
    step = get_step(model, study_tag, step_tag)
    applied = set_node_properties(step, properties, path=f"studies/{study_tag}/{step_tag}",
                                  kind="study step")
    return {"study": study_tag, "step": step_tag, "applied": applied}


def add_step(model, study_tag: str, step_type: str, *,
             tag: str | None = None, label: str | None = None,
             properties: dict[str, Any] | None = None) -> dict:
    """Create one study step of ``step_type`` inside an existing study."""
    std = get_study(model, study_tag)
    canonical = normalize_step_type(step_type)
    container = std.feature()
    if tag:
        tag = str(tag)
        if tag in _strs(container.tags()):
            raise ComsolMCPError(
                f"Study step tag '{tag}' already exists in study '{study_tag}'.",
                hint=f"Existing steps: {_strs(container.tags())}.",
                code="step_exists",
            )
    else:
        tag = unique_tag(container, step_tag_prefix(canonical))
    try:
        step = container.create(tag, canonical)
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not create study step type '{canonical}' in study '{study_tag}': {_short(exc)}",
            hint="Check catalog_study_features for valid study step types.",
            code="step_create_failed",
        ) from exc
    if label:
        try:
            step.label(str(label))
        except Exception:
            pass
    applied = {}
    if properties:
        applied = set_node_properties(step, properties,
                                      path=f"studies/{study_tag}/{tag}", kind="study step")
    info = step_info(model, study_tag, tag)
    info["applied_properties"] = applied
    return info


def _coerce_value_list(value: Any) -> list[str]:
    """Normalise a sweep value list ('1,2,3' / 'range(0,1,10)' / ['1','2'])."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("range(") or " " in text:
        return [text]
    if "," in text and not text.startswith("range("):
        return [part.strip() for part in text.split(",") if part.strip()]
    return [text]


def add_sweep(model, study_tag: str, sweep_type: str = "Parametric", *,
              pname: str | list[str] | None = None,
              plist: Any = None,
              punit: str | list[str] | None = None,
              properties: dict[str, Any] | None = None,
              tag: str | None = None,
              add_solver_step: bool = True,
              solver_step_type: str = "Stationary",
              solver_step_properties: dict[str, Any] | None = None) -> dict:
    """Add a sweep step (Parametric/MaterialSweep/BatchSweep/Sensitivity/...)."""
    std = get_study(model, study_tag)
    canonical = normalize_step_type(sweep_type)
    container = std.feature()
    existing = _strs(container.tags())
    if tag:
        tag = str(tag)
        if tag in existing:
            raise ComsolMCPError(
                f"Study step tag '{tag}' already exists in study '{study_tag}'.",
                hint=f"Existing steps: {existing}.",
                code="step_exists",
            )
    else:
        tag = unique_tag(container, step_tag_prefix(canonical))
    try:
        sweep = container.create(tag, canonical)
    except Exception as exc:
        text = _short(exc)
        hint = "Some study steps require additional COMSOL modules/products."
        if "lice" in text.lower() or "产品" in text or "许可证" in text:
            hint = ("A COMSOL module license for this study type is not available "
                    "(session_status lists licensed products).")
        raise ComsolMCPError(
            f"Could not create sweep step '{canonical}': {text}", hint=hint,
            code="step_create_failed",
        ) from exc

    # Assemble the standard sweep properties, but only set those the step offers.
    wanted: dict[str, Any] = {}
    if pname is not None:
        wanted["pname"] = [pname] if isinstance(pname, str) else [str(p) for p in pname]
    values = _coerce_value_list(plist)
    try:
        available = {str(p) for p in sweep.properties()}
    except Exception:
        available = set()
    if values:
        if "plist" in available:
            wanted["plist"] = values
        elif "plistarr" in available:
            wanted["plistarr"] = values
    if punit is not None:
        units = [punit] if isinstance(punit, str) else [str(u) for u in punit]
        if "punit" in available:
            wanted["punit"] = units
    ignored = []
    if properties:
        wanted.update({str(k): v for k, v in properties.items()})
    if available:
        ignored = [name for name in wanted if name not in available]
        wanted = {name: value for name, value in wanted.items() if name in available}
    applied = set_node_properties(sweep, wanted, path=f"studies/{study_tag}/{tag}",
                                  kind="sweep step") if wanted else {}

    solver_step = None
    if add_solver_step:
        remaining = [t for t in _strs(container.tags()) if t != tag]
        if not remaining:
            canonical_solver = normalize_step_type(solver_step_type)
            solver_tag = unique_tag(container, step_tag_prefix(canonical_solver))
            try:
                solver_step_node = container.create(solver_tag, canonical_solver)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Sweep step '{tag}' was created but the following solver step "
                    f"'{canonical_solver}' failed: {_short(exc)}",
                    code="step_create_failed",
                ) from exc
            if solver_step_properties:
                set_node_properties(solver_step_node, solver_step_properties,
                                    path=f"studies/{study_tag}/{solver_tag}",
                                    kind="study step")
            solver_step = solver_tag
    result = {
        "study": study_tag,
        "step": tag,
        "type": canonical,
        "applied_properties": applied,
        "ignored_properties": ignored,
        "solver_step": solver_step,
        "steps": _step_tags(model, study_tag),
    }
    return result


# ---------------------------------------------------------------------------
# Study options / run
# ---------------------------------------------------------------------------

_STUDY_OPTIONS = {
    "gen_plots": ("setGenPlots", "isGenPlots"),
    "gen_conv": ("setGenConv", "isGenConv"),
    "store_solution": ("setStoreSolution", "isStoreSolution"),
    "store_complete_history": ("setStoreCompleteHistory", "isStoreCompleteHistory"),
    "gen_intermediate_plots": ("setGenIntermediatePlots", "isGenIntermediatePlots"),
    "plot_undefined_values": ("setPlotUndefVals", "isPlotUndefVals"),
}


def set_study_options(model, study_tag: str, **options: bool | None) -> dict:
    """Set study-level output options; returns the resulting flag values."""
    std = get_study(model, study_tag)
    applied: dict[str, Any] = {}
    for key, value in options.items():
        if value is None:
            continue
        spec = _STUDY_OPTIONS.get(key)
        if spec is None:
            raise ComsolMCPError(
                f"Unknown study option '{key}'.",
                hint=f"Valid options: {sorted(_STUDY_OPTIONS)}.",
                code="invalid_option",
            )
        setter, _getter = spec
        try:
            getattr(std, setter)(bool(value))
            applied[key] = bool(value)
        except Exception as exc:
            raise ComsolMCPError(f"Could not set study option '{key}': {_short(exc)}",
                                code="option_failed") from exc
    return {"study": study_tag, "applied": applied, "options": study_options(model, std)}


def study_options(model, std=None) -> dict[str, bool]:
    std = std if std is not None else get_study(model)
    out: dict[str, bool] = {}
    for key, (_setter, getter) in _STUDY_OPTIONS.items():
        try:
            out[key] = _bool(getattr(std, getter)())
        except Exception:
            continue
    return out


def _last_computation(model, std) -> dict[str, Any]:
    data: dict[str, Any] = {
        "last_computation_time_ms": None,
        "last_computation_time": None,
        "last_computation_date": None,
        "last_computation_version": None,
    }
    ms = None
    try:
        ms = _int(std.getLastComputationTime())
    except Exception:
        pass
    if ms is not None and ms >= 0:
        data["last_computation_time_ms"] = ms
        try:
            data["last_computation_time"] = str(std.getLastComputationTime("h:min:s"))
        except Exception:
            pass
        try:
            data["last_computation_date"] = _iso_date(std.getLastComputationDate())
        except Exception:
            pass
        try:
            data["last_computation_version"] = jstr(std.getLastComputationVersion())
        except Exception:
            pass
    return data


def solver_sequences_of_study(model, study_tag: str) -> list[str]:
    """Solver sequence tags attached to a study."""
    std = get_study(model, study_tag)
    result: list[str] = []
    for kind in ("All", "SolverSequence", "Parametric", "Stored", "ParametricStore"):
        try:
            for tag in _strs(std.getSolverSequences(kind)):
                if tag and tag not in result:
                    result.append(tag)
        except Exception:
            continue
    # Fall back to scanning sequences that report this study attachment.
    try:
        for tag in tags(model, "solutions"):
            try:
                attached = jstr(model.java.sol(tag).study())
            except Exception:
                continue
            if attached == study_tag and tag not in result:
                result.append(tag)
    except Exception:
        pass
    return result


def study_info(model, study_tag: str | None = None, *,
               include_steps: bool = True,
               include_all_step_properties: bool = False) -> dict:
    """Describe one study: steps, options, attached solver sequences, timings."""
    std = get_study(model, study_tag)
    tag = str(study_tag) if study_tag is not None else jstr(std.tag())
    data: dict[str, Any] = {
        "tag": tag,
        "label": label_of(std),
        "type": "Study",
        "options": study_options(model, std),
        "step_count": len(_step_tags(model, tag)),
        "solution_tags": solver_sequences_of_study(model, tag),
        **_last_computation(model, std),
    }
    if include_steps:
        data["steps"] = list_steps(model, tag,
                                   include_all_properties=include_all_step_properties)
    return data


def study_list(model) -> list[dict]:
    """Compact description of every study in the model."""
    out: list[dict] = []
    for tag in study_tags(model)[:500]:
        try:
            info = study_info(model, tag, include_steps=False)
        except Exception:
            info = {"tag": tag, "error": "unreadable"}
        std = model.java.study(tag)
        try:
            info["steps"] = [
                {"tag": step_tag, "type": type_of(std.feature(step_tag)),
                 "label": label_of(std.feature(step_tag))}
                for step_tag in _strs(std.feature().tags())[:50]
            ]
        except Exception:
            info["steps"] = []
        out.append(info)
    return out


def _snapshot_tags(model) -> dict[str, list[str]]:
    return {
        "solutions": tags(model, "solutions"),
        "datasets": tags(model, "datasets"),
        "plots": tags(model, "plots"),
    }


def _enable_plot_generation(model, study_tag: str) -> int:
    """Turn on "Plot" for every step that has the property; returns steps changed."""
    std = get_study(model, study_tag)
    try:
        std.setGenPlots(True)
    except Exception:
        pass
    changed = 0
    for step_tag in _step_tags(model, study_tag):
        step = std.feature(step_tag)
        try:
            available = {str(p) for p in step.properties()}
        except Exception:
            continue
        if "plot" in available:
            try:
                jset(step, "plot", "on")
                changed += 1
            except Exception:
                continue
    return changed


def _solver_message_block(model, sequence_tag: str) -> dict[str, Any]:
    try:
        sol = model.java.sol(sequence_tag)
    except Exception:
        return {"tag": sequence_tag, "error": "unreadable"}
    data: dict[str, Any] = {"tag": sequence_tag}
    for key, method in (
        ("warning", "getWarningMessage"),
        ("error", "getErrorMessage"),
        ("information", "getInformationMessage"),
    ):
        try:
            data[key] = jstr(getattr(sol, method)()) or None
        except Exception:
            data[key] = None
    try:
        data["type"] = jstr(sol.getType())
    except Exception:
        data["type"] = None
    try:
        data["sequence_type"] = jstr(sol.getSequenceType())
    except Exception:
        data["sequence_type"] = None
    try:
        data["size"] = _ints(sol.getSize())
    except Exception:
        data["size"] = None
    try:
        data["empty"] = _bool(sol.isEmpty())
    except Exception:
        data["empty"] = None
    return data


def _diagnose_solve_failure(model, study_tag: str, exc: BaseException) -> SolveError:
    problems: list[str] = []
    try:
        problems = [str(p) for p in model.problems()]
    except Exception:
        pass
    sequence_messages: list[dict] = []
    try:
        for seq in solver_sequences_of_study(model, study_tag):
            block = _solver_message_block(model, seq)
            if block.get("warning") or block.get("error"):
                sequence_messages.append(block)
    except Exception:
        pass
    error = SolveError(
        f"Study '{study_tag}' failed to solve: {_short(exc, 900)}",
        hint=("Check model problems (model_problems), physics settings and the mesh. "
              "Call study_log for timing/solver messages. Removing a solve failure "
              "sometimes requires fixing the physics selection or mesh quality."),
    )
    error.details = {"model_problems": problems, "solver_messages": sequence_messages}
    return error


def run_study(model, study_tag: str | None = None, *,
              generate_plots: bool = False,
              run_no_gen: bool = False) -> dict:
    """Run a study synchronously and return timings, solutions, messages, plots.

    ``generate_plots=True`` switches on the "Plot" check box of every study step
    (default plots are otherwise *not* created by the client API) and sets the
    study's "Generate default plots" option.
    """
    std = get_study(model, study_tag)
    tag = str(study_tag) if study_tag is not None else jstr(std.tag())
    steps = [
        {"tag": step_tag, "type": type_of(std.feature(step_tag))}
        for step_tag in _step_tags(model, tag)
    ]
    before = _snapshot_tags(model)
    plots_enabled = 0
    if generate_plots:
        plots_enabled = _enable_plot_generation(model, tag)
    t0 = time.perf_counter()
    try:
        if run_no_gen:
            std.runNoGen()
        else:
            std.run()
    except BaseException as exc:  # noqa: BLE001 - re-raised as structured error
        raise _diagnose_solve_failure(model, tag, exc) from exc
    elapsed = round(time.perf_counter() - t0, 3)

    after = _snapshot_tags(model)
    new_solutions = [t for t in after["solutions"] if t not in before["solutions"]]
    new_datasets = [t for t in after["datasets"] if t not in before["datasets"]]
    new_plots = [t for t in after["plots"] if t not in before["plots"]]
    attached = solver_sequences_of_study(model, tag)
    solution_tags = attached or new_solutions or after["solutions"]

    solution_blocks = [_solver_message_block(model, seq) for seq in solution_tags]
    warnings = [b["warning"] for b in solution_blocks if b.get("warning")]
    errors = [b["error"] for b in solution_blocks if b.get("error")]

    result: dict[str, Any] = {
        "study": tag,
        "model": model.name(),
        "steps": steps,
        "run_mode": "runNoGen" if run_no_gen else "run",
        "elapsed_s": elapsed,
        "generate_plots": bool(generate_plots),
        "steps_with_plots_enabled": plots_enabled,
        "solution_tags": solution_tags,
        "new_solution_tags": new_solutions,
        "datasets": after["datasets"],
        "new_datasets": new_datasets,
        "plots": after["plots"],
        "new_plots": new_plots,
        "solutions": solution_blocks,
        "warnings": warnings,
        "errors": errors,
        **_last_computation(model, std),
    }
    return result


# ---------------------------------------------------------------------------
# Solver sequences / features
# ---------------------------------------------------------------------------

def solver_sequence_tags(model) -> list[str]:
    return tags(model, "solutions")


def get_sequence(model, sequence: str):
    available = solver_sequence_tags(model)
    if not available:
        raise ComsolMCPError(
            "The model has no solver sequences (solutions).",
            hint="Run a study (study_solve) or create one with solver_sequence_create.",
            code="no_solutions",
        )
    if sequence is None:
        if len(available) == 1:
            sequence = available[0]
        else:
            raise ComsolMCPError(
                "Multiple solver sequences exist; specify which one.",
                hint=f"Available: {available}. Use solver_sequence_list.",
                code="solution_ambiguous",
                details={"available": available},
            )
    sequence = str(sequence)
    if sequence not in available:
        raise ComsolMCPError(
            f"Solver sequence '{sequence}' does not exist.",
            hint=f"Available solver sequences: {available}.",
            code="solution_not_found",
            details={"available": available},
        )
    return model.java.sol(sequence)


def _solutioninfo_block(sol) -> dict[str, Any]:
    info: dict[str, Any] = {
        "valid": None, "levels": None, "max_levels": None,
        "level_names": [], "solution_numbers": [], "outer_solution_numbers": [],
        "parameter_values": [], "parameter_names": [],
    }
    try:
        sinfo = sol.getSolutioninfo()
    except Exception:
        return info
    try:
        info["valid"] = _bool(sinfo.isValid())
    except Exception:
        pass
    try:
        info["levels"] = _int(sinfo.getLevels())
        info["max_levels"] = _int(sinfo.getMaxLevels())
    except Exception:
        pass
    try:
        info["level_names"] = _strs(sinfo.getLevelNames())
    except Exception:
        pass
    try:
        info["solution_numbers"] = _ints(sinfo.getSolnum(1, True))
    except Exception:
        pass
    try:
        info["outer_solution_numbers"] = _ints(sinfo.getOuterSolnum())
    except Exception:
        pass
    try:
        info["parameter_names"] = _strs(sol.getPNames())
    except Exception:
        pass
    try:
        info["parameter_values"] = _floats(sol.getPVals())
    except Exception:
        pass
    return info


def _walk_solver_features(container, prefix: str, depth: int,
                          out: list[dict], max_features: int) -> None:
    if len(out) >= max_features:
        return
    try:
        child_tags = _strs(container.tags())
    except Exception:
        return
    for child_tag in child_tags:
        if len(out) >= max_features:
            return
        try:
            feat = container.get(child_tag)
        except Exception:
            continue
        path = f"{prefix}/{child_tag}".lstrip("/")
        item: dict[str, Any] = {
            "path": path,
            "tag": child_tag,
            "type": type_of(feat),
            "label": label_of(feat),
        }
        for flag in ("hasWarning", "hasError", "hasInformation", "hasProblem"):
            try:
                item[flag[3:].lower()] = _bool(getattr(feat, flag)())
            except Exception:
                continue
        out.append(item)
        if depth > 0 and hasattr(feat, "feature"):
            try:
                sub = feat.feature()
            except Exception:
                continue
            _walk_solver_features(sub, path, depth - 1, out, max_features)


def list_solver_features(model, sequence: str, *, parent: str | None = None,
                         depth: int = 2, max_features: int = 200) -> list[dict]:
    """List the solver-configuration feature tree of a solver sequence."""
    sol = get_sequence(model, sequence)
    container = _resolve_feature_parent(sol, parent)
    out: list[dict] = []
    try:
        top = container.feature()
    except Exception as exc:
        raise ComsolMCPError(
            f"Solver feature parent '{parent}' has no child feature list.",
            code="invalid_parent",
        ) from exc
    _walk_solver_features(top, parent or "", max(0, int(depth)), out, max_features)
    return out


def _resolve_feature_parent(sol, parent_path: str | None):
    """Resolve a '/'-separated solver feature path; None -> the sequence itself."""
    if not parent_path:
        return sol
    node = sol
    parts = [part for part in str(parent_path).replace(".", "/").split("/") if part]
    for part in parts:
        try:
            node = node.feature(part)
        except Exception as exc:
            available = _feature_paths(node)
            raise NodeNotFoundError(
                f"/{parent_path}",
                hint=f"Solver feature '{part}' not found. Available here: {available}.",
            ) from exc
    return node


def _feature_paths(container, max_items: int = 40) -> list[str]:
    try:
        return _strs(container.feature().tags())[:max_items]
    except Exception:
        return []


def solver_feature_paths(model, sequence: str, *, depth: int = 3) -> list[str]:
    return [item["path"] for item in list_solver_features(model, sequence, depth=depth)]


def sequence_info(model, sequence: str, *, include_features: bool = True,
                  feature_depth: int = 2, max_features: int = 200) -> dict:
    """Describe a solver sequence: type, attachment, size, features, messages."""
    sol = get_sequence(model, sequence)
    data: dict[str, Any] = {
        "tag": str(sequence),
        "label": label_of(sol),
        "type": None,
        "sequence_type": None,
        "attached": None,
        "study": None,
        "empty": None,
        "size": None,
        "dofs": None,
        "n_solutions": None,
        "solutioninfo": None,
        "warnings": [],
        "errors": [],
    }
    try:
        data["type"] = jstr(sol.getType())
    except Exception:
        pass
    try:
        data["sequence_type"] = jstr(sol.getSequenceType())
    except Exception:
        pass
    try:
        data["attached"] = _bool(sol.isAttached())
    except Exception:
        pass
    try:
        data["study"] = jstr(sol.study()) or None
    except Exception:
        pass
    try:
        data["empty"] = _bool(sol.isEmpty())
    except Exception:
        pass
    try:
        size = _ints(sol.getSize())
        data["size"] = size
        if size:
            data["dofs"] = size[0]
            data["n_solutions"] = size[1] if len(size) > 1 else None
    except Exception:
        pass
    block = _solver_message_block(model, sequence)
    data["warnings"] = [block["warning"]] if block.get("warning") else []
    data["errors"] = [block["error"]] if block.get("error") else []
    if block.get("information"):
        data["information"] = block["information"]
    try:
        data["solutioninfo"] = _solutioninfo_block(sol)
    except Exception:
        pass
    if include_features:
        try:
            data["features"] = list_solver_features(
                model, sequence, depth=feature_depth,
                max_features=max_features)
        except Exception:
            data["features"] = []
    return data


def create_sequence(model, study_tag: str, *, mode: str = "auto",
                    tag: str | None = None,
                    sequence_type: str = "all",
                    solver_feature_types: Iterable[str] | None = None,
                    attach: bool = True) -> dict:
    """Create a solver sequence for a study.

    ``mode="auto"`` delegates to ``Study.createAutoSequences(type)`` (default
    solver settings; the recommended path).  ``mode="manual"`` builds an
    explicit sequence: StudyStep + Variables + solver feature (mapped from the
    study-step type) and attaches it to the study.
    """
    std = get_study(model, study_tag)
    study_tag = jstr(std.tag())
    mode_l = (mode or "auto").strip().lower()
    existing = solver_sequence_tags(model)
    if mode_l in ("auto", "createautosequences", "automatic"):
        kind = (sequence_type or "all").strip().lower()
        if kind not in ("all", "sol", "jobs"):
            raise ComsolMCPError(
                f"Invalid auto-sequence kind '{sequence_type}'.",
                hint="Use 'all', 'sol' or 'jobs'.",
                code="invalid_argument",
            )
        try:
            std.createAutoSequences(kind)
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not create auto solver sequences for study '{study_tag}': {_short(exc)}",
                hint="Check that the study has at least one step and the physics selections are valid.",
                code="sequence_create_failed",
            ) from exc
        new_tags = [t for t in solver_sequence_tags(model) if t not in existing]
        result = {
            "mode": "auto",
            "study": study_tag,
            "created": new_tags,
            "sequences": [sequence_info(model, t, include_features=True) for t in new_tags],
        }
        if not new_tags:
            result["note"] = ("No new sequence was created; COMSOL keeps an existing "
                              "attached/edited solver sequence. Use sequence_type='all' "
                              "or remove the old sequence first.")
        return result

    # ---- manual sequence construction ----
    container = model.java.sol()
    if tag:
        tag = str(tag)
        if tag in existing:
            raise ComsolMCPError(
                f"Solver sequence '{tag}' already exists.",
                hint=f"Existing sequences: {existing}.",
                code="solution_exists",
            )
    else:
        tag = unique_tag(container, "sol")
    try:
        sol = container.create(tag)
    except Exception as exc:
        raise ComsolMCPError(f"Could not create solver sequence '{tag}': {_short(exc)}",
                            code="sequence_create_failed") from exc
    try:
        sol.study(study_tag)
    except Exception:
        pass
    feature_tags: list[str] = []
    step_tags = _step_tags(model, study_tag)
    if not step_tags:
        raise ComsolMCPError(
            f"Study '{study_tag}' has no study steps.",
            hint="Add a step with study_add_step first.",
            code="no_steps",
        )
    for step_tag in step_tags[:20]:
        step_type = type_of(std.feature(step_tag))
        st_tag = unique_tag(sol.feature(), "st")
        try:
            st = sol.feature().create(st_tag, "StudyStep")
            jset(st, "study", study_tag)
            jset(st, "studystep", step_tag)
            feature_tags.append(f"{st_tag} (StudyStep for {step_tag})")
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not create StudyStep solver feature for step '{step_tag}': {_short(exc)}",
                code="sequence_create_failed",
            ) from exc
        var_tag = unique_tag(sol.feature(), "v")
        try:
            sol.feature().create(var_tag, "Variables")
            feature_tags.append(var_tag)
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not create Variables solver feature: {_short(exc)}",
                code="sequence_create_failed",
            ) from exc
        solver_type = SOLVER_FEATURE_FOR_STEP.get(step_type)
        if solver_type is None:
            solver_type = "Stationary"
        canonical = normalize_solver_feature_type(solver_type)
        solver_tag = unique_tag(sol.feature(), canonical.lower()[:3])
        try:
            sol.feature().create(solver_tag, canonical)
            feature_tags.append(f"{solver_tag} ({canonical})")
            if solver_feature_types:
                for extra in solver_feature_types:
                    extra_type = normalize_solver_feature_type(extra)
                    extra_tag = unique_tag(sol.feature(), extra_type.lower()[:3])
                    sol.feature(solver_tag).feature().create(extra_tag, extra_type)
                    feature_tags.append(f"{solver_tag}/{extra_tag} ({extra_type})")
        except Exception as exc:
            raise ComsolMCPError(
                f"Could not create solver feature '{canonical}': {_short(exc)}",
                code="sequence_create_failed",
            ) from exc
    if attach:
        try:
            sol.attach(study_tag)
        except Exception as exc:
            raise ComsolMCPError(
                f"Solver sequence '{tag}' was built but could not be attached to "
                f"study '{study_tag}': {_short(exc)}",
                code="sequence_attach_failed",
            ) from exc
    return {
        "mode": "manual",
        "study": study_tag,
        "created": [tag],
        "features_created": feature_tags,
        "attached": bool(attach),
        "sequence": sequence_info(model, tag, include_features=True),
    }


def add_solver_feature(model, sequence: str, feature_type: str, *,
                       tag: str | None = None, parent: str | None = None,
                       properties: dict[str, Any] | None = None) -> dict:
    """Create a solver-configuration feature under a sequence (or feature path)."""
    sol = get_sequence(model, sequence)
    canonical = normalize_solver_feature_type(feature_type)
    parent_node = _resolve_feature_parent(sol, parent)
    try:
        container = parent_node.feature()
    except Exception as exc:
        raise ComsolMCPError(
            f"Solver node '{parent or sequence}' does not accept child features.",
            hint="Point at the sequence root or at a solver feature such as 's1'.",
            code="invalid_parent",
        ) from exc
    if tag:
        tag = str(tag)
        try:
            parent_tags = _strs(container.tags())
        except Exception:
            parent_tags = []
        if tag in parent_tags:
            raise ComsolMCPError(
                f"Solver feature tag '{tag}' already exists under "
                f"'{parent or sequence}'.",
                hint=f"Existing features: {parent_tags}.",
                code="feature_exists",
            )
    else:
        tag = unique_tag(container, canonical.lower()[:3])
    try:
        feat = container.create(tag, canonical)
    except Exception as exc:
        hint = ("FullyCoupled/Segregated/Direct/Iterative are only valid inside a "
                "solver feature such as 's1'. Use parent='s1'.")
        raise ComsolMCPError(
            f"Could not create solver feature '{canonical}' under "
            f"'{parent or sequence}': {_short(exc)}",
            hint=hint, code="feature_create_failed",
        ) from exc
    applied: dict[str, Any] = {}
    if properties:
        applied = set_node_properties(feat, properties,
                                      path=f"sol/{sequence}/{parent or ''}/{tag}".replace("//", "/"),
                                      kind="solver feature")
    return {
        "sequence": sequence,
        "parent": parent,
        "tag": tag,
        "type": canonical,
        "path": f"{parent}/{tag}" if parent else tag,
        "applied_properties": applied,
    }


def get_solver_feature(model, sequence: str, feature: str):
    """Resolve a solver feature path (``'s1/d2'``) to its Java node."""
    sol = get_sequence(model, sequence)
    node = _resolve_feature_parent(sol, feature)
    if node is sol:
        raise ComsolMCPError(
            "Specify a solver feature (e.g. 's1' or 's1/d2'), not the sequence root.",
            code="invalid_argument",
        )
    return node


def solver_feature_info(model, sequence: str, feature: str, *,
                        include_properties: bool = True) -> dict:
    node = get_solver_feature(model, sequence, feature)
    data: dict[str, Any] = {
        "sequence": sequence,
        "path": feature,
        "tag": tag_of(node),
        "type": type_of(node),
        "label": label_of(node),
    }
    for flag in ("hasWarning", "hasError", "hasInformation", "hasProblem"):
        try:
            data[flag[3:].lower()] = _bool(getattr(node, flag)())
        except Exception:
            continue
    if include_properties:
        data["properties"] = jprops(node)
    return data


def set_solver_feature_properties(model, sequence: str, feature: str,
                                  properties: dict[str, Any]) -> dict:
    node = get_solver_feature(model, sequence, feature)
    applied = set_node_properties(node, properties,
                                  path=f"sol/{sequence}/{feature}", kind="solver feature")
    return {"sequence": sequence, "feature": feature, "applied": applied}


def remove_solver_feature(model, sequence: str, feature: str) -> dict:
    """Remove a solver-configuration feature (documented COMSOL 6.4 limitation)."""
    sol = get_sequence(model, sequence)
    node = get_solver_feature(model, sequence, feature)
    parent_path = str(feature).rsplit("/", 1)[0] if "/" in str(feature) else ""
    parent_node = _resolve_feature_parent(sol, parent_path or None)
    tag = tag_of(node)
    try:
        parent_node.feature().remove(tag)
    except Exception as exc:
        raise ComsolMCPError(
            f"COMSOL 6.4 refused to remove solver feature '{feature}' "
            f"from sequence '{sequence}': {_short(exc)}",
            hint=("The COMSOL client API does not allow deleting solver-configuration "
                  "features in this version. Add new features instead, or delete and "
                  "recreate the whole solver sequence (solver_sequence_remove + "
                  "solver_sequence_create)."),
            code="not_supported",
        ) from exc
    return {"sequence": sequence, "removed": feature}


def run_sequence(model, sequence: str | None = None, *, mode: str = "all",
                 from_feature: str | None = None,
                 to_feature: str | None = None,
                 generate_plots: bool = False) -> dict:
    """Run a solver sequence (``runAll`` / ``runFrom`` / ``runFromTo``)."""
    sol = get_sequence(model, sequence)
    sequence = jstr(sol.tag())
    mode_l = (mode or "all").strip().lower().replace("-", "_")
    before = _snapshot_tags(model)
    t0 = time.perf_counter()
    try:
        if mode_l in ("all", "runall", "full"):
            if generate_plots:
                try:
                    sol.runAll(True)
                except Exception:
                    sol.runAll()
            else:
                sol.runAll()
            used = "runAll"
        elif mode_l in ("from", "runfrom"):
            if not from_feature:
                raise ComsolMCPError("mode='from' requires `from_feature`.",
                                    code="invalid_argument")
            sol.runFrom(str(from_feature))
            used = f"runFrom({from_feature})"
        elif mode_l in ("from_to", "fromto", "runfromto"):
            if not (from_feature and to_feature):
                raise ComsolMCPError(
                    "mode='from_to' requires both `from_feature` and `to_feature`.",
                    code="invalid_argument")
            sol.runFromTo(str(from_feature), str(to_feature))
            used = f"runFromTo({from_feature}, {to_feature})"
        else:
            raise ComsolMCPError(
                f"Unknown solver run mode '{mode}'.",
                hint="Use 'all' (runAll), 'from' (runFrom) or 'from_to' (runFromTo).",
                code="invalid_argument")
    except ComsolMCPError:
        raise
    except BaseException as exc:  # noqa: BLE001
        raise SolveError(
            f"Running solver sequence '{sequence}' ({mode_l}) failed: {_short(exc, 900)}",
            hint="Inspect solver_feature_properties / solver_sequence_list and the model problems.",
        ) from exc
    elapsed = round(time.perf_counter() - t0, 3)
    after = _snapshot_tags(model)
    info = sequence_info(model, sequence, include_features=True)
    return {
        "sequence": sequence,
        "mode": used,
        "elapsed_s": elapsed,
        "empty": info.get("empty"),
        "type": info.get("type"),
        "size": info.get("size"),
        "dofs": info.get("dofs"),
        "n_solutions": info.get("n_solutions"),
        "solutioninfo": info.get("solutioninfo"),
        "warnings": info.get("warnings"),
        "errors": info.get("errors"),
        "new_datasets": [t for t in after["datasets"] if t not in before["datasets"]],
        "datasets": after["datasets"],
        "new_plots": [t for t in after["plots"] if t not in before["plots"]],
    }


def remove_sequence(model, sequence: str) -> dict:
    sol = get_sequence(model, sequence)
    tag = jstr(sol.tag())
    removers = [
        lambda: model.java.sol().remove(tag),
    ]
    last_error: BaseException | None = None
    for remover in removers:
        try:
            remover()
            return {"removed": tag, "remaining": solver_sequence_tags(model)}
        except Exception as exc:
            last_error = exc
    raise ComsolMCPError(
        f"Could not remove solver sequence '{tag}': {_short(last_error)}",
        hint="Detach it from its study first or remove the study (study_remove).",
        code="sequence_remove_failed",
    ) from last_error


# ---------------------------------------------------------------------------
# Solutions / datasets
# ---------------------------------------------------------------------------

def solution_tags(model) -> list[str]:
    return tags(model, "solutions")


def dataset_solution_map(model) -> dict[str, str | None]:
    """Map dataset tag -> solution tag it references (when readable)."""
    mapping: dict[str, str | None] = {}
    try:
        container = model.java.result().dataset()
        for tag in _strs(container.tags()):
            solution = None
            try:
                solution = jstr(container.get(tag).getString("solution")) or None
            except Exception:
                solution = None
            mapping[tag] = solution
    except Exception:
        pass
    return mapping


def datasets_for_solution(model, solution: str) -> list[str]:
    return [tag for tag, sol in dataset_solution_map(model).items() if sol == solution]


def solution_info(model, solution: str | None = None) -> dict:
    """Describe a stored solution: type, DoFs, solution numbers, datasets, messages."""
    available = solution_tags(model)
    if not available:
        raise ComsolMCPError(
            "The model has no solutions yet.",
            hint="Run a study first (study_solve) or create a solver sequence.",
            code="no_solutions",
        )
    if solution is None:
        if len(available) == 1:
            solution = available[0]
        else:
            raise ComsolMCPError(
                "Multiple solutions exist; specify which one.",
                hint=f"Available: {available}. Use solution_list.",
                code="solution_ambiguous",
                details={"available": available},
            )
    solution = str(solution)
    if solution not in available:
        raise ComsolMCPError(
            f"Solution '{solution}' does not exist.",
            hint=f"Available solutions: {available}.",
            code="solution_not_found",
            details={"available": available},
        )
    sol = model.java.sol(solution)
    data: dict[str, Any] = {
        "tag": solution,
        "label": label_of(sol),
        "type": None,
        "sequence_type": None,
        "attached": None,
        "study": None,
        "empty": None,
        "size": None,
        "dofs": None,
        "n_solutions": None,
        "datasets": datasets_for_solution(model, solution),
        "fields": [],
        "field_dofs": [],
        "mesh_types": [],
        "solutioninfo": None,
        "warnings": [],
        "errors": [],
    }
    for key, getter in (("type", "getType"), ("sequence_type", "getSequenceType")):
        try:
            data[key] = jstr(getattr(sol, getter)())
        except Exception:
            pass
    try:
        data["attached"] = _bool(sol.isAttached())
    except Exception:
        pass
    try:
        data["study"] = jstr(sol.study()) or None
    except Exception:
        pass
    try:
        data["empty"] = _bool(sol.isEmpty())
    except Exception:
        pass
    try:
        size = _ints(sol.getSize())
        data["size"] = size
        if size:
            data["dofs"] = size[0]
            data["n_solutions"] = size[1] if len(size) > 1 else None
    except Exception:
        pass
    try:
        xmesh = sol.xmeshInfo()
        data["dofs"] = _int(xmesh.nDofs(), data["dofs"])
        data["fields"] = _strs(xmesh.fieldNames())
        data["field_dofs"] = _ints(xmesh.fieldNDofs())
        data["mesh_types"] = _strs(xmesh.meshTypes())
    except Exception:
        pass
    try:
        data["solutioninfo"] = _solutioninfo_block(sol)
    except Exception:
        pass
    block = _solver_message_block(model, solution)
    data["warnings"] = [block["warning"]] if block.get("warning") else []
    data["errors"] = [block["error"]] if block.get("error") else []
    if block.get("information"):
        data["information"] = block["information"]
    return data


def solution_list(model) -> list[dict]:
    out: list[dict] = []
    for tag in solution_tags(model)[:500]:
        try:
            info = solution_info(model, tag)
        except Exception:
            info = {"tag": tag, "error": "unreadable"}
        out.append(info)
    return out


def select_solution_dataset(model, solution: str, dataset: str | None = None) -> dict:
    """Point a result dataset at a stored solution (dataset "solution" property)."""
    solution = str(solution)
    if solution not in solution_tags(model):
        raise ComsolMCPError(
            f"Solution '{solution}' does not exist.",
            hint=f"Available solutions: {solution_tags(model)}.",
            code="solution_not_found",
        )
    container = model.java.result().dataset()
    available = _strs(container.tags())
    if dataset is None:
        if len(available) == 1:
            dataset = available[0]
        else:
            raise ComsolMCPError(
                "Multiple datasets exist; specify which one.",
                hint=f"Available datasets: {available}.",
                code="dataset_ambiguous",
                details={"available": available},
            )
    dataset = str(dataset)
    if dataset not in available:
        raise ComsolMCPError(
            f"Dataset '{dataset}' does not exist.",
            hint=f"Available datasets: {available}.",
            code="dataset_not_found",
        )
    ds = container.get(dataset)
    try:
        current = jstr(ds.getString("solution")) or None
    except Exception:
        current = None
    try:
        jset(ds, "solution", solution)
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not point dataset '{dataset}' at solution '{solution}': {_short(exc)}",
            code="dataset_update_failed",
        ) from exc
    return {"dataset": dataset, "solution": solution, "previous_solution": current}


def remove_solution(model, solution: str) -> dict:
    if str(solution) not in solution_tags(model):
        raise ComsolMCPError(
            f"Solution '{solution}' does not exist.",
            hint=f"Available solutions: {solution_tags(model)}.",
            code="solution_not_found",
        )
    try:
        model.java.sol().remove(str(solution))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not remove solution '{solution}': {_short(exc)}",
            hint="Detach it from its study first, or remove the study instead.",
            code="solution_remove_failed",
        ) from exc
    return {"removed": str(solution), "remaining": solution_tags(model)}


# ---------------------------------------------------------------------------
# Log / timing information
# ---------------------------------------------------------------------------

def study_log(model, study_tag: str | None = None) -> dict:
    """Structured substitute for the GUI solver log.

    COMSOL's client API does not expose the textual solver log.  It does expose
    computation timing, version information, solver warning/error messages and
    the solver problem nodes; those are collected here together with the
    solution statistics so an agent can still diagnose a solve.
    """
    std = get_study(model, study_tag)
    tag = str(study_tag) if study_tag is not None else jstr(std.tag())
    data: dict[str, Any] = {
        "study": tag,
        "model": model.name(),
        "log_available": False,
        "log_note": ("COMSOL 6.4's Java client API does not expose the textual solver "
                     "log. This response contains the machine-readable substitute: "
                     "computation timing/date/version, solver warnings/errors and "
                     "solution statistics. Enable gen_conv/gen_intermediate_plots via "
                     "study_set_options if convergence plots are needed."),
        **_last_computation(model, std),
        "sequences": [],
        "model_last_computation_time_ms": None,
    }
    try:
        ms = _int(model.java.getLastComputationTime())
        if ms is not None and ms >= 0:
            data["model_last_computation_time_ms"] = ms
    except Exception:
        pass
    try:
        expected = jstr(model.java.getExpectedComputationTime())
        if expected:
            data["expected_computation_time"] = expected
    except Exception:
        pass
    # Note: model.problems() is intentionally not called here (it is expensive on
    # large models); use the model_problems tool for a full problem scan.
    for seq in solver_sequences_of_study(model, tag):
        block = _solver_message_block(model, seq)
        try:
            sol = model.java.sol(seq)
            block["solutioninfo"] = _solutioninfo_block(sol)
        except Exception:
            pass
        data["sequences"].append(block)
    return data


# ---------------------------------------------------------------------------
# High-level convenience creators
# ---------------------------------------------------------------------------

def _make_study_with_step(model, step_type: str, *, study: str | None,
                          label: str | None, properties: dict[str, Any] | None,
                          base: str = "std") -> tuple[str, str]:
    created = create_study(model, study, label=label, base=base)
    study_tag = created["tag"]
    step = add_step(model, study_tag, step_type, properties=properties)
    return study_tag, step["tag"]


def create_stationary_study(model, *, study: str | None = None,
                            properties: dict[str, Any] | None = None,
                            label: str | None = None) -> dict:
    study_tag, step_tag = _make_study_with_step(
        model, "Stationary", study=study, label=label, properties=properties, base="std_stat")
    return study_info(model, study_tag)


def create_transient_study(model, *, times: str = "range(0,0.1,1)",
                           study: str | None = None,
                           properties: dict[str, Any] | None = None,
                           label: str | None = None) -> dict:
    props: dict[str, Any] = {"tlist": str(times)}
    props.update(properties or {})
    study_tag, step_tag = _make_study_with_step(
        model, "Transient", study=study, label=label, properties=props, base="std_time")
    info = study_info(model, study_tag)
    info["step"] = step_tag
    return info


def create_eigenfrequency_study(model, *, neigs: int = 6, shift: str | None = None,
                                eigmethod: str | None = None,
                                study: str | None = None,
                                properties: dict[str, Any] | None = None,
                                label: str | None = None) -> dict:
    props: dict[str, Any] = {"neigs": int(neigs)}
    if shift is not None:
        props["shift"] = str(shift)
    if eigmethod is not None:
        props["eigmethod"] = str(eigmethod)
    props.update(properties or {})
    study_tag, step_tag = _make_study_with_step(
        model, "Eigenfrequency", study=study, label=label, properties=props, base="std_eig")
    info = study_info(model, study_tag)
    info["step"] = step_tag
    return info


def create_frequency_study(model, *, frequencies: str | list[str] = "range(10,10,100)",
                           punit: str | None = None,
                           study: str | None = None,
                           properties: dict[str, Any] | None = None,
                           label: str | None = None) -> dict:
    values = _coerce_value_list(frequencies)
    props: dict[str, Any] = {"plist": values}
    if punit:
        props["punit"] = [str(punit)]
    props.update(properties or {})
    study_tag, step_tag = _make_study_with_step(
        model, "Frequency", study=study, label=label, properties=props, base="std_freq")
    info = study_info(model, study_tag)
    info["step"] = step_tag
    return info


def create_parametric_study(model, *, pname: str | list[str], plist: Any,
                            punit: str | list[str] | None = None,
                            sweep_type: str = "Parametric",
                            study: str | None = None,
                            solver_step_type: str = "Stationary",
                            solver_step_properties: dict[str, Any] | None = None,
                            label: str | None = None) -> dict:
    created = create_study(model, study, label=label, base="std_param")
    study_tag = created["tag"]
    sweep = add_sweep(model, study_tag, sweep_type, pname=pname, plist=plist,
                      punit=punit, add_solver_step=True,
                      solver_step_type=solver_step_type,
                      solver_step_properties=solver_step_properties)
    info = study_info(model, study_tag)
    info["sweep_step"] = sweep["step"]
    info["solver_step"] = sweep["solver_step"]
    info["ignored_properties"] = sweep.get("ignored_properties") or []
    return info


def enable_physics(model, study_tag: str, *, step: str | None = None,
                   physics: list[str] | None = None,
                   enabled: bool = True) -> dict:
    """Enable/disable physics interfaces in a study step (solve-for selection)."""
    std = get_study(model, study_tag)
    step_tag = step
    if step_tag is None:
        step_tags = _step_tags(model, study_tag)
        if not step_tags:
            raise ComsolMCPError(
                f"Study '{study_tag}' has no steps.",
                hint="Add a step with study_add_step first.",
                code="no_steps",
            )
        step_tag = step_tags[0]
    node = std.feature(step_tag)
    wanted: list[str] = []
    if physics is None:
        try:
            comps = model.java.component()
            for ctag in _strs(comps.tags()):
                wanted.extend(_strs(comps.get(ctag).physics().tags()))
        except Exception:
            wanted = []
    else:
        for item in physics:
            text = str(item).strip()
            if text.startswith("/"):
                wanted.append(text.rsplit("/", 1)[-1])
            else:
                wanted.append(text)
    if not wanted:
        raise ComsolMCPError(
            "No physics interfaces found to enable/disable.",
            hint="Add a physics interface first (physics_add) or pass physics=['ht'].",
            code="no_physics",
        )
    result: dict[str, Any] = {"study": study_tag, "step": step_tag, "physics": {}}
    for name in wanted:
        path = f"/physics/{name}"
        entry: dict[str, Any] = {"enabled": bool(enabled)}
        source = None
        try:  # setSolveFor is the documented replacement for the deprecated activate()
            node.setSolveFor(path, bool(enabled))
            source = "setSolveFor"
        except Exception:
            try:
                node.activate(path, bool(enabled))
                source = "activate"
            except Exception as exc:
                entry["error"] = _short(exc, 300)
        entry["source"] = source
        try:
            entry["solve_for"] = _bool(node.solveFor(path))
            entry["enabled"] = entry["solve_for"]
        except Exception:
            pass
        result["physics"][name] = entry
    return result


def remove_study(model, study_tag: str) -> dict:
    if str(study_tag) not in study_tags(model):
        raise ComsolMCPError(
            f"Study '{study_tag}' does not exist.",
            hint=f"Available studies: {study_tags(model)}.",
            code="study_not_found",
        )
    try:
        model.java.study().remove(str(study_tag))
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not remove study '{study_tag}': {_short(exc)}",
            code="study_remove_failed",
        ) from exc
    return {"removed": str(study_tag), "remaining": study_tags(model)}


def duplicate_study(model, study_tag: str, new_tag: str | None = None) -> dict:
    """Duplicate a study (best effort - COMSOL 6.4 client API rejects it)."""
    if str(study_tag) not in study_tags(model):
        raise ComsolMCPError(
            f"Study '{study_tag}' does not exist.",
            hint=f"Available studies: {study_tags(model)}.",
            code="study_not_found",
        )
    container = model.java.study()
    target = new_tag or unique_tag(container, f"{study_tag}_copy")
    errors: list[str] = []
    for method in ("duplicate", "copy"):
        try:
            getattr(container, method)(target, str(study_tag))
            return {"study": target, "source": str(study_tag),
                    "method": method, "available": study_tags(model)}
        except Exception as exc:
            errors.append(f"{method}: {_short(exc, 300)}")
    raise ComsolMCPError(
        f"COMSOL 6.4 refused to duplicate study '{study_tag}'.",
        hint=("The client API reports this operation as unsupported in COMSOL 6.4. "
              "Duplicate the whole model with model_clone instead, or recreate the "
              "study with study_create."),
        code="not_supported",
    )
