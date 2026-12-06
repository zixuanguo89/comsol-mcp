# Troubleshooting Guide

Start with `health_check` (packages, COMSOL install, license, workspace) and
`session_status` (connected? version? licensed modules?). Every failed tool returns
`{"ok": false, "code", "error", "hint", "details"}` — the `hint` usually names the next
tool to call.

## Session / connection

| Symptom | Cause | Fix |
|---|---|---|
| `session_not_started` | COMSOL not running | `session_start` (first start 10–30 s) |
| "Server is in use by another client" | single-client COMSOL server already connected | stop the other client, or `session_restart`; in tests use an isolated server |
| Connect timeout | server still starting / stuck | `session_status`, then `session_restart`; last resort `session_kill` then `session_start` |
| Server dies during solve | crash/out of memory | restart the session and reduce mesh/solution size; saved models are kept |
| `health_check` reports missing package | environment problem | report it; do not pip-install from inside the MCP session |
| COMSOL not found | `comsol_root` wrong | set `COMSOL_MCP_COMSOL_ROOT` or pass `--comsol-root` |

## Licensing / modules

* `session_status.modules` lists licensed products. A model using an unlicensed module
  fails at interface creation or solve.
* Check with `comsol_capabilities` before building: it reports the COMSOL root and
  catalog; `session_status` reports live modules.
* Library models may require specific modules (see `library_describe` →
  `license_products`) — verify before loading/running heavy models.

## Geometry

| Error | Fix |
|---|---|
| "Feature failed" / invalid geometry | `geom_validate`, `model_problems`; simplify booleans; check sizes/positions |
| No domains/boundaries after build | a feature failed silently; build feature by feature (`geom_build(upto="blk1")`) |
| Wrong entity numbers | geometry changed after IDs were used — re-read `geom_entity_info` |
| Import fails | check file path exists, format supported; STEP is the most reliable solid format; run `geom_validate` after import |

## Materials / physics

| Error | Fix |
|---|---|
| "Property X not defined in material" | add the property to the material (`mat_set_property`) or override it on the physics feature |
| "Undefined variable" | typo in parameter/expression; `parameter_list`, `tree_dump` on the feature |
| "Entity has no selection" | feature has no entities: `phys_get_selection`, re-assign with `phys_set_selection` using `geom_entity_info` numbers |
| "Unknown physics interface type" | use `catalog_physics_interfaces` and copy the exact type string |
| "Operation cannot be created" / invalid feature type | feature type not valid for this interface/dimension; `catalog_physics_features(interface=...)` |
| Physics added to wrong domains | restrict the interface selection or the geometry is shared between components |

## JPype / Java client errors

| Error | Fix |
|---|---|
| "No matching overloads" | wrong Python type passed to Java. Strings for expressions (`"300[K]"`), `int` for entity dimensions, lists for arrays. The server casts most values, but `java_eval`/`tree_*` need care. |
| `TypeError` on `.set(...)` | property expects `String[]`/int/bool; use the property-type info from `tree_properties` |
| "Unable to cast" | array property passed a scalar: wrap in a list, e.g. `["1","2"]` |
| Boolean property | pass `True`/`False` (server casts) — never 1/0 for boolean Java overloads |

## Mesh

| Error | Fix |
|---|---|
| Mesh generation failed | geometry problem — `geom_validate`; remove slivers/small features |
| Element count 0 | no mesh feature; `mesh_add_feature(type="FreeTet")` then `mesh_build` |
| Bad quality / inverted elements | coarsen/refine locally, fix thin geometry, reduce boundary-layer thickness |
| "Out of memory" | coarser mesh, fewer stored solutions |

## Study / solver

| Error | Fix |
|---|---|
| "Singular matrix" | under-constrained model: missing BC, floating body/potential, zero conductivity. Check every boundary/domain has conditions. |
| "Nonlinear solver did not converge" | ramp the load with a parametric sweep, provide better initial values, refine mesh, relax damping |
| "No solution" after solve | solve step failed; `study_log` / `model_problems`; the job may be in `error` state |
| Eigenfrequency returns zero/negative modes | constraints missing; use `shift` and enough `neigs` |
| Parametric sweep huge | reduce number of parameter values / stored steps |
| Solve takes forever | coarser mesh, 2D instead of 3D, fewer cores contention, use async job |

## Results / plots / exports

| Error | Fix |
|---|---|
| "Variable not found" in evaluation | dataset does not contain the variable (wrong study/solution) — `dataset_list`, check solution tag |
| Empty result list | selection empty or expression invalid; test the expression in a plot |
| PNG 0 bytes / blank | plot group not run or wrong dataset; run `plot_run` manually and inspect |
| CSV export has 0 rows | export feature selection/property mismatch; try default dataset and one expression first |
| Animation 1 frame | only one solution stored; increase `tlist`/`plist` |
| MP4 export fails | `imageio-ffmpeg` missing → GIF fallback; report the limitation |

## Knowledge / help tools

| Symptom | Fix |
|---|---|
| `docs_search(scope="help")` reports docs missing | COMSOL docs not at the expected path: set `COMSOL_MCP_DOC_ROOT` to `<COMSOL>/Multiphysics/doc/help/wtpwebapps/ROOT/doc` |
| Help search returns little | the search covers the main COMSOL manual book; try shorter/technical terms (exact class/method names work well) |
| Unknown guide | call `docs_list` — 13 curated guides ship with the server |

## Model library

| Symptom | Fix |
|---|---|
| `model_not_in_library` | use `library_search` to find an id, or pass an absolute `.mph` path |
| `ambiguous_reference` | pass the full id (module/category/name) — stems can repeat across modules |
| Load fails for a library model | some models need their companion `.mphbin` data; always load from the installed path (never a copy). Missing-module licenses also cause load failures — check `license_products` in `library_describe`. |
| `library_run` takes very long | check `time_s` in `library_search`/`library_describe`; prefer `quick_only=true` models (< 60 s) |

## General debugging strategy

1. Reproduce with the smallest possible model.
2. `model_problems` and `health_check` first, then inspect the tree
   (`tree_dump`, `tree_children`, `tree_properties`).
3. Use `study_log` and the job status/log for solver failures.
4. Save the model (`model_save`) before risky changes and use `model_snapshot`.
5. When a tool errors, prefer fixing the model through the domain tools rather than
   `java_eval`; the domain tools produce actionable errors.
