"""MCP tools: file export (mesh, geometry, model, plot data, touchstone) and
COMSOL report generation.

Two COMSOL concepts are wrapped here:

* **Model-file export tools** — ``mesh().export()`` / ``geometry().export()``
  objects configured by properties/``setType`` and then written with
  ``mesh.export(path)`` / ``geom.export(path)``; plus ``model.save()`` for
  ``.mph`` and Java (``.java``) model dumps.
* **Result export features** — ``model.result().export().create(tag, type)``
  with fixed types (``Image``, ``Animation``, ``Data``, ``Table``, ``Plot``,
  ``Touchstone``, ``Mesh``).  Image export lives in ``plot_tools``; this module
  covers ``Plot`` / ``Touchstone`` feature creation plus generic listing.
* **Reports** — ``model.result().report().create(tag, "Report")`` with
  ``format`` ``html`` | ``docx`` (``pdf`` is NOT supported by the 6.4
  clientapi), content ``Section`` children and ``report.run()``.

All writes are validated on disk (existence + byte size); output paths default
into the configured artifact root.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..core import workspace
from ..core.jutil import jcast, jget, jprops, jset, label_of, tags_of, type_of
from ..errors import ComsolMCPError, ExportError, NodeNotFoundError
from .common import App, add_tool, run_tool

#: Mesh export types accepted by COMSOL 6.4 ``MeshExport.set("type", ...)``.
MESH_EXPORT_TYPES = ["nativebin", "nativeascii", "stlbin", "stlascii",
                     "nastran", "3mf", "plybin", "plyascii", "sectionwise"]
#: Geometry export types accepted by COMSOL 6.4 ``GeomExport.setType(...)``.
GEOM_EXPORT_TYPES = ["stlbin", "stlascii", "step", "iges", "nativebin",
                     "nativeascii", "parasolidbin", "parasolidascii",
                     "acisbin", "acisascii"]
MESH_TYPE_ALIASES = {"stl": "stlbin", "stltext": "stlascii", "vtu": "vtu",
                     "comsol": "nativebin", "mphbin": "nativebin",
                     "mphtxt": "nativeascii", "nas": "nastran"}
GEOM_TYPE_ALIASES = {"stl": "stlbin", "stp": "step", "igs": "iges",
                     "step": "step", "sat": "acisascii", "sab": "acisbin"}
MESH_SUFFIXES = {"nativebin": ".mphbin", "nativeascii": ".mphtxt",
                 "stlbin": ".stl", "stlascii": ".stl", "nastran": ".nas",
                 "3mf": ".3mf", "plybin": ".ply", "plyascii": ".ply",
                 "sectionwise": ".txt"}
GEOM_SUFFIXES = {"stlbin": ".stl", "stlascii": ".stl", "step": ".step",
                 "iges": ".igs", "nativebin": ".mphbin", "nativeascii": ".mphtxt",
                 "parasolidbin": ".x_b", "parasolidascii": ".x_t",
                 "acisbin": ".sab", "acisascii": ".sat"}
REPORT_FORMATS = ["html", "docx"]
REPORT_ROOT_SECTIONS = ["Section", "TitlePage", "TitleSlide", "SectionSlide",
                        "TableOfContents"]
REPORT_CONTENT_TYPES = ["PlotGroup", "Table", "DerivedValues", "Mesh", "Geometry",
                        "Physics", "Study", "Parameter", "Graphics", "Heading",
                        "Text", "StringDataField", "DoubleDataField",
                        "IntegerDataField", "BooleanDataField", "DataSet",
                        "Material", "Model", "Variables", "Functions",
                        "TableOfContents"]


def _artifact_dir(app: App, model: Any, kind: str) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    try:
        name = str(model.name())
    except Exception:
        name = "model"
    path = Path(app.settings.artifact_root) / workspace.sanitize(name) / \
        f"{stamp}_{workspace.sanitize(kind)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_path(path: str | None, directory: Path, stem: str, ext: str) -> Path:
    if path:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = Path.cwd() / target
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    return workspace.unique_path(directory, stem, ext)


def _file_info(path: Path) -> dict:
    return {"path": str(path), "exists": path.exists(),
            "size": path.stat().st_size if path.exists() else 0}


def _get_child(node: Any, tag: str) -> Any:
    """Resolve a child node by tag from a report/export feature node."""
    for accessor in (lambda: node.feature(tag), lambda: node.feature().get(tag)):
        try:
            return accessor()
        except Exception:
            continue
    return None


def _get_results_export(model_java: Any, tag: str) -> Any:
    exports = model_java.result().export()
    for accessor in (lambda: exports.get(tag), lambda: exports(tag)):
        try:
            return accessor()
        except Exception:
            continue
    raise NodeNotFoundError(f"exports/{tag}",
                            hint=f"Result exports in this model: {tags_of(exports)}. "
                                 "Use export_list to inspect.")


def _get_report(model_java: Any, tag: str) -> Any:
    reports = model_java.result().report()
    for accessor in (lambda: reports.get(tag), lambda: reports(tag)):
        try:
            return accessor()
        except Exception:
            continue
    raise NodeNotFoundError(f"reports/{tag}",
                            hint=f"Reports in this model: {tags_of(reports)}. "
                                 "Use report_list to inspect.")


def register(server, app: App) -> None:  # noqa: C901 - many small tools

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------
    def export_types() -> str:
        """List file-export formats supported by COMSOL 6.4 (mesh, geometry, model).

        ``vtu`` is NOT accepted by COMSOL 6.4's clientapi MeshExport in live
        testing; use ``nativeascii``/``stlbin``/``nastran``/``3mf`` instead.
        """
        return run_tool(lambda: {
            "mesh_export_types": MESH_EXPORT_TYPES,
            "geometry_export_types": GEOM_EXPORT_TYPES,
            "model_formats": ["mph", "java"],
            "result_export_types": ["Image", "Animation", "Data", "Table",
                                    "Plot", "Touchstone", "Mesh", "RadiationPattern"],
            "image_types": ["png", "jpeg", "bmp", "eps", "gltf"],
            "report_formats": REPORT_FORMATS,
            "notes": [
                "Mesh 'vtu' is rejected by COMSOL 6.4 clientapi; documented as unsupported.",
                "Geometry export type strings: stlbin/stlascii/step/iges/nativebin/"
                "nativeascii/parasolidbin/parasolidascii/acisbin/acisascii.",
            ],
        })

    def export_list(model: str | None = None) -> str:
        """List result export features and available mesh/geometry export tools.

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            exports = jm.result().export()
            items = []
            for tag in tags_of(exports):
                node = _get_any(exports, tag)
                if node is None:
                    continue
                items.append({"tag": tag, "label": label_of(node),
                              "type": type_of(node)})
            meshes = [str(t) for t in tags_of(jm.mesh())]
            geoms = [str(t) for t in tags_of(jm.geom())]
            reports = []
            rlist = jm.result().report()
            for tag in tags_of(rlist):
                node = _get_any(rlist, tag)
                reports.append({"tag": str(tag), "label": label_of(node) if node else "",
                                "type": type_of(node) if node else ""})
            return {
                "model": str(m.name()),
                "result_exports": items,
                "meshes": meshes,
                "geometries": geoms,
                "reports": reports,
                "mesh_export_types": MESH_EXPORT_TYPES,
                "geometry_export_types": GEOM_EXPORT_TYPES,
            }

        return run_tool(_run, context="Listing exports")

    # ------------------------------------------------------------------
    # Mesh / geometry / model file export
    # ------------------------------------------------------------------
    def export_mesh(tag: str = "mesh1", *, type: str = "stl",
                    path: str | None = None, component: str | None = None,
                    selection: list[int] | None = None,
                    stl_format: str | None = None,
                    model: str | None = None) -> str:
        """Export a mesh to a file (STL, Nastran, 3MF, PLY, COMSOL native).

        Uses COMSOL's mesh export tool: sets ``type``, optional ``stlformat``
        and selection, then calls ``mesh.export(path)``.  The file is validated
        on disk (existence and byte size).

        Args:
            tag: mesh tag (default ``"mesh1"``; see export_list for tags).
            type: ``stl``/``stlbin`` (default), ``stlascii``, ``nastran``,
                ``3mf``, ``plybin``, ``plyascii``, ``nativebin`` (.mphbin),
                ``nativeascii`` (.mphtxt), ``sectionwise``.  ``vtu`` is not
                supported by COMSOL 6.4 clientapi.
            path: output file path (auto under artifact root when omitted).
            component: component tag owning the mesh; when omitted the model-level
                ``mesh(tag)`` accessor is tried first, then each component.
            selection: optional entity numbers to export (e.g. domain numbers).
                Omit for the whole mesh.
            stl_format: optional ``"binary"``/``"text"`` STL flavour.
            model: model name/tag (None = current model).

        Example:
            export_mesh("mesh1", type="stl", path="C:/out/mesh.stl")
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            mesh_node = None
            candidates = []
            if component:
                candidates.append(lambda: jm.component(component).mesh(tag))
            candidates.append(lambda: jm.mesh(tag))
            errors = []
            for candidate in candidates:
                try:
                    mesh_node = candidate()
                    break
                except Exception as exc:  # noqa: BLE001 - try next accessor
                    errors.append(str(exc).splitlines()[-1][:120])
            if mesh_node is None:
                available = []
                try:
                    available = [str(t) for t in tags_of(jm.mesh())]
                except Exception:
                    pass
                for comp_tag in tags_of(jm.component()):
                    try:
                        available += [f"{comp_tag}/{t}" for t in
                                      tags_of(jm.component(str(comp_tag)).mesh())]
                    except Exception:
                        continue
                raise ComsolMCPError(
                    f"Mesh '{tag}' was not found.",
                    hint=f"Meshes in this model: {available}. Errors: {errors}",
                    code="mesh_not_found")
            canonical = MESH_TYPE_ALIASES.get(str(type).lower(), str(type).lower())
            if canonical == "vtu":
                raise ComsolMCPError(
                    "Mesh export type 'vtu' is not supported by COMSOL 6.4 clientapi.",
                    hint=f"Supported mesh types: {MESH_EXPORT_TYPES}. "
                         "Use 'nativeascii' (.mphtxt) or 'stlbin' instead.",
                    code="unsupported_export_type")
            if canonical not in MESH_EXPORT_TYPES:
                raise ComsolMCPError(
                    f"Unsupported mesh export type '{type}'.",
                    hint=f"Supported mesh types: {MESH_EXPORT_TYPES}.",
                    code="unsupported_export_type")
            target = _resolve_path(path, _artifact_dir(app, m, "meshexport"),
                                   f"mesh_{workspace.sanitize(tag)}",
                                   MESH_SUFFIXES.get(canonical, ".dat"))
            export_tool = mesh_node.export()
            jset(export_tool, "type", canonical)
            if stl_format:
                jset(export_tool, "stlformat", str(stl_format))
            if selection:
                try:
                    export_tool.selection().set(jcast([int(e) for e in selection]))
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Could not set mesh export selection {selection}: {exc}",
                        hint="Mesh export selection uses domain entity numbers; "
                             "omit it to export the whole mesh.",
                        code="selection_error") from exc
            jset(export_tool, "filename", str(target))
            try:
                returned = mesh_node.export(str(target))
            except Exception as exc:
                raise ExportError(
                    f"Mesh export failed: {exc}",
                    hint="Check the mesh is built (mesh_run) and the export type "
                         "is supported by your COMSOL license/modules.") from exc
            info = _file_info(target)
            if not info["exists"]:
                # COMSOL may have appended an extension; look for siblings.
                matches = sorted(target.parent.glob(target.stem + ".*"))
                if matches:
                    info = _file_info(matches[0])
            if not info["exists"] or not info["size"]:
                raise ExportError(
                    f"COMSOL did not write the mesh file (returned {returned!r}).",
                    hint="Check the mesh export type and that the mesh exists.")
            info.update({"type": canonical, "mesh": tag,
                         "returned": str(returned) if returned is not None else None})
            return info

        return run_tool(_run, context=f"Exporting mesh '{tag}'")

    def export_geometry(type: str = "stl", *, tag: str = "geom1",
                        path: str | None = None, component: str = "comp1",
                        selection: list[int] | None = None,
                        model: str | None = None) -> str:
        """Export a finalized geometry to STL, STEP, IGES, Parasolid, ACIS or native.

        Uses COMSOL's geometry export tool: ``setType(...)`` then
        ``geom.export(path)``.  The file is validated on disk.

        Args:
            type: ``stl``/``stlbin`` (default), ``stlascii``, ``step``, ``iges``,
                ``parasolidbin`` (.x_b), ``parasolidascii`` (.x_t), ``acisbin``
                (.sab), ``acisascii`` (.sat), ``nativebin`` (.mphbin),
                ``nativeascii`` (.mphtxt).
            tag: geometry sequence tag (default ``"geom1"``).
            path: output file path (auto under artifact root when omitted).
            component: component owning the geometry (default ``"comp1"``).
            selection: optional geometry object numbers to export; omit for all.
            model: model name/tag (None = current model).

        Notes:
            STEP/IGES/Parasolid/ACIS need the CAD Import Module or a CAD
            LiveLink license; STL and native formats work with the base
            installation.  STL exports the boundary surface of the geometry.

        Example:
            export_geometry("step", path="C:/out/part.step")
            export_geometry("stl", path="C:/out/part.stl")
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            try:
                geom_node = jm.component(component).geom(tag)
            except Exception as exc:
                geoms = [str(t) for t in tags_of(jm.geom())]
                raise ComsolMCPError(
                    f"Geometry '{tag}' in component '{component}' was not found.",
                    hint=f"Geometries in this model: {geoms}. Error: {exc}",
                    code="geometry_not_found") from exc
            canonical = GEOM_TYPE_ALIASES.get(str(type).lower(), str(type).lower())
            if canonical not in GEOM_EXPORT_TYPES:
                raise ComsolMCPError(
                    f"Unsupported geometry export type '{type}'.",
                    hint=f"Supported types: {GEOM_EXPORT_TYPES}. "
                         "Note: 'vtk', '3mf' and 'dxf' are not accepted by "
                         "COMSOL 6.4's GeomExport.setType().",
                    code="unsupported_export_type")
            target = _resolve_path(path, _artifact_dir(app, m, "geomexport"),
                                   f"geom_{workspace.sanitize(tag)}",
                                   GEOM_SUFFIXES.get(canonical, ".dat"))
            export_tool = geom_node.export()
            try:
                export_tool.setType(canonical)
            except Exception as exc:
                valid = []
                for candidate in GEOM_EXPORT_TYPES:
                    try:
                        export_tool.setType(candidate)
                        valid.append(candidate)
                    except Exception:
                        continue
                try:
                    export_tool.setType(canonical)
                except Exception:
                    pass
                raise ComsolMCPError(
                    f"Geometry export type '{canonical}' rejected: {exc}",
                    hint=f"Valid geometry export types here: {valid or GEOM_EXPORT_TYPES}.",
                    code="unsupported_export_type") from exc
            if selection:
                try:
                    export_tool.selection().set(jcast([int(e) for e in selection]))
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Could not set geometry export selection {selection}: {exc}",
                        hint="Geometry export selection uses geometry object numbers.",
                        code="selection_error") from exc
            try:
                returned = geom_node.export(str(target))
            except Exception as exc:
                raise ExportError(
                    f"Geometry export failed: {exc}",
                    hint="Build the geometry first (geom_build). For STEP/IGES "
                         "check that the CAD Import Module license is available.") from exc
            info = _file_info(target)
            if not info["exists"]:
                matches = sorted(target.parent.glob(target.stem + ".*"))
                if matches:
                    info = _file_info(matches[0])
            if not info["exists"] or not info["size"]:
                raise ExportError(
                    f"COMSOL did not write the geometry file (returned {returned!r}).",
                    hint="Check geometry build status and the export type.")
            info.update({"type": canonical, "geometry": tag, "component": component,
                         "returned": str(returned) if returned is not None else None})
            return info

        return run_tool(_run, context=f"Exporting geometry '{tag}'")

    def export_model_file(path: str | None = None, model: str | None = None) -> str:
        """Save the model as a COMSOL ``.mph`` file and report the written size.

        Args:
            path: output .mph path (auto under ``<model_root>/exports/`` when
                omitted).
            model: model name/tag (None = current model).

        Returns:
            ``{"path","size","exists","format":"mph"}``.
        """
        def _run():
            m = app.models.get(model)
            target = _resolve_path(path, _artifact_dir(app, m, "modelexport"),
                                   workspace.sanitize(str(m.name())), ".mph")
            try:
                m.java.save(str(target))
            except Exception as exc:
                raise ExportError(f"Saving model failed: {exc}") from exc
            info = _file_info(target)
            if not info["exists"]:
                raise ExportError("COMSOL reported save success but the file is missing.")
            info["format"] = "mph"
            return info

        return run_tool(_run, context="Saving model file")

    def export_model_java(path: str | None = None,
                          model: str | None = None) -> str:
        """Export the model as a COMSOL Java model file (``.java`` source).

        Verified live in COMSOL 6.4: ``model.java.save(path, "java")`` writes a
        compilable Java class that rebuilds the model (a few KB; does not contain
        the solution data).  Use ``export_model_file`` for a full ``.mph``.

        Args:
            path: output ``.java`` path (auto under artifact root when omitted).
            model: model name/tag (None = current model).

        Returns:
            ``{"path","size","exists","format":"java"}``.
        """
        def _run():
            m = app.models.get(model)
            target = _resolve_path(path, _artifact_dir(app, m, "modelexport"),
                                   workspace.sanitize(str(m.name())) + "_model", ".java")
            try:
                m.java.save(str(target), "java")
            except Exception as exc:
                raise ExportError(
                    f"Java model export failed: {exc}",
                    hint="COMSOL 6.4 supports model.save(path, 'java'); if this "
                         "fails use export_model_file (mph) instead.") from exc
            info = _file_info(target)
            if not info["exists"]:
                raise ExportError("COMSOL did not write the Java model file.")
            info["format"] = "java"
            try:  # small preview so the agent can verify it is Java source
                info["first_line"] = target.read_text(encoding="utf-8", errors="replace") \
                    .splitlines()[0][:120]
            except Exception:
                pass
            return info

        return run_tool(_run, context="Exporting Java model file")

    def export_plot(tag: str = "plot1", *, plotgroup: str | None = None,
                    path: str | None = None, properties: dict[str, Any] | None = None,
                    run: bool = True, model: str | None = None) -> str:
        """Create (optionally run) a result ``Plot`` export feature.

        The ``Plot`` export writes a plot group's raw data file.  Available
        properties are returned so agents can discover the exact ones for their
        COMSOL version; property names can be passed via ``properties``.

        Args:
            tag: export feature tag.
            plotgroup: plot group tag to export (e.g. ``"pg1"``).
            path: output file path; when given it is set with the first accepted
                filename property (``filename`` / ``plotfilename``).
            properties: extra properties for the export feature.
            run: run the export immediately (default True).
            model: model name/tag (None = current model).

        Returns:
            ``{"tag", "type", "properties", "ran", "path", "size", "exists"}``.
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            exports = jm.result().export()
            try:
                node = exports.create(tag, "Plot")
            except Exception as exc:
                raise ExportError(
                    f"Could not create Plot export feature '{tag}': {exc}",
                    hint="Use export_list to see existing exports. "
                         "'Plot' export may be unavailable in this COMSOL version.") from exc
            if plotgroup:
                jset(node, "plotgroup", plotgroup)
            target = None
            if path:
                target = _resolve_path(path, _artifact_dir(app, m, "plotexport"),
                                       tag, ".txt")
                for prop in ("filename", "plotfilename"):
                    try:
                        jset(node, prop, str(target))
                        break
                    except Exception:
                        continue
            for name, value in dict(properties or {}).items():
                jset(node, name, value)
            props = jprops(node)
            result: dict[str, Any] = {"tag": tag, "type": "Plot", "properties": props}
            if run:
                try:
                    node.run()
                    result["ran"] = True
                except Exception as exc:
                    raise ExportError(
                        f"Plot export run failed: {exc}",
                        hint="Check that the plot group exists and has rendered data. "
                             f"Available properties: {sorted(props)}") from exc
            if target is not None:
                info = _file_info(target)
                if not info["exists"]:
                    matches = sorted(target.parent.glob(target.stem + ".*"))
                    if matches:
                        info = _file_info(matches[0])
                result.update(info)
            return result

        return run_tool(_run, context="Creating Plot export")

    def export_touchstone(tag: str = "touch1", *, path: str | None = None,
                          plotgroup: str | None = None,
                          properties: dict[str, Any] | None = None,
                          run: bool = True,
                          model: str | None = None) -> str:
        """Create (optionally run) a ``Touchstone`` (S-parameter) export feature.

        Touchstone export is only meaningful for RF models with S-parameters
        (``ElectromagneticWaves``/``Electrical Circuit`` terminals).  Creating
        the feature works on any model; running it requires such a model.

        Args:
            tag: export feature tag.
            path: output Touchstone path; tried with the filename properties of
                the feature (``filename`` / ``touchstonefilename``).
            plotgroup: optional plot group tag to bind.
            properties: extra properties, e.g. ``{"touchstoneversion": "1.0"}``,
                ``{"referenceimpedance": "50[ohm]"}``, ``{"smatrix": "..."}``.
            run: run the export immediately (default True).
            model: model name/tag (None = current model).

        Returns:
            ``{"tag", "type", "properties", "ran", "path", "size", "exists"}``.
        """
        def _run():
            m = app.models.get(model)
            exports = m.java.result().export()
            try:
                node = exports.create(tag, "Touchstone")
            except Exception as exc:
                raise ExportError(
                    f"Could not create Touchstone export '{tag}': {exc}",
                    hint="Check licensed modules with capabilities; Touchstone "
                         "export needs RF/Circuit functionality.") from exc
            if plotgroup:
                try:
                    jset(node, "plotgroup", plotgroup)
                except Exception:
                    pass
            target = None
            if path:
                target = _resolve_path(path, _artifact_dir(app, m, "touchstone"),
                                       tag, ".s1p")
                for prop in ("filename", "touchstonefilename"):
                    try:
                        jset(node, prop, str(target))
                        break
                    except Exception:
                        continue
            for name, value in dict(properties or {}).items():
                jset(node, name, value)
            props = jprops(node)
            result: dict[str, Any] = {"tag": tag, "type": "Touchstone",
                                      "properties": props}
            if run:
                try:
                    node.run()
                    result["ran"] = True
                except Exception as exc:
                    raise ExportError(
                        f"Touchstone export run failed: {exc}",
                        hint="Touchstone export requires a solved RF model with "
                             "S-parameters; on non-RF models only creation works. "
                             f"Available properties: {sorted(props)}") from exc
            if target is not None:
                result.update(_file_info(target))
            return result

        return run_tool(_run, context="Creating Touchstone export")

    def export_remove(tag: str, model: str | None = None) -> str:
        """Remove a result export feature (Image/Plot/Touchstone/...).

        Args:
            tag: result export feature tag.
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            exports = m.java.result().export()
            try:
                exports.remove(tag)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Could not remove export '{tag}': {exc}",
                    hint=f"Existing exports: {tags_of(exports)}.",
                    code="export_not_found") from exc
            return {"removed": tag, "remaining": [str(t) for t in tags_of(exports)]}

        return run_tool(_run, context="Removing export feature")

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------
    def report_list(model: str | None = None) -> str:
        """List report features (Report/Presentation/Template) in the model.

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            reports = m.java.result().report()
            items = []
            for tag in tags_of(reports):
                node = _get_any(reports, tag)
                item: dict[str, Any] = {"tag": str(tag)}
                if node is not None:
                    item["label"] = label_of(node)
                    item["type"] = type_of(node)
                    for prop in ("format", "filename", "template", "status"):
                        try:
                            item[prop] = jget(node, prop)
                        except Exception:
                            pass
                items.append(item)
            return {"reports": items}

        return run_tool(_run, context="Listing reports")

    def report_create(tag: str = "rpt1", *, report_type: str = "Report",
                      template: str | None = "default", format: str = "html",
                      title: str | None = None,
                      model: str | None = None) -> str:
        """Create a report feature and configure its output template/format.

        COMSOL 6.4 facts discovered live: the ``template`` property accepts only
        ``"default"`` or ``"custom"`` (the old ``brief``/``intermediate``/
        ``complete`` names are NOT valid), and a ``Report`` supports only
        ``format`` = ``html`` or ``docx`` (PDF is not available through the
        clientapi).  Add content with report_add_section / report_add_content,
        then write the file with report_generate.

        Args:
            tag: report tag (default ``"rpt1"``).
            report_type: ``Report`` (default) | ``Presentation`` | ``Template``.
            template: ``"default"`` (default) or ``"custom"`` (with an imported
                template file).  Ignored for Presentation/Template nodes.
            format: ``html`` (default) | ``docx`` for Report; Presentation uses
                ``pptx``.  Can be overridden in report_generate.
            title: optional title; creates a TitlePage content node carrying it.
            model: model name/tag (None = current model).

        Returns:
            ``{"tag", "label", "type", "format", "template", "title_node"}``.
        """
        def _run():
            m = app.models.get(model)
            report_list_node = m.java.result().report()
            try:
                node = report_list_node.create(tag, report_type)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Could not create report '{tag}' ({report_type}): {exc}",
                    hint="Valid report types in COMSOL 6.4: Report, Presentation, Template.",
                    code="report_create_failed") from exc
            if template and str(report_type).lower() == "report":
                try:
                    jset(node, "template", template)
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Invalid report template '{template}': {exc}",
                        hint="COMSOL 6.4 accepts template='default' or 'custom'. "
                             "The brief/intermediate/complete templates of older "
                             "versions are not available through the clientapi.",
                        code="invalid_report_template") from exc
            if format:
                try:
                    jset(node, "format", format)
                except Exception:
                    pass  # report_generate retries with a valid format
            title_tag = None
            if title:
                try:
                    title_node = node.create("titlepage", "TitlePage")
                    jset(title_node, "title", title)
                    title_tag = "titlepage"
                except Exception:
                    pass
            result = {"tag": tag, "label": label_of(node), "type": type_of(node),
                      "title_node": title_tag}
            for prop in ("format", "template", "filename"):
                try:
                    result[prop] = jget(node, prop)
                except Exception:
                    pass
            return result

        return run_tool(_run, context="Creating report")

    def report_add_section(report: str = "rpt1", *,
                           section_type: str = "Section",
                           heading: str | None = None,
                           tag: str | None = None,
                           model: str | None = None) -> str:
        """Add a top-level report section node (Section/TitlePage/TableOfContents).

        Args:
            report: report tag (see report_list).
            section_type: ``Section`` (default, a content container) |
                ``TitlePage`` | ``TitleSlide`` | ``SectionSlide`` |
                ``TableOfContents``.
            heading: section heading / page title.
            tag: node tag (auto e.g. ``sec1`` when omitted).
            model: model name/tag (None = current model).

        Returns:
            ``{"tag", "label", "type", "report"}``.
        """
        def _run():
            m = app.models.get(model)
            rnode = _get_report(m.java, report)
            if section_type not in REPORT_ROOT_SECTIONS:
                raise ComsolMCPError(
                    f"'{section_type}' is not a valid top-level report section type.",
                    hint=f"Use one of: {REPORT_ROOT_SECTIONS}. Use "
                         "report_add_content to add content (plots, mesh, tables) "
                         "inside a Section.",
                    code="invalid_section_type")
            existing = tags_of(rnode.feature()) if hasattr(rnode, "feature") else []
            new_tag = tag
            if not new_tag:
                prefix = {"Section": "sec", "TitlePage": "tp",
                          "TitleSlide": "tls", "SectionSlide": "sls",
                          "TableOfContents": "toc"}.get(section_type, "sec")
                index = 1
                while f"{prefix}{index}" in existing:
                    index += 1
                new_tag = f"{prefix}{index}"
            try:
                node = rnode.create(new_tag, section_type)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Could not create '{section_type}' in report '{report}': {exc}",
                    hint=f"Existing report nodes: {existing}.",
                    code="report_section_failed") from exc
            if heading:
                for prop in ("heading", "title"):
                    try:
                        jset(node, prop, heading)
                        break
                    except Exception:
                        continue
            return {"tag": new_tag, "label": label_of(node), "type": type_of(node),
                    "report": report, "heading": heading}

        return run_tool(_run, context="Adding report section")

    def report_add_content(report: str = "rpt1", section: str = "sec1", *,
                           content_type: str = "PlotGroup",
                           tag: str | None = None,
                           noderef: str | None = None,
                           text: str | None = None,
                           properties: dict[str, Any] | None = None,
                           model: str | None = None) -> str:
        """Add a content node (plot, mesh, table, text, ...) inside a Section.

        Content nodes reference existing model nodes through their ``noderef``
        property (verified live: PlotGroup, Mesh, Geometry, Physics, Study,
        Parameter, Table, DerivedValues all accept ``noderef``).

        Args:
            report: report tag.
            section: target section tag (see report_add_section).
            content_type: ``PlotGroup`` (e.g. insert a rendered plot) |
                ``Table`` | ``DerivedValues`` | ``Mesh`` | ``Geometry`` |
                ``Physics`` | ``Study`` | ``Parameter`` | ``Graphics`` |
                ``Heading`` | ``Text`` | ``StringDataField`` | ``DataSet`` |
                ``Material`` | ``Model`` | ``Variables`` | ``Functions``.
            tag: content node tag (auto when omitted).
            noderef: tag of the referenced node inside the model, e.g. ``"pg1"``
                for a PlotGroup, ``"mesh1"`` for Mesh, ``"geom1"`` for Geometry,
                ``"ht"`` for Physics, ``"std1"`` for Study.
            text: text content for ``Text`` nodes (sets the ``text`` property).
            properties: extra properties to set on the content node (e.g.
                ``{"caption": "Temperature", "imagetype": "png"}``).
            model: model name/tag (None = current model).

        Returns:
            ``{"tag", "label", "type", "report", "section", "noderef"}``.
        """
        def _run():
            m = app.models.get(model)
            rnode = _get_report(m.java, report)
            sec_node = _get_child(rnode, section)
            if sec_node is None:
                raise ComsolMCPError(
                    f"Section '{section}' was not found in report '{report}'.",
                    hint=f"Report nodes: {[str(t) for t in tags_of(rnode.feature())]}. "
                         "Create it with report_add_section.",
                    code="section_not_found")
            if content_type not in REPORT_CONTENT_TYPES:
                raise ComsolMCPError(
                    f"'{content_type}' is not a known report content type.",
                    hint=f"Common content types: {REPORT_CONTENT_TYPES}.",
                    code="invalid_content_type")
            existing = [str(t) for t in tags_of(sec_node.feature())] \
                if hasattr(sec_node, "feature") else []
            new_tag = tag
            if not new_tag:
                prefix = str(content_type).lower()[:4] or "node"
                index = 1
                while f"{prefix}{index}" in existing:
                    index += 1
                new_tag = f"{prefix}{index}"
            try:
                node = sec_node.create(new_tag, content_type)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Could not create '{content_type}' in section '{section}': {exc}",
                    hint=f"Existing content nodes: {existing}. Some types are only "
                         "valid in certain report/section contexts.",
                    code="report_content_failed") from exc
            applied: list[str] = []
            if noderef:
                try:
                    jset(node, "noderef", noderef)
                    applied.append("noderef")
                except Exception as exc:
                    raise ComsolMCPError(
                        f"'{content_type}' does not accept noderef '{noderef}': {exc}",
                        hint="Graphics nodes use property 'plotgroup' instead; "
                             "Text nodes use 'text'. See report_add_content properties.",
                        code="report_noderef_failed") from exc
            if text is not None:
                try:
                    jset(node, "text", text)
                    applied.append("text")
                except Exception:
                    pass
            for name, value in dict(properties or {}).items():
                try:
                    jset(node, name, value)
                    applied.append(name)
                except Exception as exc:
                    raise ComsolMCPError(
                        f"Could not set '{content_type}' property '{name}': {exc}",
                        hint=f"Available properties: {sorted(jprops(node))}.",
                        code="report_property_failed") from exc
            return {"tag": new_tag, "label": label_of(node), "type": type_of(node),
                    "report": report, "section": section, "noderef": noderef,
                    "applied": applied}

        return run_tool(_run, context="Adding report content")

    def report_generate(report: str = "rpt1", *, path: str | None = None,
                        format: str | None = None,
                        model: str | None = None) -> str:
        """Write the report to an HTML or DOCX file and verify it on disk.

        A report with no content sections produces NO file (COMSOL returns
        without writing); add at least one Section with report_add_section /
        report_add_content first.  HTML reports also create a sibling
        ``<stem>_files/`` directory with the embedded PNGs.

        Args:
            report: report tag (see report_list).
            path: output file path; extension chooses the format unless
                ``format`` is given.  Defaults to
                ``<artifact_root>/<model>/<timestamp>_reports/<tag>.html``.
            format: ``html`` | ``docx`` (Report nodes; Presentation uses ``pptx``).
            model: model name/tag (None = current model).

        Returns:
            ``{"path","size","format","exists","assets_dir","assets"}``.
        """
        def _run():
            m = app.models.get(model)
            rnode = _get_report(m.java, report)
            chosen = (format or "").lower() or None
            directory = _artifact_dir(app, m, "reports")
            target = None
            if path:
                target = Path(path).expanduser()
                if not target.is_absolute():
                    target = Path.cwd() / target
                target.parent.mkdir(parents=True, exist_ok=True)
                if not chosen and target.suffix:
                    chosen = target.suffix.lstrip(".").lower()
            chosen = chosen or "html"
            if target is None:
                target = workspace.unique_path(directory, workspace.sanitize(report),
                                               f".{chosen}")
            try:
                jset(rnode, "format", chosen)
            except Exception as exc:
                raise ComsolMCPError(
                    f"Report format '{chosen}' is not supported: {exc}",
                    hint="COMSOL 6.4 Report supports format='html' or 'docx' only "
                         "(Presentation supports 'pptx').",
                    code="invalid_report_format") from exc
            jset(rnode, "filename", str(target))
            # Prefer self-contained HTML (images embedded instead of a sibling
            # <stem>_files/ directory) when the property is supported.
            try:
                jset(rnode, "linkimages", "off")
            except Exception:
                pass
            error = None
            try:
                rnode.run()
            except Exception as exc:
                error = exc
            if not target.exists() or target.stat().st_size == 0:
                try:
                    rnode.generate()
                except Exception:
                    pass
            if not target.exists() or target.stat().st_size == 0:
                raise ExportError(
                    f"Report generation produced no file at {target}."
                    + (f" COMSOL error: {error}" if error else ""),
                    hint="Reports need at least one content node: call "
                         "report_add_section, then report_add_content (e.g. PlotGroup), "
                         "then report_generate again.")
            info = _file_info(target)
            assets_dir = target.parent / f"{target.stem}_files"
            assets = []
            if assets_dir.exists():
                assets = sorted(str(p.name) for p in assets_dir.iterdir())[:50]
            info.update({
                "report": report,
                "format": chosen,
                "assets_dir": str(assets_dir) if assets_dir.exists() else None,
                "assets": assets,
            })
            return info

        return run_tool(_run, context=f"Generating report '{report}'")

    # --- helpers ---------------------------------------------------------
    def _get_any(container: Any, tag: str) -> Any:
        for accessor in (lambda: container.get(tag), lambda: container(tag)):
            try:
                return accessor()
            except Exception:
                continue
        return None

    # --- registration ---------------------------------------------------
    add_tool(server, export_types)
    add_tool(server, export_list)
    add_tool(server, export_mesh)
    add_tool(server, export_geometry)
    add_tool(server, export_model_file)
    add_tool(server, export_model_java)
    add_tool(server, export_plot)
    add_tool(server, export_touchstone)
    add_tool(server, export_remove)
    add_tool(server, report_list)
    add_tool(server, report_create)
    add_tool(server, report_add_section)
    add_tool(server, report_add_content)
    add_tool(server, report_generate)
