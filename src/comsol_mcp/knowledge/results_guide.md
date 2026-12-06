# Results Guide — Evaluating and Exporting Data

Results tools read the solution produced by a study. Evaluation always happens on a
**dataset** (usually the default `dset1` = solution dataset) and a set of **expressions**
with units.

## Datasets

* `dataset_list` — existing datasets (Solution, Mesh, CutPlane, CutLine, Grid, ...).
* `dataset_create(type="CutPlane", properties={"plane": "xy", "zcoord": "0.05[m]"})`
  creates derived datasets for slicing/line evaluation; most are created automatically by
  plots but can be used directly for evaluation.
* Datasets are referenced by tag (`dset2`). A solution dataset contains all stored
  solution numbers (time steps, frequencies, parameter values).

## Expression syntax

* Independent variables: `T`, `u`, `v`, `p`, `c`, and derived quantities
  `ht.ntflux`, `solid.mises`, `spf.U` (see `physics_guide`).
* Units: `T[degC]` converts; `T` is in the model unit system (SI).
* Arithmetic: `sqrt(T^2)`, `intop1(...)` not needed here (integration is an evaluation
  type), `if(...)`, `max(...)`, `abs(...)`, `d(T,x)`, `t`, `freq`.
* Custom variables can be defined with `variable_set` (e.g. `deltaT = T-293.15[K]`) and
  then used in `result_eval_*` and plot expressions.

## Evaluation types (derived values)

| Tool | COMSOL numerical type | Scope |
|---|---|---|
| `result_eval_global` | EvalGlobal | scalar per solution (global dependent variables) |
| `result_eval_point` | EvalPoint | expression at coordinates `[x,y(,z)]` |
| `result_eval_surface` / `result_eval_volume` / `result_eval_line` | EvalSurface/EvalVolume/EvalLine | pointwise values on entities |
| `result_integrate` | IntVolume/IntSurface/IntLine | integral over domains/boundaries/edges |
| `result_average` | AvVolume/AvSurface/AvLine | mean value |
| `result_minmax` | Min/MaxVolume/Surface/Line | extrema |
| `result_mass_properties` | MassProperties | volume, mass, centroid, moments |

Use `result_evaluate` for a single generic call selecting the evaluation type by name.
Entity selection uses the same dimension rules as physics (3 = domains in 3D, 2 =
boundaries) and accepts explicit entity lists or named selection tags.

## Reading results

* Returned values are JSON-safe lists, one value per solution/point. Check `units` and
  `solution` tags in the response.
* Multi-solution studies: `result_solution_values` returns time/frequency/parameter
  values; `result_eval_all_solutions("T")` returns expression values for each solution.
* Complex-valued results (frequency domain): tools return real and imaginary parts or
  magnitude/phase (see each tool's description); `abs(...)`, `real(...)`, `imag(...)`
  can be applied in expressions.
* `result_table_create` + `result_table_read` stores evaluations in a COMSOL table for
  reuse in plots/reports.

## Exporting raw data

`result_export_data(expressions=["T","ht.ntflux"], filename="...csv", dataset="dset1")`

* Creates a COMSOL "Data" export feature and writes CSV/TXT.
* Supports solution/time selection where available; returns the absolute path, row count
  and a small preview (never the full table).
* For structured field data prefer VTU/STL export via `mesh_export` / `plot` tools, or
  evaluate specific arrays (lines, points) and return bounded JSON.

## Sanity checks (do these every time)

1. Values are finite and of the right order of magnitude (e.g. temperature 200–1000 K,
   displacement µm–mm).
2. Global balance holds: e.g. integrated outward heat flux + stored energy change = input
   power; mass flow in = mass flow out (within a few %).
3. Evaluate at a known analytical point/limit when possible (uniform temperature, 1D
   gradient, rigid-body displacement).
4. Report units and the dataset/solution used, so results are reproducible.

## Common mistakes

* Evaluating `T` on a dataset from a *different* study that does not contain `T`
  (error: variable not found) — check `dataset_list` and the study solution tag.
* Forgetting the selection: evaluation over "all domains" when only one is meaningful
  (e.g. fluid vs solid temperature).
* Mixing units: `T` is K; use `T[degC]` for Celsius. Averages of `T` over a domain where
  part is solid and part is fluid may not be what you mean.
* Comparing min/max of a mesh-dependent field across meshes — report the mesh used.
* Export path not under the workspace: tools accept absolute paths, but keep artifacts
  under `artifact_root` so they are discoverable and permission-safe.
