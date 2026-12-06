# Workflow Overview — Model Building End to End

COMSOL models are built as a tree: component → geometry → materials → physics →
mesh → study → results. The MCP tools follow the same order, and every phase has a
`*_list`/`*_stats` tool so you can inspect what exists before mutating it.

## The canonical pipeline

| # | Phase | Typical tools | Done when |
|---|---|---|---|
| 1 | Session + model | `session_start`, `model_create` | `session_status.connected == true`, model in `model_list` |
| 2 | Parameters | `parameter_set`, `parameter_list` | All design constants defined with units |
| 3 | Geometry | `geom_primitive`, `geom_boolean`, `geom_transform`, `geom_build` | `geom_stats` shows the expected domain/boundary counts |
| 4 | Materials | `mat_library_search`, `mat_add`, `mat_create`, `mat_assign` | Every domain has a material; `mat_list` shows selections |
| 5 | Physics | `phys_add`, `phys_add_feature`/`phys_add_bc`, `phys_set_selection` | Each interface has the required BCs on the correct entities |
| 6 | Multiphysics | `multiphysics_add` | Couplings resolve (heat↔solid, flow↔heat, EM↔heat, ...) |
| 7 | Mesh | `mesh_create_sequence`, `mesh_auto_size`/`mesh_set_size`, `mesh_build` | `mesh_stats` reports > 0 elements and quality > 0 |
| 8 | Study/solve | `study_create`, `study_add_step`, `study_solve` (or `study_solve_async`) | Solution exists; no solver error |
| 9 | Results | `result_eval_global`, `result_integrate`, `result_export_data` | Key numbers sane (finite, right order of magnitude) |
| 10 | Visualisation/output | `plot_quick`, `plot_export_image`, `anim_quick`, `report_create`, `model_save` | PNG/GIF/CSV/report files exist and are valid |

## Coordination rules that avoid most failures

1. **Build geometry once, then reference domains/boundaries by number.** Geometry
   entity numbers are stable after `geom_build` as long as the sequence does not change.
   Changing the geometry invalidates physics selections — re-assign them.
2. **Parameters first.** Put every user-changeable dimension/load/temperature in
   `parameter_set` with units; then use the parameter names in geometry/physics expressions.
3. **Materials before physics** when using library materials that auto-create physics
   properties; otherwise materials can be added at any time.
4. **Mesh before solve.** Some solves auto-mesh, but explicit `mesh_build` gives you
   `mesh_stats` and catches geometry problems early (with a much clearer error).
5. **Check the model before solving**: `model_problems` lists COMSOL-detected issues
   (missing selections, undefined variables, license problems).
6. **Solve synchronously for short studies** (< ~60 s) and use `study_solve_async`
   + `job_status`/`job_wait` for transient/parametric runs.
7. **Save often.** `model_snapshot` before a risky change, `model_save(path=...)` when
   a milestone works. `model_load` reopens saved models.

## 2D first, 3D when necessary

2D (and 2D axisymmetric) models solve orders of magnitude faster than 3D. For a first
working model, use a 2D cross-section, then extrude/revolve the validated setup into 3D
only when the physics requires it. Keep meshes modest while iterating (auto-size 6–8)
and refine only for the final run.

## Reuse before you build

Before building from scratch, check whether COMSOL already ships a model close to your
goal:

```
library_search(query="conjugate heat transfer", study_type="Stationary", quick_only=True)
library_describe(id_or_path="...")   # physics, studies, runtime, doc PDF
library_load(id_or_path="...")       # open read-only, inspect, modify, save a copy
```

The 2,081 installed models are excellent references for correct interface types,
feature names and property values.

## Modifying an existing model

1. `library_load(id=...)` or `model_load(path=...)`.
2. `model_describe`, `phys_list`, `study_list`, `tree_children` — understand the tree.
3. `parameter_set` to change design variables (preferred over editing properties,
   because the model's expressions stay consistent).
4. Re-solve (`study_solve`) and save to a **workspace** path (`model_save(path=...)`).
   Files under `C:\Program Files` are read-only; never try to overwrite them.

## Iteration checklist

* Geometry changed? Re-run geometry, re-check entity counts, re-assign selections.
* Physics changed? `model_problems`, then mesh (sometimes physics controls mesh).
* New material? Verify property values with `mat_properties` (units!).
* Solve failed? Read the solver error, check `study_log`, reduce the problem
  (coarser mesh, simpler BCs), then bisect.
* Results empty? Confirm the study actually produced a solution (`solution_info`) and
  that the evaluation dataset points at it (`dataset_list`).

## Deliverables

A complete "result" for an MCP request usually means: saved `.mph`, one validated
evaluation (number/table), and a PNG plot. For animation requests add GIF/MP4. Return
absolute paths and a short summary — never dump raw solver output into the chat.
