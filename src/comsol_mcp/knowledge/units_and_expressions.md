# Units and Expressions Guide

COMSOL expressions are typed: a number without a unit is interpreted in the model's
unit system (SI by default, sometimes the property's own unit). Almost every bug in
model building traces back to a missing or wrong unit.

## Writing quantities

```
"0.1[m]"            length (also "100[mm]", "10[cm]")
"300[K]"            temperature; "27[degC]" is allowed and converted internally
"1e4[W/m^2]"        heat flux
"45[W/(m*K)]"       thermal conductivity
"500[J/(kg*K)]"     heat capacity
"200[GPa]"          Young's modulus = 200e9 Pa
"1.5[Pa*s]"         dynamic viscosity (= "1.5[Pa·s]")
"850[kg/m^3]"       density
"50[Hz]"            frequency; "2[GHz]", "500[nm]" (wavelength)
"1e6[1/s]"          rate
```

Syntax rules:

* Units go in **square brackets** directly after the number: `10[mm]`, not `10 mm`.
* Compound units use `*`, `/`, `^`: `[W/(m^2*K)]`, `[m^3/s]`, `[N*m]`.
* SI prefixes are supported inside brackets: `mm`, `um`, `nm`, `kPa`, `GPa`, `mS/cm`,
  `nF`, `MHz`, `GHz`, ...
* Angles: `90[deg]` (plain `90` is radians). Use `pi` for π.
* Percent: write `0.5` for 50 % unless the property is documented as percent.
* `if(condition, value_if_true, value_if_false)` for switches; comparisons use `==`,
  `<`, `>`, `<=`, `>=`, `&&`, `||`.
* Functions: `sqrt`, `exp`, `log`, `log10`, `abs`, `sin`, `cos`, `tan`, `atan2`, `min`,
  `max`, `mod`, `floor`, `ceil`, `besselj`, `erf`, `step`.

## Time, frequency and parameter lists

| Context | Expression |
|---|---|
| Transient times `tlist` | `"range(0,0.1,10)"` (start, step, stop) |
| Explicit times | `"0 0.5 1 2 5 10"` (space-separated) or `{"range(0,0.5,5)"}` |
| Frequency `plist` | `"range(100,50,2000)"` |
| Log frequency | `"10^range(2,0.1,4)"` |
| Parametric `plist` | `"range(0.05,0.01,0.1)"` (with `punit="m"` if needed) |
| Eigenvalues `neigs` | integer count, plus optional `shift` |

`range(a, step, b)` is inclusive of `b` when it lands exactly; the number of points is
`floor((b-a)/step)+1`. For a non-uniform sweep use an explicit list of values.

## Parameters vs variables vs functions

| Node | Tool | Scope |
|---|---|---|
| Parameters | `parameter_set` / `parameter_list` | global constants, evaluated once; **preferred** for design variables |
| Variables | `variable_set` / `variable_list` | expressions that may depend on position/field (e.g. `T`) |
| Functions | `function_create` / `function_list` | interpolation, analytic, piecewise functions |
| Selections | `selection_create` | named entity sets |

Use parameters (`L`, `T0`, `q0`, `k0`) in every geometry/physics property so the model is
parametric by construction. Parameters can reference other parameters (`L2 = L/2`).

## Unit systems and outputs

* Model unit system is SI (base units m, kg, s, A, K, mol, cd) unless changed.
* Geometry `lengthUnit` can be `m`, `cm`, `mm` — but feature property expressions still
  accept their own units; mixing a mm-unit geometry with `[m]` sizes is a classic
  1000× error. Set the geometry length unit deliberately and keep sizes in the same unit.
* Result expressions return values in SI base units unless you request a unit:
  `T[degC]`, `solid.disp[mm]`, `p[kPa]`. Evaluation tools report units where known.
* Table/CSV exports write values in the requested unit (or SI). Convert in the export
  expression if the user expects a specific unit.

## Dimensional-analysis checklist

1. Geometry sizes and displacements: same unit family (m vs mm).
2. Material properties: correct units (conductivity W/(m·K), viscosity Pa·s,
   permittivity relative 1, permeability relative 1).
3. BCs: heat flux `[W/m^2]` for boundaries, volume source `[W/m^3]` for domains;
   inlet velocity `[m/s]`; pressure `[Pa]`.
4. Time/frequency lists: type `range(...)` for step/stop values; units allowed inside
   `range(0[ms],100[ms],1[s])` only in contexts that accept units (time list accepts
   plain numbers in the model time unit).
5. Evaluate a known limit (uniform T, uniform flow) to catch factor-of-2/π errors.

## Common unit mistakes

| Mistake | Consequence |
|---|---|
| `"0.1"` meaning 0.1 mm in a mm-unit geometry vs 0.1 m in SI | 1000× too large/small |
| Thermal conductivity entered as density-like number | wrong time scale or absurd temperatures |
| Frequency in rad/s vs Hz (`omega = 2*pi*f`) | shifted resonances |
| Missing `[deg]` for rotations in expressions | tiny/incorrect rotations |
| Heat flux given as total power (W) instead of W/m² | wrong magnitude by area factor |
| Percent value 5 instead of 0.05 | 100× too strong source |
| Using `T` in a parameter (parameters are evaluated before the solution) | undefined variable; use a variable or a function instead |
