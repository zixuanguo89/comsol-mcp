# Plotting and Image Export Guide

Plots in COMSOL are **plot groups** (`PlotGroup1D/2D/3D/PolarGroup/SmithGroup`) that
contain plot **features** (`Surface`, `Volume`, `Contour`, `Slice`, `Isosurface`,
`ArrowSurface`, `LineGraph`, `PointGraph`, `Global`, `Streamline`, `Deform`, ...).
Each plot group is bound to a dataset (`dset1` by default) and renders off-screen.

## Creating a plot

```
plot_group_create(plotgroup_type="PlotGroup3D", tag="pgT", dataset="dset1",
                  title="Temperature")
plot_add_feature("pgT", "Surface", expr="T",
                 properties={"colortable": "ThermalLight"})
plot_run("pgT")
```

* `plot_list` / `plot_features` inspect existing groups; `plot_set_properties` changes
  expressions/colour tables/units/titles; `plot_remove` deletes.
* For 1D line plots: `PlotGroup1D` + `LineGraph` (expression vs. x/arc length/time).
  For global variables over time: `Global` feature (expression vs. solution parameter).
* For parameters/time: use a dataset whose solution axis is the sweep (default solution
  dataset covers all stored solutions).
* `plot_quick("T", plot_type="surface")` does create-or-reuse + render + PNG export in
  one call — the fastest path for "show me the result". `plot_type` values:
  `surface`, `volume`, `slice`, `isosurface`, `contour`, `arrow_surface`,
  `arrow_volume`, `arrow_line`, `streamline`, `line`, `point`, `global`,
  `surface2d`, `contour2d`, `arrow2d`.

## Plot feature properties

The usual properties (`plot_set_properties` passes them through as client-API names):

| Property | Meaning |
|---|---|
| `expr` | expression (or `expr` array for multiple) |
| `unit` | display unit (e.g. `degC`, `mm`) |
| `colortable` | colour table name (`ThermalLight`, `Rainbow`, `Wave`, ...) |
| `colorlegend`, `colorbar` | legend on/off |
| `title`, `titletype` | plot title (auto/manual/custom) |
| `smooth`, `resolution` | rendering quality |
| `wireframe`, `edges` | show element edges |
| `heightscale`, `deform` | deformation scaling for structural plots |
| `rangecoloractive`, `rangemin`, `rangemax` | manual colour range |
| `elementorder` | plot data order |
| `scene`, `view` | camera/view settings |

Discover actual names with `tree_properties(path="results/pg1/surf1")` — plot features
are normal model nodes.

## Exporting images

`plot_export_image(plotgroup="pg1", path="...png", width=1600, height=1200)` creates
a COMSOL Image export feature and runs it. Exact underlying properties (COMSOL 6.4):

| Property | Values |
|---|---|
| `plotgroup` | plot group tag |
| `imagetype` | `png` (default) \| `jpeg` \| `bmp` \| `eps` (1D only) \| `gltf` (3D only) |
| `<type>filename` | `pngfilename`, `jpegfilename`, `bmpfilename`, `epsfilename`, `gltffilename` |
| `width`, `height` | pixel size when `unit=px` |
| `unit` | `px` \| `mm` \| `in` |
| `size` | `current` \| `manualprint` \| `manualweb` \| `presentation` |
| `resolution` | dpi (default 96) |
| `background` | `color` \| `current` \| `transparent`; `customcolor` = double[3] |
| `antialias`, `highprecisioncolor` | `on`/`off` |
| `options1d/2d/3d`, `axes1d/2d`, `legend*`, `title*`, `logo*` | `on`/`off` |
| `lockratio` | keep aspect ratio |
| `qualityactive`, `quantitylevel` | JPEG quality |

Recommended defaults for reports: `width=1600, height=1200, unit="px"`,
`background="color"`, `antialias="on"`. The tool verifies the PNG with Pillow and returns
the real pixel dimensions and file size — a 0-byte or 1×1 image means the plot group was
empty (wrong dataset/expression, or plot not run).

## View and camera

`plot_set_properties` can set view-related properties, or use `tree_set_property` on the
plot group's `view` node. For 3D: `view`, `camera`, `zoom`, `scene` (rotation via
`theta`/`alpha`/`phi` angles). For turntable animations, vary the view angles between
frames (see `animation_guide`).

Tip: COMSOL auto-fits the camera; for repeated comparable images lock the view
(`zoom`/`zoomactive`) so the scale does not jump between frames.

## Plotting checklist

1. Plot groups need a **completed solution** in their dataset — solve first.
2. The expression must be defined for the dataset's physics (e.g. `T` only for
   heat-transfer solutions).
3. For 3D surface plots of volumetric fields, use `Surface` (boundary surface) or
   `Slice`/`Volume` for interior data.
4. Export an image of each plot group you created; file size > ~5 KB is a good sign the
   rendering worked.
5. Return the absolute path(s) plus a one-line description of what the image shows.

## Common issues

| Symptom | Cause / fix |
|---|---|
| Image 0 bytes / tiny | plot group not run, or empty expression/dataset |
| "Plot group has no data" | dataset tag wrong or solution removed |
| All-white image | camera/background or empty selection filter |
| Colours saturated | range too narrow; set `rangemin`/`rangemax` |
| Different scale between frames | lock view/range before animation |
| Export unsupported type | eps only 1D, gltf only 3D; default to png |
