# API Cheatsheet — COMSOL 6.4 Java/Client API

This server talks to COMSOL through the Java client API (via MPh + JPype). Most tools
hide the Java details, but `tree_*`, `java_eval`, `phys_*` and `plot_*` expose raw
client-API objects. This sheet is the quick reference for those cases.

## Object map (accessor → type)

| Java call | Returns |
|---|---|
| `model.component()` / `model.component("comp1")` | ModelNodeList / **ModelNode** |
| `model.param()` | ModelParam / ModelParamGroup |
| `model.geom("geom1")` | GeomSequence |
| `model.mesh("mesh1")` | MeshSequence |
| `model.physics("ht")` | com.comsol.model.physics.Physics |
| `model.material("mat1")` | Material |
| `model.study("std1")` | Study |
| `model.sol("sol1")` | SolverSequence |
| `model.result("pg1")` | ResultFeature |
| `model.selection()`, `model.func()`, `model.variable()` | selection / function / expression lists |

There is **no** `Component` class: a component is a `ModelNode`. `model.geom("geom1")`
and `model.component("comp1").geom("geom1")` are both valid.

## The set/get protocol (two mixins)

Tree nodes extend either `PropFeature` (geometry, mesh, material, study, result, solver,
function features) or `ParameterEntity` (physics features). Both provide:

```
properties() -> String[]          # all settable property names
getValueType(name) -> String      # "string" | "double" | "int" | "boolean"
getAllowedPropertyValues(name)    # allowed values for enum-like properties
hasProperty(name)
set(name, value)                  # overloads: String, String[], double, int, boolean, arrays
getString/getDouble/getInt/getBoolean(name)
selection(name)                   # named geometry selections
```

`ModelEntity` alone has no `set/get`; tags/labels/names are `tag()`, `label(String)`,
`name()`, `active(boolean)`.

**Property names omit the `p:` prefix** used in the serialized XML: XML `p:data` =
API `set("data", ...)`. In `tree_properties` output you see API names.

### Type mapping (Python → Java)

| Property type | Pass |
|---|---|
| string expression | `"300[K]"` (str) |
| string array | `["1","1","1"]` (list of str) |
| int / int[] | `6` / `[1,2,3]` |
| double / double[] | `0.01` / `[0.1,0.2]` |
| boolean | `True`/`False` |
| string matrix | list of lists of str |

Never pass a bare `int` where Java expects `boolean` (JPype overload ambiguity) — the
server's `jcast` helper handles the common cases; for raw `java_eval` be explicit.

## Geometry / selections

```java
geom.create("r1", "Rectangle");  geom.feature("r1").set("size", new String[]{"1","2"});
geom.run();                      geom.getNDomains(), getNBoundaries(), getNEdges(), getNVertices()
geom.getBoundingBox()            // double[]{xmin,xmax,ymin,ymax[,zmin,zmax]}
geom.measure()                   // GeomMeasure: measure objects/entities
```

Entity selections in physics/mesh/results use a `LocalSelection` (entity numbers):
`feature("temp1").selection().set(new int[]{1,3})`. Geometry-level named selections use
`feature("dif1").selection("input").set(new String[]{"sq1"})`.

Entity dimensions: 3D -> 3 = domains, 2 = boundaries, 1 = edges, 0 = points;
2D -> 2 = domains, 1 = boundaries, 0 = points; 1D -> 1 = domains, 0 = points.

## Physics

```java
model.component("comp1").physics().create("ht", "HeatTransfer", "geom1");
model.physics("ht").create("temp1", "TemperatureBoundary", 1);   // 3rd arg = entity dim (int)
model.physics("ht").feature("temp1").selection().set(new int[]{1});
model.physics("ht").feature("temp1").set("T0", "400[K]");
```
Interface types come from `catalog_physics_interfaces` (e.g. `HeatTransfer`,
`SolidMechanics`, `LaminarFlow`, `Electrostatics`, `PressureAcoustics`,
`ElectromagneticWavesFrequencyDomain`, `DilutedSpecies`).

## Materials

```java
material().create("mat1", "Common");
material("mat1").propertyGroup("def").set("thermalconductivity", new String[]{"238[W/(m*K)]"});
material("mat1").propertyGroup("def").set("density", "2700[kg/m^3]");
```
Property group tags: `def` = Basic; others via `propertyGroup(tag)` from
`tree_children(path="materials/mat1")`.

## Mesh / study / results

```java
mesh().create("mesh1", "geom1");  mesh("mesh1").autoMeshSize(6);  mesh("mesh1").run();
study("std1").create("stat", "Stationary");  study("std1").run();
result().create("pg1", "PlotGroup3D");  result("pg1").create("surf1", "Surface");
result().export().create("img1", "Image");  result().export("img1").run();
```

Study steps auto-generate `model.sol`; `study.run()` is the fast path. Image filenames are
format-specific properties (`pngfilename`, `jpegfilename`, ...), not a generic `filename`.
Animation export uses `type` (`movie`/`imageseq`) and `movietype` (`gif`/`avi`/`webm`).

## Model paths (slash strings)

`/physics/ht`, `/mesh/mesh1`, `/study/std1`, `/result/pg1`, `/geometries/geom1`,
`/materials/mat1`, `/parameters`. Used by `setSolveFor(...)`, report features and the
`tree_*` tools (`tree_children(path="physics/ht")`).

## Useful tree tool mapping

| Task | Tool |
|---|---|
| list children of any node | `tree_children(path=...)` |
| dump subtree | `tree_dump(path=..., max_depth=2)` |
| read all properties | `tree_properties(path=...)` |
| read/write one property | `tree_get_property` / `tree_set_property` |
| read/write several | `tree_set_properties` |
| select entities on a node | `tree_selection_get` / `tree_selection_set` |
| escape hatch (run Python with the model) | `java_eval(code=...)` |

`java_eval` receives `model` (MPh model), `jm` (clientapi model) and `jcast`, `jset`,
`jget`, `jsonify` helpers; return JSON-serialisable data only.

## Common Java-side pitfalls

1. `set("size", ["1","1","1"])` needs a `String[]` — JPype converts a list of `str`.
2. Expressions carry units in square brackets: `"1[mm]"`, `"300[K]"`, `"1e4[W/m^2]"`.
3. Boolean arguments: pass Python `bool` **through `jcast`** in raw Java calls.
4. `feature().create(tag, type, dim)` third argument is an **int** dimension.
5. Empty selections produce "entity has no selection" at solve time, not at set time.
6. Tags are unique per container; reuse of a tag replaces/errors depending on node type.
7. `ResultFeature.getData(...)` returns raw plot arrays — large; prefer `result_*` tools
   that summarise or write files.
8. Everything runs headless: `ModelUtil.showPlots(false)`; image/animation export works
   without a GUI.
