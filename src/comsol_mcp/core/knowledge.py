"""Built-in COMSOL knowledge base: curated guides, local help search, workflows.

Two complementary knowledge sources are exposed to the MCP client:

* **Curated guides** -- concise, COMSOL 6.4-specific markdown documents that ship
  with the package under ``comsol_mcp/knowledge/*.md``.  They are written for the
  MCP tools of this server and cover the whole modelling workflow (geometry ->
  materials -> physics -> mesh -> study -> results -> plots/animation) plus API
  quirks, units and troubleshooting.
* **Installed help search** -- full-text search over the offline HTML
  documentation shipped with the local COMSOL installation
  (``<COMSOL>/Multiphysics/doc/help/wtpwebapps/ROOT/doc``).  A lightweight
  in-memory filename and model title index is built lazily for the main manual book and a bounded,
  deadline-guarded content scan is used for deeper matches, so a typical query
  answers in well under 3 s.

Nothing in this module starts COMSOL or uses a license.
"""

from __future__ import annotations

import html
from concurrent.futures import ThreadPoolExecutor
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from ..errors import ComsolMCPError
from .model_library import doc_root as _comsol_doc_root
from .model_library import library as _model_library
from .model_library import normalize as _normalize
from .model_library import tokenize as _tokenize

GUIDE_DIR = Path(__file__).resolve().parent.parent / "knowledge"

# Canonical guide order (docs_list output, docs_get aliases).
GUIDE_ORDER: list[str] = [
    "getting_started",
    "workflow_overview",
    "geometry_guide",
    "physics_guide",
    "materials_guide",
    "meshing_guide",
    "study_solver_guide",
    "results_guide",
    "plotting_guide",
    "animation_guide",
    "troubleshooting",
    "api_cheatsheet",
    "units_and_expressions",
]

# Extra names users naturally try in docs_get(name=...).
GUIDE_ALIASES: dict[str, str] = {
    "start": "getting_started",
    "getting-started": "getting_started",
    "setup": "getting_started",
    "intro": "getting_started",
    "installation": "getting_started",
    "workflow": "workflow_overview",
    "overview": "workflow_overview",
    "geometry": "geometry_guide",
    "geom": "geometry_guide",
    "cad": "geometry_guide",
    "physics": "physics_guide",
    "phys": "physics_guide",
    "boundary_conditions": "physics_guide",
    "bc": "physics_guide",
    "materials": "materials_guide",
    "material": "materials_guide",
    "mesh": "meshing_guide",
    "meshing": "meshing_guide",
    "study": "study_solver_guide",
    "solver": "study_solver_guide",
    "studies": "study_solver_guide",
    "solve": "study_solver_guide",
    "results": "results_guide",
    "result": "results_guide",
    "evaluation": "results_guide",
    "plot": "plotting_guide",
    "plots": "plotting_guide",
    "plotting": "plotting_guide",
    "visualization": "plotting_guide",
    "animation": "animation_guide",
    "animations": "animation_guide",
    "video": "animation_guide",
    "gif": "animation_guide",
    "troubleshooting": "troubleshooting",
    "trouble": "troubleshooting",
    "errors": "troubleshooting",
    "debug": "troubleshooting",
    "api": "api_cheatsheet",
    "cheatsheet": "api_cheatsheet",
    "java": "api_cheatsheet",
    "clientapi": "api_cheatsheet",
    "units": "units_and_expressions",
    "unit": "units_and_expressions",
    "expressions": "units_and_expressions",
}

# Per-guide metadata: which MCP tools the guide focuses on and what to read next.
GUIDE_META: dict[str, dict[str, Any]] = {
    "getting_started": {
        "related_tools": ["session_start", "session_status", "model_create", "model_save",
                          "comsol_capabilities", "health_check"],
        "related": ["workflow_overview", "api_cheatsheet"],
    },
    "workflow_overview": {
        "related_tools": ["model_create", "parameter_set", "geom_add", "geom_primitive",
                          "mat_add", "phys_add", "phys_add_bc", "mesh_create_sequence",
                          "mesh_build", "study_create", "study_solve", "result_eval_global",
                          "plot_quick", "model_save"],
        "related": ["getting_started", "troubleshooting"],
    },
    "geometry_guide": {
        "related_tools": ["geom_add", "geom_primitive", "geom_boolean", "geom_transform",
                          "geom_build", "geom_stats", "geom_entity_info", "geom_import",
                          "geom_export", "geom_measure"],
        "related": ["meshing_guide", "physics_guide", "units_and_expressions"],
    },
    "physics_guide": {
        "related_tools": ["phys_add", "phys_add_feature", "phys_add_bc", "phys_features",
                          "phys_set_property", "phys_set_selection", "multiphysics_add",
                          "catalog_physics_interfaces", "catalog_physics_features"],
        "related": ["materials_guide", "study_solver_guide", "troubleshooting"],
    },
    "materials_guide": {
        "related_tools": ["mat_library_search", "mat_add", "mat_create", "mat_list",
                          "mat_properties", "mat_set_property", "mat_assign",
                          "catalog_types"],
        "related": ["physics_guide", "units_and_expressions"],
    },
    "meshing_guide": {
        "related_tools": ["mesh_create_sequence", "mesh_add_feature", "mesh_auto_size",
                          "mesh_set_size", "mesh_build", "mesh_stats", "mesh_export",
                          "catalog_mesh_features"],
        "related": ["geometry_guide", "study_solver_guide", "troubleshooting"],
    },
    "study_solver_guide": {
        "related_tools": ["study_create", "study_add_step", "study_add_sweep", "study_solve",
                          "study_solve_async", "study_properties", "study_steps",
                          "solver_sequence_create", "solution_info", "job_status"],
        "related": ["meshing_guide", "results_guide", "troubleshooting"],
    },
    "results_guide": {
        "related_tools": ["result_eval_global", "result_eval_point", "result_integrate",
                          "result_average", "result_minmax", "result_mass_properties",
                          "result_export_data", "result_table_create", "result_table_read",
                          "dataset_create", "result_solution_values"],
        "related": ["plotting_guide", "study_solver_guide", "units_and_expressions"],
    },
    "plotting_guide": {
        "related_tools": ["plot_group_create", "plot_add_feature", "plot_set_properties",
                          "plot_run", "plot_export_image", "plot_quick", "plot_list",
                          "dataset_create"],
        "related": ["animation_guide", "results_guide"],
    },
    "animation_guide": {
        "related_tools": ["anim_export", "anim_export_frames", "anim_create", "anim_quick",
                          "media_frames_to_gif", "media_frames_to_mp4", "media_info",
                          "plot_export_image", "anim_add_title"],
        "related": ["plotting_guide", "results_guide", "troubleshooting"],
    },
    "troubleshooting": {
        "related_tools": ["health_check", "session_status", "model_problems", "tree_dump",
                          "model_parameters_dump", "job_status", "java_eval"],
        "related": ["getting_started", "api_cheatsheet", "meshing_guide"],
    },
    "api_cheatsheet": {
        "related_tools": ["java_eval", "tree_children", "tree_properties", "tree_set_property",
                          "tree_dump", "catalog_types"],
        "related": ["getting_started", "troubleshooting", "units_and_expressions"],
    },
    "units_and_expressions": {
        "related_tools": ["parameter_set", "phys_add_feature", "mat_set_property",
                          "result_eval_global", "tree_set_property"],
        "related": ["materials_guide", "physics_guide", "api_cheatsheet"],
    },
}

# Curated tool sequences for common modelling goals (docs_workflow).
WORKFLOWS: list[dict[str, Any]] = [
    {
        "name": "steady_heat_transfer",
        "title": "Steady-state heat transfer (conduction/convection)",
        "keywords": ["heat", "thermal", "temperature", "conduction", "convection", "cooling",
                     "heating", "热", "传热", "温度"],
        "physics": ["HeatTransfer", "HeatTransferInSolidsAndFluids", "HeatTransferInFluids"],
        "steps": [
            "session_start, then model_create(dimension=3)",
            "parameter_set(values={...}) for geometry/material/physics parameters",
            "geom_add / geom_primitive + geom_boolean, then geom_build",
            "mat_add (library material) or mat_create, mat_assign to domains",
            "phys_add(type='HeatTransfer', geom='geom1'); phys_add_feature for Temperature, "
            "HeatFluxBoundary, ConvectiveHeatFlux / ConvectiveCooling, HeatSource",
            "mesh_create_sequence + mesh_auto_size(6) + mesh_build; mesh_stats",
            "study_create(steps=[{type:'Stationary'}]) or study_stationary; study_solve",
            "result_eval_global(['T']), result_minmax(['T']), result_integrate(['ht.ntflux'])",
            "plot_quick('T', plot_type='surface') -> PNG; result_export_data -> CSV",
            "model_save(path=...); library_search('heat transfer') for reference models",
        ],
        "guides": ["workflow_overview", "geometry_guide", "materials_guide",
                   "physics_guide", "meshing_guide", "study_solver_guide", "results_guide"],
        "notes": "2D models are much faster than 3D for first experiments. Check the energy "
                 "balance (integrated flux vs. total source power) as a sanity check.",
    },
    {
        "name": "transient_heat_transfer",
        "title": "Time-dependent heat transfer, then animate it",
        "keywords": ["transient", "time dependent", "time-dependent", "transient heat",
                     "animation", "cooling curve", "transient thermal"],
        "physics": ["HeatTransfer"],
        "steps": [
            "Build the steady-state model first (geometry, materials, physics, mesh).",
            "study_create(steps=[{type:'Transient'}]) or study_transient(times='range(0,0.1,10)')",
            "study_solve (use study_solve_async + job_status for long runs)",
            "result_eval_global / result_eval_all_solutions to inspect T(t)",
            "Create a plot group once, then anim_quick('T', plot_type='surface2d') or anim_create "
            "(frame pipeline) to produce GIF/MP4",
            "model_save; reuse with model_load",
        ],
        "guides": ["study_solver_guide", "animation_guide", "plotting_guide", "results_guide"],
        "notes": "Store enough time steps: the 'Times' list of the Transient step controls "
                 "both accuracy and animation smoothness. 10-30 stored steps make good GIFs.",
    },
    {
        "name": "structural_mechanics",
        "title": "Structural mechanics / solid mechanics stress analysis",
        "keywords": ["structural", "stress", "solid mechanics", "displacement", "strain",
                     "cantilever", "load", "vibration", "eigenfrequency", "modal",
                     "结构", "应力", "位移"],
        "physics": ["SolidMechanics", "Shell", "Beam", "Truss"],
        "steps": [
            "model_create(dimension=3); geometry block/cylinder/etc. + geom_build",
            "mat_add('Structural steel') or mat_create with E, nu, rho",
            "phys_add(type='SolidMechanics'); phys_add_feature for Fixed, BoundaryLoad, "
            "PrescribedDisplacement, InitialStress",
            "mesh: FreeTet (auto size 5-6 is fine for a first run)",
            "study_stationary -> study_solve; result_eval_global(['solid.disp','solid.mises'])",
            "For modes: study_create(steps=[{type:'Eigenfrequency', properties:{...}}]); "
            "evaluate with result_eval_global(['solid.freq'])",
            "plot_quick('solid.mises', plot_type='surface'); "
            "for deformation use plot features 'Deform'",
        ],
        "guides": ["physics_guide", "materials_guide", "meshing_guide",
                   "study_solver_guide", "results_guide"],
        "notes": "Always constrain rigid-body motion (Fixed or rigid motion suppression); "
                 "check reaction forces with result_integrate on the constrained boundary.",
    },
    {
        "name": "fluid_flow",
        "title": "Laminar / turbulent fluid flow",
        "keywords": ["fluid", "flow", "cfd", "laminar", "turbulent", "channel", "pipe",
                     "pressure drop", "velocity", "流体", "流动"],
        "physics": ["LaminarFlow", "TurbulentFlowkeps", "CreepingFlow", "PipeFlow"],
        "steps": [
            "model_create(dimension=2 or 3); build the channel/pipe geometry; geom_build",
            "mat_add('Water, liquid') or mat_create(rho, mu)",
            "phys_add(type='LaminarFlow'); phys_add_feature for Inlet (U0), Outlet (p0), Wall",
            "mesh: FreeTri (2D) / FreeTet (3D), auto size 5-6",
            "study_stationary -> study_solve (Reynolds number check: laminar if Re < 2300)",
            "result_eval_global(['p','spf.U']) / result_integrate(['spf.rho*spf.U']) for mass balance",
            "plot_quick('spf.U', plot_type='surface') or 'spf.U' arrows",
        ],
        "guides": ["physics_guide", "meshing_guide", "study_solver_guide", "results_guide"],
        "notes": "Compute Re = rho*U*L/mu before choosing laminar vs turbulent. Inlet/outlet "
                 "length: put boundaries at least 5-10 channel widths from the region of interest.",
    },
    {
        "name": "acoustics",
        "title": "Acoustics (pressure acoustics, frequency domain, eigenmodes)",
        "keywords": ["acoustics", "acoustic", "sound", "pressure", "spl", "muffler",
                     "eigenmode", "声学", "声压"],
        "physics": ["PressureAcoustics", "PressureAcousticsTimeExplicit",
                    "ThermoacousticsSinglePhysics"],
        "steps": [
            "model_create(2D or 3D); build the air domain + walls; geom_build",
            "mat_add('Air') for density and speed of sound",
            "phys_add(type='PressureAcoustics'); add SoundHardBoundary, "
            "PressureBoundary/PlaneWaveRadiation, or Port features",
            "mesh_auto_size(5-6) (>= 5-6 elements per wavelength: h < c/(6f))",
            "study_create(steps=[{type:'Frequency', properties:{plist:'range(100,50,2000)'}}]); "
            "study_solve; or Eigenfrequency for modes",
            "result_eval_global(['acpr.p_t']); plot_quick('acpr.p_t', plot_type='surface')",
        ],
        "guides": ["physics_guide", "meshing_guide", "study_solver_guide", "results_guide"],
        "notes": "Mesh resolution is frequency dependent: 6 second-order elements per "
                 "wavelength is the usual engineering rule.",
    },
    {
        "name": "electromagnetics",
        "title": "Electromagnetics / RF (electrostatics, currents, EM waves)",
        "keywords": ["electrostatics", "electric", "capacitor", "current", "magnetic",
                     "rf", "electromagnetic", "emw", "antenna", "s11", "电磁", "静电"],
        "physics": ["Electrostatics", "ElectricCurrents", "InductionCurrents",
                    "ElectromagneticWaves", "ElectromagneticWavesFrequencyDomain"],
        "steps": [
            "model_create(2D/3D); geometry (charge/electrode/conductor shapes); geom_build",
            "materials: air/vacuum + conductors/dielectrics (mat_create or mat_library_search)",
            "phys_add(type='Electrostatics'): Ground, ElectricPotential, SurfaceCharge, "
            "Terminal (for capacitance); for EM waves use ElectromagneticWavesFrequencyDomain "
            "with Port / PerfectElectricConductor / ScatteringBoundary",
            "mesh: FreeTet; for EM waves resolve the skin depth / wavelength",
            "study_stationary (electrostatics) or Frequency (RF); study_solve",
            "result_eval_global(['V','es.normE']) or S-parameter quantities from ports",
            "plot_quick('es.normE', plot_type='surface')",
        ],
        "guides": ["physics_guide", "materials_guide", "meshing_guide", "results_guide"],
        "notes": "Electrostatics is linear and fast -- use it as the first sanity check of "
                 "the geometry and materials before a frequency-domain EM solve.",
    },
    {
        "name": "wave_optics",
        "title": "Wave optics / photonics",
        "keywords": ["optics", "wave optics", "photonics", "light", "beam", "wavelength",
                     "光学", "光子"],
        "physics": ["ElectromagneticWavesFrequencyDomain", "ElectromagneticWavesBeamEnvelopes",
                    "ElectromagneticWavesTransient"],
        "steps": [
            "model_create(2D or 2D axisymmetric); geometry of the optical structure",
            "materials: refractive index (mat_create with 'refractiveindex', 'epsilonr', 'mur')",
            "phys_add(type='ElectromagneticWavesFrequencyDomain'); add Port, "
            "ScatteringBoundary, PerfectElectricConductor, Periodic",
            "mesh fine enough for the wavelength in each material (h < lambda/5)",
            "study_create(steps=[{type:'Frequency'}]); study_solve",
            "result_eval_global for transmission/reflection (S-parameters) and field plots",
            "plot_quick('emw.normE', plot_type='surface')",
        ],
        "guides": ["physics_guide", "materials_guide", "meshing_guide", "results_guide"],
        "notes": "Use beam envelopes for long propagation distances to keep the mesh small.",
    },
    {
        "name": "particle_tracing",
        "title": "Particle tracing / charged particles",
        "keywords": ["particle", "tracing", "trajectory", "trajectories", "brownian",
                     "charged", "粒子", "轨迹"],
        "physics": ["ChargedParticleTracing", "FluidParticleTracing", "GeometricalOptics"],
        "steps": [
            "Build the field domain first (fluid flow / electric / magnetic field).",
            "phys_add(type='FluidParticleTracing' or 'ChargedParticleTracing')",
            "Add ParticleProperties / Inlet / Wall conditions to the particle interface.",
            "study_create(steps=[{type:'Transient', properties:{tlist:'range(0,0.01,0.1)'}}])",
            "study_solve; plot trajectories with plot features 'ParticleTrajectories' and "
            "animate with anim_quick / anim_create",
        ],
        "guides": ["physics_guide", "study_solver_guide", "animation_guide"],
        "notes": "Particle tracing is post-processing of the fields -- solve the field study "
                 "first, then attach the particle study.",
    },
    {
        "name": "parametric_sweep",
        "title": "Parametric sweep / design studies",
        "keywords": ["parametric", "sweep", "parameter sweep", "design study", "optimization",
                     "参数扫描", "优化"],
        "steps": [
            "Build and solve the base model once to confirm it works.",
            "study_add_sweep(parameter='d', values='range(1,0.5,5)[mm]') or "
            "study_add_step(type='Parametric', properties={pname, plist})",
            "study_solve (async for many points: study_solve_async + job_status)",
            "result_eval_all_solutions / result_solution_values to read the sweep values",
            "plot a 1D line graph with plot_group_create('PlotGroup1D') + LineGraph",
        ],
        "guides": ["study_solver_guide", "results_guide", "plotting_guide"],
        "notes": "Check the number of solutions before solving: len(plist) x time steps can "
                 "explode memory. Use study_solve_async for anything above ~1 minute.",
    },
    {
        "name": "animation_video",
        "title": "Publish-quality animations (GIF/MP4)",
        "keywords": ["animation", "animate", "gif", "mp4", "video", "movie", "movie export",
                     "动画", "视频"],
        "steps": [
            "Solve a transient or parametric study that stores multiple solutions.",
            "Create a plot group showing the field you want to animate (plot_group_create + "
            "plot_add_feature, e.g. Surface of T).",
            "anim_quick('T', plot_type='surface2d', fps=12, max_frames=40) -> GIF (+MP4).",
            "For full control: anim_export (native COMSOL Animation export) or anim_create "
            "(frame-by-frame PNG pipeline -> GIF/MP4), media_gif_info to verify frame count.",
            "Validate the result (frame count, size, duration) before returning it to the user.",
        ],
        "guides": ["animation_guide", "plotting_guide", "results_guide"],
        "notes": "~12 fps and 20-60 frames is the sweet spot for a review animation. Prefer "
                 "GIF for chat/preview and MP4 for presentation material.",
    },
    {
        "name": "model_library",
        "title": "Start from an installed COMSOL example model",
        "keywords": ["example", "library", "application library", "demo", "template",
                     "installed model", "例子", "模型库"],
        "steps": [
            "library_search(query='heat transfer', quick_only=True) to find a small model.",
            "library_describe(id_or_path='...') for physics/studies, run time and doc PDF.",
            "library_load(id_or_path='...') to open it read-only; inspect with model_describe / "
            "tree_children / phys_list / study_list.",
            "study_solve to re-solve (or library_run(id_or_path='...') to load+solve+save a copy).",
            "Modify parameters with parameter_set and re-solve, or use it as a reference.",
        ],
        "guides": ["getting_started", "workflow_overview", "study_solver_guide"],
        "notes": "Library files live under Program Files and are read-only; always save your "
                 "changes to the workspace (model_save / library_run), never over the original.",
    },
]

# ---------------------------------------------------------------------------
# Curated guides
# ---------------------------------------------------------------------------

_GUIDES_LOCK = threading.RLock()
_guides_cache: dict[str, dict[str, Any]] | None = None
_guide_title_re = re.compile(r"^#\s+(.+)$", re.M)
_guide_summary_re = re.compile(r"^#\s+.+?$(.*?)(?:\n#{1,6}\s|\Z)", re.M | re.S)


def _parse_guide(name: str, text: str) -> dict[str, Any]:
    title_match = _guide_title_re.search(text)
    title = title_match.group(1).strip() if title_match else name.replace("_", " ").title()
    body = text.split("\n", 1)[1] if "\n" in text else ""
    summary_match = _guide_summary_re.search(text)
    summary = ""
    if summary_match:
        for line in summary_match.group(1).splitlines():
            line = line.strip()
            if line and not line.startswith(("#", ">", "```", "|", "---")):
                summary = re.sub(r"[`*_]", "", line)
                break
    meta = GUIDE_META.get(name, {})
    return {
        "name": name,
        "title": title,
        "summary": (summary or title)[:260],
        "content": text,
        "bytes": len(text.encode("utf-8")),
        "lines": text.count("\n") + 1,
        "related_tools": list(meta.get("related_tools") or []),
        "related_guides": list(meta.get("related") or []),
    }


def guides() -> dict[str, dict[str, Any]]:
    """Load and cache all curated guides from the package data directory."""
    global _guides_cache
    if _guides_cache is not None:
        return _guides_cache
    with _GUIDES_LOCK:
        if _guides_cache is not None:
            return _guides_cache
        loaded: dict[str, dict[str, Any]] = {}
        for name in GUIDE_ORDER:
            path = GUIDE_DIR / f"{name}.md"
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except Exception:
                continue
            loaded[name] = _parse_guide(name, text)
        # Also pick up any additional markdown files dropped into the directory.
        try:
            for path in sorted(GUIDE_DIR.glob("*.md")):
                name = path.stem
                if name not in loaded:
                    loaded[name] = _parse_guide(name, path.read_text(encoding="utf-8"))
        except Exception:
            pass
        _guides_cache = loaded
        return loaded


def guide_names() -> list[str]:
    loaded = guides()
    ordered = [name for name in GUIDE_ORDER if name in loaded]
    return ordered + [name for name in loaded if name not in ordered]


def resolve_guide(name: str) -> dict[str, Any]:
    """Resolve a guide name (with aliases like ``geometry`` -> ``geometry_guide``)."""
    if not name or not str(name).strip():
        raise ComsolMCPError("docs_get(name) requires a guide name.",
                             hint=f"Available guides: {guide_names()}",
                             code="missing_guide")
    key = str(name).strip().lower().replace(" ", "_").replace("-", "_")
    loaded = guides()
    if key in loaded:
        return loaded[key]
    if key in GUIDE_ALIASES and GUIDE_ALIASES[key] in loaded:
        return loaded[GUIDE_ALIASES[key]]
    # Try the common suffixes / a unique substring match.
    for candidate in (key + "_guide", key + "_cheatsheet", key.replace("_guide", "")):
        if candidate in loaded:
            return loaded[candidate]
    matches = [name_ for name_ in loaded if key in name_]
    if len(matches) == 1:
        return loaded[matches[0]]
    raise ComsolMCPError(
        f"Unknown guide '{name}'.",
        hint=f"Available guides: {guide_names()}. Aliases such as 'geometry', 'mesh', "
             f"'study', 'results', 'animation', 'api', 'units' also work.",
        code="guide_not_found", details={"available": guide_names()})


def search_guides(query: str, *, limit: int = 10) -> dict:
    """Search the curated guides; returns scored guides with matching line snippets."""
    terms = _tokenize(query)
    phrase = _normalize(query)
    if not terms:
        return {"query": query, "scope": "guides", "total_hits": 0, "returned": 0,
                "results": [], "hint": "Pass a non-empty query, e.g. 'heat flux boundary'."}
    results = []
    for name in guide_names():
        guide = guides()[name]
        title_n = _normalize(guide["title"])
        content_n = guide["content"].lower()
        score = 0.0
        matched = 0
        for term in terms:
            if term in title_n:
                score += 6.0
                matched += 1
            elif term in content_n:
                score += 1.5
                matched += 1
        if not matched:
            continue
        if phrase and phrase in title_n:
            score += 8.0
        snippets: list[dict] = []
        lines = guide["content"].splitlines()
        for number, line in enumerate(lines, start=1):
            low = line.lower()
            if low.lstrip().startswith("#"):
                continue
            if any(term in low for term in terms):
                text = line.strip()
                if text:
                    snippets.append({"line": number, "text": text[:240]})
                if len(snippets) >= 4:
                    break
        if not snippets:
            snippets = [{"line": 1, "text": guide["summary"]}]
        results.append({
            "guide": name,
            "title": guide["title"],
            "score": round(score, 1),
            "snippets": snippets,
            "related_tools": guide["related_tools"],
        })
    results.sort(key=lambda item: (-item["score"], item["guide"]))
    total = len(results)
    page = results[: max(1, min(int(limit or 10), 50))]
    payload: dict[str, Any] = {
        "query": query,
        "scope": "guides",
        "total_hits": total,
        "returned": len(page),
        "truncated": total > len(page),
        "results": page,
    }
    if not page:
        payload["hint"] = ("Nothing matched in the bundled guides. Try docs_list, or search the "
                           "installed COMSOL help with docs_search(scope='help').")
    return payload


# ---------------------------------------------------------------------------
# Installed COMSOL HTML help search
# ---------------------------------------------------------------------------

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_SCRIPT_RE = re.compile(r"<script\b.*?</script>|<style\b.*?</style>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def _html_title(path: Path, head_bytes: int = 8192) -> str:
    try:
        with open(path, "rb") as fh:
            head = fh.read(head_bytes).decode("utf-8", "replace")
    except Exception:
        return ""
    match = _TITLE_RE.search(head)
    if not match:
        return ""
    return _SPACE_RE.sub(" ", html.unescape(match.group(1))).strip()


def _html_text(path: Path, limit: int = 800_000) -> str:
    """Extract readable text from one HTML help page (bounded read)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(limit)
    except Exception:
        return ""
    text = raw.decode("utf-8", "replace")
    text = _SCRIPT_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _SPACE_RE.sub(" ", text).strip()


def _classify_help_kind(relative: str) -> str:
    rel = relative.replace("\\", "/").lower()
    if rel.startswith("com.comsol.help.models."):
        return "model_doc"
    if "/api/" in "/" + rel:
        return "javadoc"
    if "comsol_api_" in rel:
        return "programming_reference"
    if "application_programming_guide" in rel:
        return "app_programming_guide"
    if "application_builder" in rel:
        return "app_builder_manual"
    if "comsol_ref_" in rel:
        return "gui_reference"
    if rel.startswith("com.comsol.help.comsol/"):
        return "manual"
    return "module_guide"


class _HelpIndex:
    """Lazy filename and model title index + deadline-guarded content scan over the installed HTML help."""

    CONTENT_BUDGET_S = 2.2
    MAX_CONTENT_FILES = 1600

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[dict[str, Any]] | None = None
        self._main_root: Path | None = None
        self._build_seconds: float | None = None

    # -- indexing ------------------------------------------------------
    def _build(self) -> list[dict[str, Any]]:
        root = _comsol_doc_root()
        if root is None:
            raise ComsolMCPError(
                "The local COMSOL HTML help documentation was not found.",
                hint="Set COMSOL_MCP_COMSOL_ROOT (or COMSOL_MCP_DOC_ROOT) to the COMSOL "
                     "installation; the docs live under "
                     "<COMSOL>/Multiphysics/doc/help/wtpwebapps/ROOT/doc.",
                code="help_docs_missing")
        main_root = root / "com.comsol.help.comsol"
        if not main_root.is_dir():
            raise ComsolMCPError(
                f"COMSOL help documentation tree is incomplete: {main_root} is missing.",
                hint="Check the COMSOL installation or set COMSOL_MCP_DOC_ROOT.",
                code="help_docs_missing")
        t0 = time.perf_counter()
        entries: list[dict[str, Any]] = []
        for dirpath, _dirnames, filenames in os.walk(main_root):
            for filename in filenames:
                if not filename.lower().endswith(".html"):
                    continue
                path = Path(dirpath) / filename
                relative = str(path.relative_to(root)).replace("\\", "/")
                # Filename index is cheap even on a cold Windows file cache.
                title = path.stem.replace("_", " ")
                entries.append({
                    "path": path,
                    "path_str": str(path),
                    "relative": relative,
                    "title": title,
                    "title_n": _normalize(title),
                    "kind": _classify_help_kind(relative),
                    "stem_n": _normalize(Path(filename).stem),
                })
        # Model documentation pages: titles come from the model-library catalog.
        try:
            doc_dirs = {d.name for d in root.iterdir()}
            lib = _model_library().load()
            for entry in lib._models:  # noqa: SLF001 - same package, read-only use
                code = entry.get("doc_code")
                if not code:
                    continue
                stem = str(entry.get("id", "")).rsplit("/", 1)[-1]
                doc_dir = root / f"com.comsol.help.models.{code}.{stem}"
                page = doc_dir / f"{stem}.html"
                if doc_dir.name not in doc_dirs:
                    continue
                title = f"Model documentation: {entry.get('title')}"
                entries.append({
                    "path": page,
                    "path_str": str(page),
                    "relative": str(page.relative_to(root)).replace("\\", "/"),
                    "title": title,
                    "title_n": _normalize(title),
                    "kind": "model_doc",
                    "stem_n": _normalize(stem),
                })
        except Exception:
            pass
        # Search-priority order for content scans: API references first.
        priority = {"programming_reference": 0, "app_programming_guide": 1, "javadoc": 2,
                    "manual": 3, "app_builder_manual": 4, "gui_reference": 5,
                    "model_doc": 6}
        entries.sort(key=lambda item: (priority.get(item["kind"], 9), item["relative"]))
        self._main_root = main_root
        self._build_seconds = round(time.perf_counter() - t0, 3)
        return entries

    def _ensure(self) -> list[dict[str, Any]]:
        if self._entries is not None:
            return self._entries
        with self._lock:
            if self._entries is None:
                self._entries = self._build()
        return self._entries

    # -- search --------------------------------------------------------
    def search(self, query: str, *, limit: int = 10) -> dict:
        t0 = time.perf_counter()
        terms = _tokenize(query)
        phrase = _normalize(query)
        if not terms:
            return {"query": query, "scope": "help", "total_hits": 0, "returned": 0,
                    "results": [], "hint": "Pass a non-empty query."}
        entries = self._ensure()
        # Prioritize the relevant reference family before bounded full-text I/O.
        families = {"jacobian": "solver", "matrix": "solver", "mesh": "mesh",
                    "geometry": "geom", "material": "mat", "study": "study",
                    "plot": "result", "boundary": "physics"}
        preferred = {families.get(t, t) for t in terms}
        entries = sorted(entries, key=lambda e: not any(t in e["stem_n"] for t in preferred))
        title_hits: list[dict[str, Any]] = []
        for entry in entries:
            score = 0.0
            matched = 0
            for term in terms:
                if term in entry["title_n"]:
                    score += 6.0
                    matched += 1
                elif term in entry["stem_n"]:
                    score += 2.0
                    matched += 1
            if matched != len(terms):
                continue
            if phrase and phrase in entry["title_n"]:
                score += 10.0
            if matched == len(terms):
                score += 4.0
            title_hits.append({"entry": entry, "score": score, "via": "title"})
        results: dict[str, dict[str, Any]] = {
            hit["entry"]["path_str"]: hit for hit in title_hits
        }
        # Deeper content scan (bounded by time) when titles are not enough.
        content_scanned = 0
        deadline = time.perf_counter() + self.CONTENT_BUDGET_S
        need = max(3, min(int(limit or 10), 50))
        if len(results) < need:
            with ThreadPoolExecutor(max_workers=6) as workers:
                for offset in range(0, min(len(entries), self.MAX_CONTENT_FILES), 24):
                    if time.perf_counter() > deadline or len(results) >= need * 3:
                        break
                    group = [e for e in entries[offset:offset+24] if e["path_str"] not in results]
                    for entry, text in zip(group, workers.map(_html_text, [e["path"] for e in group])):
                        content_scanned += 1
                        low = text.lower()
                        if all(term in low for term in terms):
                            results[entry["path_str"]] = {"entry": entry, "score": 8.0, "via": "content"}
        deadline_reached = time.perf_counter() > deadline
        # Build the response with snippets (read at most `limit` pages for text).
        ordered = sorted(results.values(), key=lambda hit: (-hit["score"], hit["entry"]["title"]))
        page = ordered[: max(1, min(int(limit or 10), 50))]
        output = []
        for hit in page:
            entry = hit["entry"]
            if not entry["path"].is_file():
                continue
            if entry["kind"] != "model_doc":
                entry = dict(entry, title=_html_title(entry["path"]) or entry["title"])
            snippet = self._snippet(entry, terms)
            output.append({
                "title": entry["title"],
                "path": entry["path_str"],
                "relative": entry["relative"],
                "kind": entry["kind"],
                "snippet": snippet,
                "score": round(hit["score"], 1),
                "match": hit["via"],
            })
        total = len(results)
        return {
            "query": query,
            "scope": "help",
            "doc_root": str(_comsol_doc_root()),
            "index": {"files": len(entries), "built_in_s": self._build_seconds},
            "content_scanned": content_scanned,
            "deadline_reached": bool(deadline_reached),
            "total_hits": total,
            "returned": len(output),
            "truncated": total > len(output),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "results": output,
        }

    def _snippet(self, entry: dict[str, Any], terms: list[str], width: int = 220) -> str:
        text = _html_text(entry["path"], limit=250_000)
        if not text:
            return entry["title"]
        low = text.lower()
        best = -1
        for term in terms:
            index = low.find(term)
            if index >= 0 and (best < 0 or index < best):
                best = index
        if best < 0:
            return text[:width].strip()
        start = max(0, best - width // 3)
        snippet = text[start: start + width].strip()
        if start > 0:
            snippet = "... " + snippet
        if start + width < len(text):
            snippet += " ..."
        return snippet

    def info(self, build: bool = True) -> dict:
        """Index statistics; with ``build=False`` only checks documentation availability."""
        root = _comsol_doc_root()
        if root is None:
            return {"available": False,
                    "error": "COMSOL HTML help documentation tree not found",
                    "hint": "Set COMSOL_MCP_COMSOL_ROOT (or COMSOL_MCP_DOC_ROOT) to the "
                            "COMSOL installation."}
        if not build and self._entries is None:
            return {"available": True, "doc_root": str(root), "indexed": False,
                    "note": "the filename and model title index is built on the first docs_search(scope='help')"}
        try:
            entries = self._ensure()
        except ComsolMCPError as exc:
            return {"available": False, "error": exc.message, "hint": exc.hint}
        return {"available": True, "files": len(entries),
                "built_in_s": self._build_seconds,
                "doc_root": str(root)}


HELP_INDEX = _HelpIndex()


def help_info(build: bool = True) -> dict:
    """Availability + index statistics of the installed COMSOL help search."""
    return HELP_INDEX.info(build=build)


def search_help(query: str, *, limit: int = 10) -> dict:
    """Full-text search in the installed offline COMSOL HTML documentation."""
    return HELP_INDEX.search(query, limit=limit)


def search(query: str, *, scope: str = "guides", limit: int = 10) -> dict:
    """Search curated guides and/or the installed COMSOL help."""
    scope_l = (scope or "guides").strip().lower()
    limit = max(1, min(int(limit or 10), 50))
    if scope_l in ("guides", "guide", "docs", "curated"):
        return search_guides(query, limit=limit)
    if scope_l in ("help", "manual", "comsol", "html"):
        return search_help(query, limit=limit)
    if scope_l in ("all", "both", "any"):
        guides_payload = search_guides(query, limit=limit)
        try:
            help_payload = search_help(query, limit=limit)
        except ComsolMCPError as exc:
            help_payload = {"scope": "help", "error": exc.message, "hint": exc.hint,
                            "results": [], "total_hits": 0}
        return {
            "query": query,
            "scope": "all",
            "guides": guides_payload,
            "help": help_payload,
            "total_hits": guides_payload.get("total_hits", 0) + help_payload.get("total_hits", 0),
        }
    raise ComsolMCPError(
        f"Unknown docs_search scope '{scope}'.",
        hint="Use scope='guides' (curated bundled guides, default), scope='help' (installed "
             "COMSOL HTML documentation) or scope='all'.",
        code="invalid_scope")


# ---------------------------------------------------------------------------
# Workflows
# ---------------------------------------------------------------------------

def workflow_names() -> list[dict[str, str]]:
    return [{"name": item["name"], "title": item["title"]} for item in WORKFLOWS]


def workflow(goal: str | None = None) -> dict:
    """Recommend a tool sequence + guides for a modelling goal."""
    if not goal or not str(goal).strip():
        return {"goal": None, "workflows": workflow_names(),
                "hint": "Call docs_workflow(goal='steady heat transfer') for a step-by-step "
                        "tool sequence; docs_list lists all bundled guides."}
    goal_n = _normalize(goal)
    terms = set(_tokenize(goal))
    scored: list[tuple[float, dict]] = []
    for item in WORKFLOWS:
        score = 0.0
        keywords = set(_tokenize(" ".join(item["keywords"])))
        physics = [_normalize(value) for value in item.get("physics") or []]
        title_n = _normalize(item["title"])
        name_n = _normalize(item["name"])
        for term in terms:
            if term in keywords:
                score += 4.0
            if term in title_n or term in name_n:
                score += 3.0
            if any(term in value or value in goal_n for value in physics):
                score += 2.5
        phrase = goal_n
        if any(phrase and phrase in _normalize(keyword) for keyword in item["keywords"]):
            score += 5.0
        if score:
            scored.append((score, item))
    if not scored:
        return {
            "goal": goal,
            "matched": False,
            "alternatives": workflow_names(),
            "hint": "No curated workflow matched. Use docs_search(query=...) or browse the "
                    "guides with docs_list; the generic workflow is in "
                    "docs_get(name='workflow_overview').",
        }
    # Deterministic tie-break: equal scores are ordered by workflow name, so
    # specific intents ("animate the temperature") beat generic ones.
    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    best = scored[0][1]
    alternatives = [{"name": item["name"], "title": item["title"],
                     "score": round(score, 1)}
                    for score, item in scored[1:4]]
    return {
        "goal": goal,
        "matched": True,
        "workflow": {
            "name": best["name"],
            "title": best["title"],
            "steps": list(best["steps"]),
            "guides": list(best["guides"]),
            "notes": best["notes"],
            "related_tools": sorted({tool for guide in best["guides"]
                                     for tool in (guides().get(guide, {}).get("related_tools") or [])}),
        },
        "alternatives": alternatives,
        "hint": "Read the referenced guides with docs_get(name=...); use library_search to "
                "find a similar installed COMSOL example model.",
    }
