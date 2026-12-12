"""MCP tools: results plotting (plot groups, plot features, rendered images).

Plotting in COMSOL is a two-level results tree:

* a **plot group** (``PlotGroup1D`` / ``PlotGroup2D`` / ``PlotGroup3D`` /
  ``PolarGroup`` / ``SmithGroup``) selects a dataset and owns plot features;
* a **plot feature** (``Surface``, ``Volume``, ``Slice``, ``Isosurface``,
  ``Contour``, ``ArrowSurface``, ``Streamline``, ``LineGraph``, ``Global`` ...)
  carries the plotted expression, color table, range, legend settings, ...
* some features are **attributes** (``Deform``, ``Height``, ``Filter``,
  ``Transparency``) and must be created *under* a plot feature (``parent=``).

Images are exported with COMSOL's ``Image`` export feature and validated with
Pillow (real pixel dimensions, not just file size).  The heavy lifting lives in
:mod:`comsol_mcp.core.plotting`, which is also used by the animation tools.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..core import plotting, workspace
from ..errors import ComsolMCPError, ExportError
from .common import App, add_tool, run_tool

_PLOT_GROUP_TYPES = list(plotting.PLOT_GROUP_TYPES)
_IMAGE_TYPES = ["png", "jpeg", "bmp", "eps", "gltf"]
_QUICK_TYPES = ["surface", "volume", "slice", "isosurface", "contour",
                "arrow_surface", "arrow_volume", "arrow_line", "streamline",
                "line", "point", "global", "surface2d", "contour2d", "arrow2d"]

#: Plot feature types verified to work when created directly in a plot group.
_GROUP_FEATURES = [
    "Surface", "Volume", "Slice", "Multislice", "Isosurface", "Contour",
    "ArrowSurface", "ArrowVolume", "ArrowLine", "ArrowPoint", "Streamline",
    "StreamlineMultislice", "Line", "Point", "Mesh", "Annotation",
    "TableArrow", "TableAnnotation", "LineGraph", "PointGraph", "Global",
    "Polarization", "SolutionArray", "RayTrajectories", "ParticleTrajectories",
]
#: Plot features that are attributes and require ``parent=<plot feature tag>``.
_ATTRIBUTE_FEATURES = ["Deform", "Height", "Filter", "Transparency",
                       "MaterialAppearance"]


def _artifact_dir(app: App, model: Any, kind: str = "plots") -> Path:
    """Create a timestamped artifact directory under the configured root."""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    name = workspace.sanitize(plotting.model_name(model))
    path = Path(app.settings.artifact_root) / name / f"{stamp}_{workspace.sanitize(kind)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def register(server, app: App) -> None:  # noqa: C901 - many small tools

    # ------------------------------------------------------------------
    # Discovery / creation
    # ------------------------------------------------------------------
    def plot_types() -> str:
        """List valid plot group types, plot feature types and quick-plot aliases.

        Use this before plot_group_create / plot_add_feature to pick valid type
        strings for COMSOL 6.4.  Attribute features (Deform, Height, Filter,
        Transparency) must be added with ``parent=<plot feature tag>``.
        """
        return run_tool(lambda: {
            "plot_group_types": _PLOT_GROUP_TYPES,
            "plot_feature_types": _GROUP_FEATURES,
            "attribute_feature_types": _ATTRIBUTE_FEATURES,
            "image_types": _IMAGE_TYPES,
            "quick_plot_types": _QUICK_TYPES,
            "notes": [
                "eps image export is 1D-only; gltf is 3D-only and COMSOL appends "
                "'.glb' to the requested filename.",
                "Plot features with vector expressions (ArrowSurface/ArrowVolume/Streamline) "
                "take comma-separated components, e.g. expr='u,v,w'.",
            ],
        })

    def plot_list(model: str | None = None) -> str:
        """List the plot groups (result features) in a model.

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            return {"plotgroups": plotting.list_plot_groups(m),
                    "model": plotting.model_name(m)}

        return run_tool(_run, context="Listing plot groups")

    def plot_features(plotgroup: str, model: str | None = None) -> str:
        """List the plot features (and their attributes) of one plot group.

        Args:
            plotgroup: plot group tag, e.g. ``"pg1"`` (see plot_list).
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            return {"plotgroup": plotgroup,
                    "features": plotting.list_plot_features(m, plotgroup),
                    "properties": plotting.get_plot_properties(m, plotgroup)["properties"]}

        return run_tool(_run, context=f"Listing plot features of '{plotgroup}'")

    def plot_group_create(plotgroup_type: str = "PlotGroup3D", *, tag: str | None = None,
                          dataset: str | None = None, title: str | None = None,
                          properties: dict[str, Any] | None = None,
                          model: str | None = None) -> str:
        """Create an empty plot group at the results root.

        Args:
            plotgroup_type: ``PlotGroup3D`` (default) | ``PlotGroup2D`` |
                ``PlotGroup1D`` | ``PolarGroup`` | ``SmithGroup``.
            tag: plot group tag (auto ``pg1``, ``pg2``... when omitted).
            dataset: dataset tag the group renders, e.g. ``"dset1"`` (default
                solution), ``"cpl1"`` (cut plane), ``"cln1"`` (cut line).  When
                omitted COMSOL uses the default solution dataset.
            title: plot title shown in the image / report.
            properties: extra plot-group properties, e.g.
                ``{"showlegends": "off", "title": "..."}``.
            model: model name/tag (None = current model).

        Example:
            plot_group_create("PlotGroup3D", tag="pgT", dataset="dset1",
                              title="Temperature (K)")
        """
        def _run():
            m = app.models.get(model)
            return plotting.create_plot_group(
                m, plotgroup_type, tag=tag, dataset=dataset, title=title,
                properties=properties)

        return run_tool(_run, context="Creating plot group")

    def plot_add_feature(plotgroup: str, feature_type: str, *, tag: str | None = None,
                         parent: str | None = None, expr: str | None = None,
                         properties: dict[str, Any] | None = None,
                         label: str | None = None,
                         model: str | None = None) -> str:
        """Add a plot feature (or an attribute) to a plot group.

        Args:
            plotgroup: target plot group tag (see plot_list).
            feature_type: COMSOL plot type, e.g. ``Surface``, ``Volume``,
                ``Slice``, ``Isosurface``, ``Contour``, ``ArrowSurface``,
                ``ArrowVolume``, ``ArrowLine``, ``Streamline``, ``Line``,
                ``Point``, ``Mesh``, ``LineGraph``, ``PointGraph``, ``Global``.
                Attributes ``Deform``/``Height``/``Filter``/``Transparency``
                require ``parent``.  See plot_types.
            tag: feature tag (auto e.g. ``surf1`` when omitted).
            parent: plot feature tag when adding an attribute (e.g. ``"surf1"``),
                or a nested path for deeper nodes (``"surf1/def1"``).
            expr: expression to plot.  Scalar e.g. ``"T"``, ``"ht.T"``, or
                vector components comma-separated ``"ht.dfluxx,ht.dfluxy,ht.dfluxz"``.
                Arbitrary COMSOL expressions incl. units might work, e.g.
                ``"T-293.15[K]"``.
            properties: extras such as ``colortable`` (``"Rainbow"``,
                ``"ThermalLight"``), ``colorlegend`` (on/off), ``unit``,
                ``rangecoloractive``/``rangecolormin``/``rangecolormax``,
                ``smooth``, ``title``.  Values may be strings or numbers.
            label: display label for the feature.
            model: model name/tag (None = current model).

        Example:
            plot_add_feature("pgT", "Surface", expr="T",
                             properties={"colortable": "ThermalLight"})
        """
        def _run():
            m = app.models.get(model)
            return plotting.add_plot_feature(
                m, plotgroup, feature_type, tag=tag, parent=parent,
                expression=expr, properties=properties, label=label)

        return run_tool(_run, context=f"Adding '{feature_type}' to '{plotgroup}'")

    def plot_set_properties(plotgroup: str, properties: dict[str, Any], *,
                            feature: str | None = None,
                            model: str | None = None) -> str:
        """Set properties on a plot group or on one of its plot features.

        Invalid property names return the complete list of available properties
        read live from the node (use plot_properties to inspect first).

        Args:
            plotgroup: plot group tag.
            properties: mapping of COMSOL property -> value, e.g.
                ``{"colortable": "Rainbow", "colorlegend": "on"}`` on a feature,
                or ``{"title": "My plot", "showlegends": "off"}`` on a group.
            feature: plot feature tag (or nested ``"surf1/def1"``).  When
                omitted the properties are set on the plot group itself.
            model: model name/tag (None = current model).

        Example:
            plot_set_properties("pg1", {"showlegends": "off", "title": "T [K]"})
            plot_set_properties("pg1", {"colortable": "ThermalLight"}, feature="surf1")
        """
        def _run():
            m = app.models.get(model)
            result = plotting.set_plot_properties(m, plotgroup, properties, feature=feature)
            # Keep the response compact: only echo the properties that changed
            # plus a few key styling ones.
            props = result.pop("properties", {})
            interesting = ("title", "expr", "colortable", "unit", "colorlegend",
                           "rangecoloractive", "rangecolormin", "rangecolormax",
                           "showlegends", "smooth", "color")
            result["readback"] = {k: props.get(k) for k in interesting if k in props}
            return result

        return run_tool(_run, context=f"Setting properties on plots/{plotgroup}")

    def plot_set_selection(plotgroup: str, feature: str, *,
                           entities: list[int] | None = None,
                           named: str | None = None,
                           all_entities: bool = False,
                           model: str | None = None) -> str:
        """Restrict a plot feature to specific geometry entities.

        Plot features default to "all entities".  For a 3D view that must show
        something inside a transparent outer volume, the opaque surface plot has
        to be limited to its own boundaries -- otherwise it hides the interior
        and every animation frame looks identical.

        Args:
            plotgroup: plot group tag, e.g. "pg3d".
            feature: plot feature tag inside the group, e.g. "surf1".
            entities: 1-based entity numbers (see geom_entity_info).
            named: component-level named selection tag (alternative to entities).
            all_entities: select every entity again (COMSOL default).
            model: model name/tag (None = current model).

        Example:
            plot_set_selection("pg3d", "surf1", entities=[4, 5, 6, 7])
        """
        def _run():
            m = app.models.get(model)
            return plotting.set_plot_selection(m, plotgroup, feature,
                                               entities=entities, named=named,
                                               all_entities=all_entities)
        return run_tool(_run, context=f"Selecting entities for plots/{plotgroup}/{feature}")

    def plot_properties(plotgroup: str, feature: str | None = None,
                        model: str | None = None) -> str:
        """Read all properties of a plot group or plot feature (JSON).

        Args:
            plotgroup: plot group tag.
            feature: plot feature tag or nested path; omit for the group itself.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            return plotting.get_plot_properties(m, plotgroup, feature=feature)

        return run_tool(_run, context="Reading plot properties")

    def plot_remove(plotgroup: str, feature: str | None = None,
                    model: str | None = None) -> str:
        """Remove a plot group entirely, or one plot feature/attribute.

        Args:
            plotgroup: plot group tag.
            feature: feature tag or nested path to remove; omit to remove the
                whole plot group.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            if feature:
                return plotting.remove_plot_feature(m, plotgroup, feature)
            return plotting.remove_plot_group(m, plotgroup)

        return run_tool(_run, context="Removing plot node")

    def plot_attach_dataset(plotgroup: str, dataset: str,
                            model: str | None = None) -> str:
        """Point an existing plot group at another dataset.

        Useful to re-render the same plot for a cut plane (``cpl1``), cut line
        (``cln1``), mesh dataset or a different solution.

        Args:
            plotgroup: plot group tag.
            dataset: dataset tag, e.g. ``"dset1"``, ``"cpl1"``, ``"cln1"``.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            return plotting.attach_dataset(m, plotgroup, dataset)

        return run_tool(_run, context=f"Attaching dataset '{dataset}'")

    def plot_run(plotgroup: str, feature: str | None = None,
                 model: str | None = None) -> str:
        """Render a plot group (or a single plot feature) and report timing.

        Rendering is needed before exporting images (though plot_export_image
        also triggers rendering automatically when COMSOL requires it).

        Args:
            plotgroup: plot group tag.
            feature: optional plot feature tag to render alone.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            return plotting.run_plot(m, plotgroup, feature=feature)

        return run_tool(_run, context=f"Rendering plot group '{plotgroup}'")

    def plot_export_image(plotgroup: str | None = None, *, path: str | None = None,
                          width: int | None = None, height: int | None = None,
                          unit: str = "px", dpi: int | None = None,
                          imagetype: str = "png", size: str | None = None,
                          background: str | None = None,
                          antialias: str | None = None,
                          plotgroups: list[str] | None = None,
                          model: str | None = None) -> str:
        """Render plot group(s) and export image file(s), validated with Pillow.

        Exports COMSOL's ``Image`` feature with the exact clientapi properties:
        ``plotgroup``, ``imagetype``, ``<type>filename`` (``pngfilename`` /
        ``jpegfilename`` / ``bmpfilename`` / ``epsfilename`` / ``gltffilename``),
        ``width``/``height`` (px when ``unit="px"``), ``unit``, ``resolution``
        (dpi), optional ``size`` preset, ``background``, ``antialias``.

        Args:
            plotgroup: single plot group tag to export (e.g. ``"pg1"``).
            path: output file path.  For a single plot group a ``.png``/``.jpg``
                path is used as-is; when omitted a unique path under
                ``<artifact_root>/<model>/<timestamp>_plots/`` is generated.
                For multiple plot groups this is treated as a directory.
            width: image width in px (default 1200).
            height: image height in px (default 900).
            unit: ``px`` (default) | ``mm`` | ``in``.
            dpi: optional COMSOL ``resolution`` property (e.g. 150).
            imagetype: ``png`` (default) | ``jpeg`` | ``bmp`` | ``eps`` | ``gltf``.
                eps only works for 1D plot groups; gltf is 3D-only and may not be
                produced in headless COMSOL 6.4.
            size: optional COMSOL size preset ``manualprint``/``manualweb``/
                ``current``/``presentation``; leave empty to honour width/height.
            background: ``current`` | ``color`` | ``transparent``.
            antialias: ``on`` | ``off``.
            plotgroups: export several plot groups in one call (list of tags);
                alternatively omit both ``plotgroup`` and ``plotgroups`` to
                export every plot group in the model.
            model: model name/tag (None = current model).

        Returns:
            For one group: ``{"path","size","width","height","format","valid",
            "plotgroup", ...}`` measured on the written file.  For several:
            ``{"images": [ ... ], "count", "directory"}``.
        """
        def _run():
            m = app.models.get(model)
            if plotgroups:
                targets = list(plotgroups)
            elif plotgroup:
                targets = [plotgroup]
            else:
                targets = [g["tag"] for g in plotting.list_plot_groups(m)]
                if not targets:
                    raise ComsolMCPError(
                        "No plot groups exist in this model.",
                        hint="Create one with plot_group_create or plot_quick first.",
                        code="no_plot_groups",
                    )
            single = len(targets) == 1
            directory = None
            if path:
                base = Path(path).expanduser()
                if not single and base.suffix:
                    base = base.parent
                directory = base
            if single:
                image = plotting.export_plot_image(
                    m, targets[0], path if path else None, width=width, height=height,
                    unit=unit, dpi=dpi, imagetype=imagetype, size=size,
                    background=background, antialias=antialias,
                    directory=directory or _artifact_dir(app, m, "plots"))
                if width and image.get("width") and int(image["width"]) != int(width):
                    image["dims_warning"] = (
                        f"requested width {width} but COMSOL produced {image['width']}; "
                        "check the 'size' preset / unit")
                return image
            directory = directory or _artifact_dir(app, m, "plots")
            directory = Path(directory).expanduser()
            directory.mkdir(parents=True, exist_ok=True)
            images = plotting.export_plot_images(
                m, targets, directory=directory, width=width, height=height,
                unit=unit, dpi=dpi, imagetype=imagetype, size=size,
                background=background, antialias=antialias)
            return {"images": images, "count": len(images),
                    "directory": str(directory)}

        return run_tool(_run, context="Exporting plot image")

    def plot_quick(expr: str, *, plot_type: str = "surface",
                   dataset: str | None = None, title: str | None = None,
                   colortable: str | None = None, width: int = 1200,
                   height: int = 900, imagetype: str = "png",
                   path: str | None = None, plotgroup: str | None = None,
                   model: str | None = None) -> str:
        """One-call plot: create group + feature, render, export a validated image.

        Args:
            expr: COMSOL expression to plot, e.g. ``"T"``, ``"ht.T"``,
                ``"u,v,w"`` (vector components comma-separated for arrows /
                streamlines).
            plot_type: ``surface`` (3D, default) | ``volume`` | ``slice`` |
                ``isosurface`` | ``contour`` | ``arrow_surface`` |
                ``arrow_volume`` | ``arrow_line`` | ``streamline`` | ``line`` |
                ``point`` | ``global`` | ``surface2d`` | ``contour2d`` |
                ``arrow2d``.
            dataset: dataset tag (e.g. ``"dset1"``, ``"cpl1"``, ``"cln1"``);
                COMSOL default solution dataset when omitted.
            title: plot title.
            colortable: color table, e.g. ``"Rainbow"``, ``"ThermalLight"``,
                ``"GrayScale"``, ``"Wave"``.
            width: image width px (default 1200).
            height: image height px (default 900).
            imagetype: ``png`` (default) | ``jpeg`` | ``bmp``.
            path: output image path (auto under artifact root when omitted).
            plotgroup: reuse this plot group tag instead of creating a new one.
            model: model name/tag (None = current model).

        Returns:
            ``{"ok", "plotgroup", "feature", "plot_type", "path", "size",
            "width", "height", "format", "valid"}``.

        Example:
            plot_quick("T", plot_type="surface", colortable="ThermalLight",
                       title="Temperature")
        """
        def _run():
            m = app.models.get(model)
            default_dir = _artifact_dir(app, m, "plots")
            target = path
            if not target:
                ext = plotting.IMAGE_SUFFIXES.get(str(imagetype).lower(), ".png")
                target = str(workspace.unique_path(
                    default_dir, f"{plot_type}_{time.strftime('%H%M%S')}", ext))
            return plotting.plot_quick(
                m, expr, plot_type=plot_type, dataset=dataset, width=width,
                height=height, imagetype=imagetype, colortable=colortable,
                title=title, plotgroup=plotgroup, path=target, directory=default_dir)

        return run_tool(_run, context=f"Quick plot '{expr}'")

    def plot_export_plot_data(plotgroup: str, *, feature: str | None = None,
                              path: str | None = None, max_points: int = 20000,
                              model: str | None = None) -> str:
        """Export the raw rendered data vectors of a plot feature to CSV.

        COMSOL returns the data it renders per feature: for a ``LineGraph`` the
        y-values (data type ``"Height"``), for a 3D ``Surface`` the expression
        values (``"Color"``).  The CSV has one column per data vector (header =
        data type name).  This complements ``result_export_data`` (Data export
        feature, owned by the results tools).

        Args:
            plotgroup: plot group tag to read data from.
            feature: plot feature tag (defaults to the first feature).
            path: output CSV path (auto under artifact root when omitted).
            max_points: cap values written per column.
            model: model name/tag (None = current model).

        Returns:
            ``{"path","size","rows","columns","headers","feature","data_types"}``.
        """
        def _run():
            m = app.models.get(model)
            default_dir = _artifact_dir(app, m, "plotdata")
            target = path
            if not target:
                target = str(workspace.unique_path(
                    default_dir, f"{plotgroup}_data", ".csv"))
            return plotting.export_plot_data_csv(
                m, plotgroup, target, feature=feature, max_points=max_points)

        return run_tool(_run, context=f"Exporting plot data of '{plotgroup}'")

    # --- registration ---------------------------------------------------
    add_tool(server, plot_types)
    add_tool(server, plot_list)
    add_tool(server, plot_features)
    add_tool(server, plot_group_create)
    add_tool(server, plot_add_feature)
    add_tool(server, plot_set_properties)
    add_tool(server, plot_set_selection)
    add_tool(server, plot_properties)
    add_tool(server, plot_remove)
    add_tool(server, plot_attach_dataset)
    add_tool(server, plot_run)
    add_tool(server, plot_export_image)
    add_tool(server, plot_quick)
    add_tool(server, plot_export_plot_data)
