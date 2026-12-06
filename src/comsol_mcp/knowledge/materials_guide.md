# Materials Guide

Materials supply the physical properties (thermal conductivity, density, viscosity,
permittivity, Young's modulus, ...) that the physics interfaces reference. In COMSOL 6.4
a material node contains one or more **property groups**; the standard group tag is `def`
("Basic"). Properties are expressions with units, and they can depend on temperature,
pressure or field variables.

## Two ways to get a material

### 1. Search and add from the installed material library (preferred)

```
mat_library_search(query="copper")
mat_add(name="Copper", selection=[1])           # exact library name -> material node
```

* The server ships a catalog extracted from the installed COMSOL material libraries
  (`mat_library_list`, `mat_library_search`, `mat_library_categories`).
* `mat_add` adds a material node linked to the library and assigns it to the given
  domains (selection entities of dimension 3 in 3D, 2 in 2D).
* Library names are exact strings (`"Copper"`, `"Silicon"`, `"Water, liquid"`,
  `"Air"`, `"Structural steel"`); `mat_library_search` returns exact names.
* If `mat_add` cannot find the name it reports close matches — use those, do not guess.

### 2. Create a manual material (for custom/unknown materials)

```
mat_create(name="My alloy", tag="mat1",
           properties={"density":"7800[kg/m^3]",
                       "thermalconductivity":"45[W/(m*K)]",
                       "heatcapacity":"500[J/(kg*K)]",
                       "youngsmodulus":"200[GPa]",
                       "poissonsratio":"0.3"},
           selection=[1])
```

Manual materials use `materialType="Common"` by default. Property names are the
**client-API names** without spaces/underscores: `density`, `thermalconductivity`,
`heatcapacity`, `youngsmodulus`, `poissonsratio`, `electricalconductivity`,
`relativepermittivity`, `relativepermeability`, `dynamicviscosity`, ...
`mat_properties` lists the actual property names of an existing material node, which is
the reliable way to learn them.

## Common property names by physics

| Physics | Properties (client-API name) |
|---|---|
| Heat transfer | `thermalconductivity` [W/(m·K)], `density` [kg/m³], `heatcapacity` [J/(kg·K)], `thermalexpansioncoefficient` [1/K] |
| Solid mechanics | `youngsmodulus` [Pa], `poissonsratio`, `density`, `thermalexpansioncoefficient`, `soundspeed` |
| Laminar flow | `density`, `dynamicviscosity` [Pa·s] (or `kinematicviscosity` [m²/s]) |
| Acoustics | `density`, `soundspeed` [m/s] (or `bulkmodulus`) |
| Electrostatics | `relativepermittivity`, `electricalconductivity` |
| Currents / magnetics | `electricalconductivity` [S/m], `relativepermeability`, `relativepermittivity` |
| Wave optics | `refractiveindex` (real), `epsilonr`, `mur`, `n` (complex refractive index) |
| Species transport | `diffusioncoefficient` [m²/s] |

Missing property = solver error ("Property ... not defined in material"). Set it on the
material or override it on the physics feature (e.g. a `HeatSource` expression).

## Temperature-/field-dependent properties

Property values are expressions and may reference model variables:

```
"thermalconductivity": "k0*(1+alpha*(T-293.15[K]))"
```
with `k0`, `alpha` defined via `parameter_set`. Use `if(cond, a, b)`, `exp()`, `sqrt()`,
`T` (temperature) etc. Keep units consistent; a bare number means the property's
default unit (usually SI), which is a common source of 1000× errors.

## Assigning materials to geometry

* `mat_assign(tag="mat1", entities=[1,2,3])` for explicit domain numbers.
* `mat_assign(tag="mat1", named="sel1")` (or `all_domains=True`) for named selections.
* `mat_get_selection(tag="mat1")` verifies the assignment.
* `mat_list` shows all material nodes with type, label and selections.
* Overlapping materials: later assignment wins; a domain with **no** material uses
  physics defaults (often air/vacuum-like literal values) — always check.

## Layered / special materials

* `LayeredMaterial`, `LayeredMaterialStack`, `Link`, `Switch` and `External` material
  types exist in COMSOL 6.4; they are rarely needed in a first model. Use `tree_create`
  under `materials` with the exact type and set properties via `tree_set_property`.
* For thin shells/membranes use a `Solid`/`Shell`-compatible material and the Shell
  interface's own thickness settings instead of a layered material.

## Practical tips

* Verify with `mat_properties(tag="mat1")` after adding — the actual values may be
  functions of temperature (library materials use `T`-dependent expressions).
* A material can be assigned before or after physics creation; the physics feature
  references the material through the "Material" property, not by tag. Keep one material
  per domain unless modelling composites.
* Units are enforced by COMSOL. `"45[W/(m*K)]"` and `"45[W/(m*K)]"` vs `"0.045[W/(cm*K)]"`
  are both fine; a bare `"45"` for conductivity is treated in the property's unit.
* For multi-physics, one material usually covers all properties; a single "Copper" node
  supplies `k`, `rho`, `Cp`, `E`, `nu`, `sigma`, ... to every interface.
* When a material name is ambiguous across libraries, `mat_add` may pick the first exact
  match; check `mat_library_list(library=...)` / the returned node to confirm.
