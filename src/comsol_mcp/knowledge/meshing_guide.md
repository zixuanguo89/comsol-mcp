# Meshing Guide

The mesh discretises the geometry into finite elements. Every study needs a mesh; its
size controls both accuracy and run time (roughly element count ^ 1–2 for direct
solvers). For iterative modelling keep meshes coarse, refine only for the final run.

## Mesh sequence basics

```
mesh_create_sequence(geometry="geom1", tag="mesh1")
mesh_auto_size(size=6)           # 1 = extremely fine ... 9 = extremely coarse
mesh_build()                     # generate the mesh
mesh_stats()                     # element/vertex counts, quality, types
```

* `mesh_list` shows sequences and whether the mesh is complete.
* One mesh sequence can serve several physics interfaces; different geometries need
  separate sequences.
* `mesh_auto_size(size=6)` is a good starting point for 3D; use 4–5 only when fields
  need resolution (waves, boundary layers, thin gaps).
* `mesh_set_size(hmax="0.01[m]", hmin="...", hgrad="1.3", hcurve="0.3")` overrides the
  global size feature; `mesh_set_size` also accepts per-domain controls via
  `mesh_add_feature(feature_type="Size", selection=[...], properties={...})`.

## Element types

| Situation | Element type | Tool |
|---|---|---|
| 3D arbitrary geometry | tetrahedra | `mesh_free_tet` / `mesh_add_feature(feature_type="FreeTet")` |
| 2D arbitrary geometry | triangles | `mesh_free_tri` |
| 3D swept/extruded solids | hexahedra | `mesh_sweep` on source faces, needs a mapped source mesh |
| 2D structured rectangles | quadrilaterals | `mesh_mapped` |
| Boundary layers (CFD/heat) | prisms/layers | `mesh_boundary_layers` |
| 1D | edges/intervals | default |

Mesh feature types are discoverable with `catalog_mesh_features(dimension="3")`
(43 types in COMSOL 6.4): `FreeTet`, `FreeTri`, `FreeQuad`, `FreeHex`, `Map`, `Sweep`,
`Distribution`, `Size`, `SizeExpression`, `BndLayer`, `BndLayerProp`, `CornerRefinement`,
`Refine`, `Adapt`, `Copy`, `Import`, `Convert`, `DeleteEntities`, ...

## Boundary layers (CFD / conjugate heat transfer)

```
mesh_boundary_layers(boundaries=[1,2], layers=5, stretching=1.2,
                     thickness="0.002[m]")
```

First-layer thickness should match the expected boundary-layer thickness (estimate from
Re). Use `BndLayerProp` for per-boundary first-layer thickness. Without boundary layers a
laminar-flow solution will be badly under-resolved at walls.

## Quality and statistics

* `mesh_stats` returns number of elements, vertices, minimum/mean/max quality and
  element types. Quality measures: skewness/volume. Minimum quality > 0.1 is usually
  acceptable; < 0.01 warns about sliver elements.
* `mesh_element_counts` gives elements per domain/boundary when available.
* Poor quality almost always originates in the geometry: tiny edges, near-tangent faces,
  sliver faces from booleans. Fix geometry (defeaturing, `DeleteSmallFaces`,
  `DeleteShortEdges`, better fillets) instead of forcing the mesh smaller.
* `mesh_quality` / `mesh_export` (formats: comsol, nastran, vtu, stl, 3mf) help
  inspect and share the mesh.

## Common failures and fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| Mesh generation failed | invalid geometry | `geom_validate`, `model_problems`; repair/defeature |
| "Empty selection" | mesh size/control feature selected nothing | re-check `geom_entity_info`; use named selections |
| Element count ~0 | sequence has no `FreeTet/FreTri` feature (auto mesh disabled) | `mesh_add_feature(type="FreeTet")`, then build |
| Solve: "out of memory" | mesh too fine | coarse auto size, fewer cores, larger hmax |
| Solve: "singular matrix" | often under-constrained physics, but coarse mesh can hide it | refine locally, check physics selections/reference values |
| 3D mesh takes very long | auto size too fine or many small features | coarsen, remove small features, use symmetry |
| Boundary layer causes inverted elements | first layer too thick for surface mesh | reduce layer thickness/number, add corner refinement |

## Mesh convergence (recommended for real results)

1. Solve with auto size 6, evaluate the quantity of interest.
2. Refine (5, then 4), re-solve, compare.
3. Stop when the change is < 2–5 %. Report the mesh used.

For quick MCP answers, a single reasonably fine mesh plus a note about convergence is
acceptable; do not silently present mesh-dependent results as converged.

## Useful rules of thumb

* Heat transfer: 4–8 elements across the thermal boundary layer (or temperature gradient
  length scale); 2nd-order elements are default.
* Acoustics/EM waves: at least 5–6 second-order elements per wavelength (`h < c/(6 f)`).
* Structural stress concentrations: local refinement at fillets/contact edges; use
  quadratic elements (default).
* 2D models: 5–10× cheaper than 3D; prefer them for sweeps.
