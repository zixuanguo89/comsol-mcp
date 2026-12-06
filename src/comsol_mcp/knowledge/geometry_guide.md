# Geometry Guide

The geometry is a **sequence of feature operations** inside a component. Tools create
features, set their properties/selection inputs, and then build the sequence. After the
build, COMSOL numbers the resulting entities: domains (dim 3 in 3D), boundaries/faces
(dim 2), edges (dim 1), points (dim 0).

## Creating a geometry sequence

* `geom_create(geometry="geom1", dimension=3)` adds a geometry sequence.
  `model_create(dimension=3)` already creates `geom1`.
* Allowed dimensions: `3` (3D), `2` (2D planar), `2` axisymmetric, `1` (1D).
  Geometry `lengthUnit` defaults to meters; set it explicitly if the model uses mm/cm.
* `geom_list` shows sequences and their entity counts; `geom_stats` reports
  domains/boundaries/edges/vertices, bounding box and spatial dimension.

## Primitives

`geom_primitive(kind=..., tag=..., size=..., pos=..., r=..., h=..., properties={...})`
covers the common solids/surfaces with ergonomic size/position arguments:

| Type | Key properties (expressions with units) |
|---|---|
| `Block` | `size` `["Lx","Ly","Lz"]`, `pos` `["x","y","z"]` |
| `Cylinder` | `r`, `h`, `pos`, `axis` `["0","0","1"]` |
| `Sphere` | `r`, `pos` |
| `Cone` | `r1`, `r2`, `h`, `pos`, `axis` |
| `Torus` | `R`, `r` (major/minor radius), `pos`, `axis` |
| `Pyramid`, `Hexahedron`, `Tetrahedron` | point/vertex data or `size`/`pos` |
| `Rectangle` (2D) | `size` `["W","H"]`, `pos` `["x","y"]` |
| `Circle` (2D) | `r`, `pos` |
| `Ellipse` (2D) | `a`, `b`, `pos`, `rot` |
| `Interval` (1D) | `interval` `["left","right"]` |
| `Point` | `p` `["x","y"]`, plus optional `r` |

Generic creation: `geom_add(feature_type="WorkPlane", properties={...})` accepts any
type string from `catalog_geometry_features(dimension="3")` (128 types in 6.4) and
passes `properties` through. Use `geom_get_properties` / `geom_set_properties` for nodes
the ergonomic tools do not cover.

## Booleans and transforms

* `geom_boolean(operation="Difference", input=["blk1"], subtract=["cyl1"], keep=False)`
  — `Difference` subtracts `subtract` from `input`; `Union` takes `input` (list of
  objects), `Intersection` takes `input` + `formula` when needed; `Partition` uses
  `input` + `formula`. Set `keep=True` to keep the contributing objects.
* `geom_transform(operation="Move", objects=["blk1"], displ=["0.1[m]","0","0"])`
  — `Move` (`displ`), `Rotate` (`rot`, `pos`, `axis`), `Scale` (`factor`),
  `Mirror` (`pos`, `axis`), `Array` (`size`, `displ`), `Copy`.
* `geom_extrude`, `geom_revolve`, `geom_sweep`, `geom_loft` build 3D from 2D geometry.
  They reference a work plane or 2D objects by name.
* `geom_workplane` starts a work plane (2D sketch inside a 3D sequence); then add
  `Rectangle`/`Circle` and extrude/revolve with `input` = work-plane objects.
* Boolean results are new objects; reference objects by **tag** (`blk1`), not by label.

## Building and inspecting

1. `geom_build()` builds the whole sequence; `geom_build(upto="blk1")` builds up to one feature.
2. `geom_stats` → domain/boundary/edge/point counts and bounding box.
3. `geom_entity_info(entity_dim=2)` → per-boundary information (centroid, area, bounding
   box). This is the reliable way to pick boundaries for boundary conditions. Use
   `filter_bbox=[xmin,ymin,zmin,xmax,ymax,zmax]` to select entities by position.
4. `geom_measure(entity_dim=3, entities=[...])` → volume; entity_dim=2 → area;
   entity_dim=1 → length. Units are SI (m³, m², m).
5. `geom_validate` → COMSOL geometry problems (self-intersections,
   slivers, invalid objects); `model_problems` lists every model-level problem. Fix
   before meshing.

## Entity numbering pitfalls

* Numbers are assigned **after** a successful build and include construction geometry
  unless filtered. A boundary "2" in one build can be "4" after another feature is added
  in front of it — re-check after geometry changes.
* 3D: interior domain boundaries are shared; an interior interface has one boundary
  number used by BCs on both sides. 2D: boundaries are edges; a rectangle has 4.
* Use `geom_entity_info` filters (e.g. entities whose centroid has `z == 0`) rather than
  guessing numbers. For repeated entity sets, create named selections with
  `selection_create` and reference them by tag in physics.
* Axisymmetric 2D models: the axis is the boundary at `r = 0`; do not put flux/inlet
  BCs there (COMSOL adds an implicit axial symmetry).

## Selection features inside the geometry

Geometry-level selection features (`BoxSelection`, `BallSelection`,
`CylinderSelection`, `DiskSelection`, `AdjacentSelection`, `ExplicitSelection`,
`Union/Intersection/Difference/Complement/LogicalExpressionSelection`) create named
geometry selections. `geom_selection_actions` creates them and returns the matched entity
numbers, which is handy for choosing BC entities programmatically.

## Import and export

* `geom_import(filename="...step")` imports STEP/IGES/DXF/STL/CAD. For
  assemblies and healed geometry, prefer STEP; STL imports as a mesh-based surface
  (treat as a boundary representation, not a solid).
* `geom_export(export_type="stl", path="...stl")` — types: `stl`, `stlbin`, `vtk`,
  `dxf`, `iges`, `step`, `acis`, `3mf`. Export success = file exists with non-zero size.
* After import, run `geom_build`, then `geom_validate`. Imports may need
  `DeleteSmallFaces`/`DeleteShortEdges`/`Repair` features and/or `ConvertToSolid`.

## Practical tips

* Keep geometry expressions parametric (`L`, `R`, `t`) so sweeps are one `parameter_set`
  away; do not hard-code numbers in features.
* Build from large to small: base solid first, then cuts and fillets last (fillet after
  boolean operations avoids topology surprises).
* Very thin gaps/slivers will destroy mesh quality. Use `Thicken`/`Midsurface` for thin
  structures or scale the model (mm instead of m) so numbers stay well-conditioned.
* A 2D model of a 3D structure is often a valid engineering approximation — cheaper and
  more robust for parametric studies.
