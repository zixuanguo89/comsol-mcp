# Physics Guide — Interfaces, Boundary Conditions and Couplings

Physics interfaces define the equations solved on a set of domains; their features
define domain properties (sources, material overrides) and boundary/edge/point conditions.
Feature types are **interface-specific**, so discovery matters:
`catalog_physics_interfaces(dimension="3", query="heat")` lists interface types and
`catalog_physics_features(interface="HeatTransfer", dimension="3")` lists valid features.

## Creating an interface

```
phys_add(type="HeatTransfer", geom="geom1", tag="ht")          # 3D/2D
phys_add(type="SolidMechanics", geom="geom1")                  # tag auto-generated
phys_add(type="LaminarFlow", geom="geom1")                     # fluid
```

* `type` must be one of the 932 interface types in COMSOL 6.4. Invalid types return the
  closest catalog matches — read the error.
* The geometry tag is required when a component has more than one geometry sequence.
* An interface automatically solves on all domains of the component geometry unless you
  restrict it (`phys_set_interface_property` or feature-level selections).
* `phys_list`, `phys_features(interface=...)`, `phys_get_selection` inspect the tree.

## Creating features and boundary conditions

```
phys_add_feature(interface="ht", feature_type="HeatFluxBoundary", entity_dim=2,
                 selection=[6], properties={"q0": "1e4[W/m^2]"})
phys_add_feature(interface="solid", feature_type="Fixed", entity_dim=2, selection=[1])
```

* `entity_dim` is the **spatial dimension of the selection**, not a count:
  3D: 3 = domains, 2 = boundaries, 1 = edges, 0 = points; 2D: 2 = domains, 1 = boundaries,
  0 = points; 1D: 1 = domains, 0 = points.
* `selection` is a list of integer entity numbers from `geom_entity_info`, or the string
  `"all"`; assign a named selection with `named_selection="sel1"` or `all_entities=True`. Omit selection for domain-wide features that
  default to "all domains".
* Some features create sub-features (e.g. `ConvectiveCooling` has a velocity field
  sub-node); pass `parent="fc1"` to `phys_add_feature` or use `tree_create` on the model path.

## Ergonomic BC aliases (`phys_add_bc`)

The intended fast path for the most common conditions:
`phys_add_bc(interface="ht", bc="temperature", selection=[1], properties={"T0": "400[K]"})`
(alias → real COMSOL feature + property names):

| Interface | Alias | COMSOL feature | Main properties |
|---|---|---|---|
| HeatTransfer | `temperature` | `TemperatureBoundary` | `T0` |
| HeatTransfer | `heat_flux` | `HeatFluxBoundary` | `q0_input` (inward flux) |
| HeatTransfer | `convection` | `HeatFluxBoundary` (convective) | `h`, `Text` |
| HeatTransfer | `radiation` | `SurfaceToAmbientRadiation` | `epsilon_rad`, `Tamb` |
| HeatTransfer | `insulation` | `ThermalInsulation` | – |
| HeatTransfer | `heat_source` | `HeatSource` | `Q0` [W/m³] |
| HeatTransfer | `initial` | initial values feature | `Tinit` |
| SolidMechanics | `fixed` | `Fixed` | – |
| SolidMechanics | `prescribed_displacement` | `Displacement2` | `U0` vector |
| SolidMechanics | `roller` | `Roller` | – |
| SolidMechanics | `boundary_load` | `BoundaryLoad` | `F` vector [N/m²] |
| SolidMechanics | `body_load` | `BodyLoad` | `F` vector [N/m³] |
| LaminarFlow | `inlet` | `InletBoundary` | `U0in` [m/s] |
| LaminarFlow | `outlet` | `OutletBoundary` | `p0` [Pa] |
| LaminarFlow | `wall` | `WallBC` | `BoundaryCondition` (NoSlip default) |
| Electrostatics | `ground` | `Ground` | – |
| Electrostatics | `electric_potential` | `ElectricPotential` | `V0` [V] |
| Electrostatics | `surface_charge` | `SurfaceChargeDensity` | `rhoqs` [C/m²] |
| PressureAcoustics | `sound_hard` | `SoundHard` | – |
| PressureAcoustics | `pressure` | `PressureBoundary` | `p0` |
| EM waves | `pec` | `PerfectElectricConductor` | – |
| EM waves | `port` | `Port` | `PortName`, `Pin` |
| DilutedSpecies | `concentration` | `ConcentrationBoundary` | `c0` |

If an alias is not mapped, pass the raw COMSOL feature type as `bc`, or use
`phys_add_feature` with the exact type from `catalog_physics_features`. Property names are the client-API names shown by
`phys_properties(interface=..., feature=...)` (the `p:` prefix is *not* used).

## Solver-dependent variable names (used in expressions/results)

| Physics | Dependent variables / common outputs |
|---|---|
| HeatTransfer | `T`, `ht.ntflux` (normal heat flux), `ht.dTdx` |
| SolidMechanics | `u`, `v`, `w`, `solid.disp`, `solid.mises`, `solid.epxx` |
| LaminarFlow | `u`, `v`, `w`, `p`, `spf.U` (velocity magnitude) |
| Electrostatics | `V`, `es.normE`, `es.D` |
| ElectricCurrents | `V`, `ec.normJ` |
| PressureAcoustics | `acpr.p_t`, `acpr.I` |
| ElectromagneticWaves | `emw.Ex`, `emw.normE`, `emw.S11` (with ports) |
| DilutedSpecies | `c`, `tds.c` |
| PorousMediaFlowDarcy | `p`, `dl.U` |

The exact names are in the model tree: `tree_children(path="physics/ht")` and
`tree_dump(path="physics/ht")` show fields and their identifiers.

## Interface vs feature properties

* **Interface-level** settings (physics property nodes) often hold discretization order,
  stabilization, reference values. Use `phys_interface_properties` /
  `phys_set_interface_property`.
* **Feature-level** properties are set with `phys_set_property`. Invalid property names
  return the available property list — use `phys_properties` to discover them.

## Multiphysics couplings

After adding the contributing interfaces, couple them with
`multiphysics_add(type=..., tag=...)`. Common couplings in COMSOL 6.4:

| Coupling | Interfaces |
|---|---|
| `ThermalExpansion` / `ThermalStress` | SolidMechanics + HeatTransfer |
| `FluidStructureInteraction` (or `FluidSolidInteraction`) | LaminarFlow + SolidMechanics |
| `NonIsothermalFlow` (or `ConjugateHeatTransfer`) | LaminarFlow/TurbulentFlow + HeatTransfer |
| `ElectromagneticHeatSource` | ElectromagneticWaves + HeatTransfer |
| `JouleHeating` (or `ElectromagneticHeating`) | ElectricCurrents/InductionCurrents + HeatTransfer |
| `Thermoacoustics` | PressureAcoustics + HeatTransfer |
| `TransportOfDilutedSpecies` | flow + DilutedSpecies |
| `Piezoelectricity` | SolidMechanics + Electrostatics |
| `AcousticStructureInteraction` | PressureAcoustics + SolidMechanics |

Because coupling type strings differ between versions, `multiphysics_add` validates
against the live COMSOL and reports the available list on failure. Always add material
data that the coupling needs (e.g. thermal expansion coefficient for thermal stress).

## Validation

* `model_problems` — COMSOL-reported problems across the model (missing selections,
  undefined variables, license issues). Fix everything it reports before solving.
* Empty selection errors ("Entity has no selection"): the boundary/domain set is empty.
  Check `geom_entity_info` numbers and re-assign with `phys_set_selection`.
* Undefined variable errors: usually a parameter typo or a material property missing from
  the material's property group. `tree_dump` on the material shows which properties exist.
