# Study and Solver Guide

A **study** contains one or more **study steps** (Stationary, Transient, Frequency,
Eigenfrequency, Parametric, ...), plus settings such as which physics to solve, mesh to
use, and which variables to store. Solving a study generates a **solver sequence** and a
**solution** dataset.

## Study types (COMSOL 6.4)

| Step type | Use for | Key properties |
|---|---|---|
| `Stationary` | steady state | nonlinearity, damping, initialization |
| `Transient` | time-dependent | `tlist` = `"range(0,0.1,10)"` or matrix `{"range(...)"}` |
| `Frequency` | frequency domain | `plist` = `"range(100,50,2000)"` |
| `Eigenfrequency` | modes | `neigs`, `shift` |
| `Parametric` | parameter sweep | `pname`, `plist` (and `punit`) |
| `Optimization`, `Sensitivity`, `TimeToFreqFFT`, `ModeAnalysis`, `RayTracing`, ... | advanced | see `catalog_study_features` |

Study step types are discoverable with `catalog_study_features()` (67 types mined from
real models). Feature/property names follow the same client-API rules as other nodes.

## Creating a study

```
study_create(study="std1", steps=[{"type": "Stationary"}])
study_create(steps=[{"type": "Transient", "properties": {"tlist": "range(0,0.1,10)"}}])
study_add_step(study="std1", step_type="Parametric",
               properties={"pname": "L", "plist": "range(0.05,0.01,0.1)[m]"})
study_add_sweep(pname="L", plist="range(0.05,0.01,0.1)[m]")
```

Ergonomic helpers: `study_stationary()`, `study_transient(times="range(0,0.1,10)")`,
`study_eigenfrequency(neigs=6)`, `study_frequency(frequencies="range(100,50,1000)")`,
`study_parametric(pname="L", plist="...")` create (and by default solve) a study in
one call.

Inspect with `study_list`, `study_steps` (types + properties), `study_properties`.
Delete with `study_remove`.

## Solving

* `study_solve(study="std1")` — synchronous. Returns solution info, elapsed time and any
  problems. Good for stationary/quick solves.
* `study_solve_async(study=...)` — submits to the job manager and returns `job_id`.
  Poll `job_status(job_id)`, wait with `job_wait(job_id)`, cancel with `job_cancel`.
  Use for transient/parametric/heavy solves so the MCP client stays responsive.
* `study_solve(study=None)` runs the current study. A study with several steps runs all
  steps (step 2 initialised from step 1, etc.).
* To solve only one step, pass its tag or remove/disable the others.
* After a solve: `solution_list` / `solution_info` show solution tags and sizes;
  `study_log` returns the solver log and reported computation time.

## Solve order and multi-step studies

COMSOL solves steps in order. Typical patterns:

* Stationary → Transient: initial condition from the stationary solution.
* Eigenfrequency after Stationary (prestressed modes).
* `Frequencylinearized` after a stationary solution (small-signal analysis).
* Parametric wraps other steps: one solution per parameter value.

Set/verify the study step's `tlist`/`plist` with
`study_set_property(study="std1", step="time", properties={"tlist": "range(0,0.1,10)"})`
before solving; the default `tlist` of a Transient step is often too coarse for animations.

## Solver configuration

Use the automatic sequence first (`study_solve`). For control:

```
solver_sequence_list()
solver_sequence_create(study="std1")           # createAutoSequences("all")
solver_configure(sequence="sol1", feature="s1", properties={...})
solver_run(sequence="sol1")
```

Solver feature types (`catalog_types(category="solver")`): `Stationary`, `Time`,
`Eigenvalue`, `Parametric`, `FullyCoupled`, `Segregated`, `Direct`, `Iterative`,
`Multigrid`, `StoreSolution`, ... For nonlinear models, help convergence with:
* better initial values (`InitialValues` feature, or a stationary pre-solve),
* ramped loads via a parametric sweep,
* `Segregated` solver for strongly coupled multiphysics instead of `FullyCoupled`,
* lower damping / automatic Newton settings on the Stationary feature.

## Solution storage

A solution stores the field at each time/frequency/parameter point. Storage grows fast:
Transient with `range(0,0.01,100)` = 10,001 stored steps. Store only what you need by
setting the output times explicitly (e.g. `range(0,0.1,10)` = 101 steps) and use
`study_set_property` for `tlist`/`plist` on the Transient/Frequency step.

## Common errors

| Error | Meaning / fix |
|---|---|
| "Undefined variable" | missing parameter/material property; check `model_problems` |
| "No selection" | a physics feature has an empty selection |
| "Singular matrix" | under-constrained physics (rigid body motion, floating potential), missing BC |
| "Nonlinear solver did not converge" | poor initial guess, too-large load step, mesh too coarse; ramp loads / refine |
| "Out of memory" | too fine mesh / too many stored steps / many solutions; reduce |
| "Licensed product not available" | the model uses a module not licensed; check `session_status.modules` |
| Study runs but no solution | solve failed before storing; inspect `study_log` / model problems |

## Async job rules

* One solve at a time per COMSOL session; the job manager queues work on the single
  COMSOL executor thread.
* `job_status` returns state (`pending`/`running`/`done`/`error`), progress messages,
  elapsed time and artifacts (e.g. saved model).
* Long jobs survive brief client disconnects (they run on the server side).
* Cancel cooperatively with `job_cancel`; COMSOL may finish the current Newton iteration
  before stopping.
