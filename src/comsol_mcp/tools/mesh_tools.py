"""MCP tools: meshing (mesh sequences, features, boundary layers, stats, export).

Typical workflow::

    mesh_create_sequence(geometry="geom1")        # creates mesh1
    mesh_auto_size(size=5)                        # predefined 1 (fine) ... 9 (coarse)
    mesh_set_size(hmax="0.05", hmin="0.005")      # manual size (user-controlled mesh)
    mesh_free_tet(selection=[1])                  # tetrahedra in domain 1
    mesh_boundary_layers(domains=[1], boundaries=[1, 2], layers=4, thickness="0.01")
    mesh_run()                                    # build
    mesh_stats()                                  # n_elem, quality, ...
    mesh_export(format="stl", path="...")         # write STL/NASTRAN/3MF/...

Notes for COMSOL 6.4 (verified live):

* mesh selections are dimension-aware; the tools set the geometric dimension for
  you (domains = 3 in 3D, faces = 2, ...) and accept explicit entity numbers,
  named selections or "all".
* a boundary-layer mesh only produces prisms when the ``BndLayerProp`` child has
  a face selection; :func:`mesh_boundary_layers` always sets one.
* ``mesh_stats`` reports element counts per type, min/mean quality (the clientapi
  has no max quality), second-order flags and volume.
* mesh export types in 6.4: ``stlbin``/``stlascii``, ``nastran``, ``3mf``,
  ``plybin``/``plyascii``, ``nativebin``/``nativeascii``, ``sectionwise``
  (there is no VTU export); ``format="stl"`` is an accepted alias.
"""

from __future__ import annotations

from typing import Any

from ..core import mesh as meshing
from ..core.jutil import jcast, jstr, tag_of
from ..errors import ComsolMCPError
from .common import App, add_tool, dumps, run_tool

#: Tag prefixes used when auto-generating mesh feature tags (COMSOL style).
_TAG_PREFIX = {
    "FreeTet": "ftet",
    "FreeTri": "ftri",
    "FreeQuad": "fquad",
    "Map": "map",
    "Sweep": "sw",
    "BndLayer": "bl",
    "BndLayerProp": "blp",
    "Size": "size",
    "SizeExpression": "siex",
    "Distribution": "dis",
    "Import": "imp",
    "Finalize": "fin",
    "Refine": "ref",
    "CornerRefinement": "cr",
    "CornerProp": "crp",
    "Copy": "copy",
    "CopyFace": "copyf",
    "CopyEdge": "copye",
    "CopyDomain": "copyd",
    "Vertex": "vtx",
    "Edge": "edg",
    "Adapt": "adapt",
    "Scale": "scale",
    "Convert": "conv",
    "IdenticalMesh": "id",
    "Reference": "refm",
}

_SIZE_PROPERTIES = {
    "hmax": "Maximum element size",
    "hmin": "Minimum element size",
    "hgrad": "Maximum element growth rate",
    "hcurve": "Curvature factor",
    "hnarrow": "Resolution of narrow regions",
    "hauto": "Predefined size level (1 fine ... 9 coarse)",
}

#: BndLayer properties that live on the BndLayer feature itself.
_BND_LAYER_FEATURE_PROPERTIES = (
    "sharpcorners", "method", "smoothmaxiter", "smoothmaxdepth",
    "smoothtransition", "layerdec", "trimminangle", "trimmaxangle",
    "splitangle", "splitdivangle",
)


def _tag_prefix(feature_type: str) -> str:
    return _TAG_PREFIX.get(feature_type, "feat")


def _default_map_dim(sdim: int) -> int:
    """Selection dimension for a mapped mesh (domains in 2D, faces in 3D)."""
    return 2


def register(server, app: App) -> None:  # noqa: C901 - many small tools
    def _sequence(model: str | None, mesh: str | None, component: str | None):
        m = app.models.get(model)
        return m, meshing.find_sequence(m, mesh, component)

    def _feature_type_colorless(feature) -> str:
        try:
            return jstr(feature.getType())
        except Exception:
            return ""

    def _reuse_or_add(sequence, feature_type: str, *,
                      properties: dict[str, Any] | None = None):
        """Return an existing feature of ``feature_type`` or create a new one."""
        existing = None
        try:
            for tag in [jstr(t) for t in sequence.feature().tags()]:
                candidate = sequence.feature().get(tag)
                if _feature_type_colorless(candidate) == feature_type:
                    existing = candidate
                    break
        except Exception:
            existing = None
        if existing is not None:
            if properties:
                meshing.set_properties(existing, properties)
            return existing, False
        tag = meshing.unique_feature_tag(sequence, _tag_prefix(feature_type))
        feature = sequence.feature().create(tag, feature_type)
        if properties:
            meshing.set_properties(feature, properties)
        return feature, True

    _DOMAIN_MESHER_TYPES = ("FreeTet", "FreeTri", "FreeQuad")

    def _remove_domain_meshers(sequence, *, keep: tuple[str, ...] = ()) -> list[str]:
        """Remove COMSOL's automatic domain-meshing features.

        ``mesh.automatic(False)`` pre-creates a default ``FreeTet``/``FreeTri``
        feature.  A new swept or mapped mesh that covers the same domains would
        conflict with it ("domain already meshed"), so it is removed when the
        user explicitly builds a swept/mapped mesh.
        """
        removed: list[str] = []
        try:
            tags = [jstr(t) for t in sequence.feature().tags()]
        except Exception:
            return removed
        for tag in tags:
            if tag in keep:
                continue
            try:
                candidate = sequence.feature().get(tag)
            except Exception:
                continue
            if _feature_type_colorless(candidate) not in _DOMAIN_MESHER_TYPES:
                continue
            try:
                sequence.feature().remove(tag)
                removed.append(tag)
            except Exception:
                pass
        return removed

    # ------------------------------------------------------------------
    # Sequences and feature inspection
    # ------------------------------------------------------------------
    def mesh_list(component: str | None = None, model: str | None = None) -> str:
        """List mesh sequences with their geometry, features and element counts.

        Args:
            component: restrict to one component tag (None = all components).
            model: model name/tag (None = current model).
        """

        def _run():
            m = app.models.get(model)
            sequences = meshing.list_sequences(m, component)
            sdim = meshing.mesh_dimension_hint(m) or 3
            return {"model": meshing.model_name(m), "meshes": sequences,
                    "feature_types": meshing.available_feature_types(sdim)}

        return run_tool(_run, context="Listing mesh sequences")

    def mesh_create_sequence(geometry: str | None = None, tag: str | None = None,
                             component: str | None = None,
                             auto_size: int | None = None,
                             automatic: bool | None = None,
                             model: str | None = None) -> str:
        """Create a mesh sequence on a geometry.

        Args:
            geometry: geometry tag to mesh, e.g. "geom1" (None = first geometry
                of the first component).
            tag: mesh sequence tag (None = auto "mesh1", "mesh2", ...).
            component: component tag (None = first component containing a geometry).
            auto_size: predefined mesh size 1 (extremely fine) ... 9 (extremely coarse).
            automatic: true = COMSOL automatic mesh (default), false = user-controlled.
            model: model name/tag (None = current model).
        Example:
            mesh_create_sequence(geometry="geom1", auto_size=5)
        """

        def _run():
            m = app.models.get(model)
            return meshing.create_sequence(m, geometry=geometry, tag=tag,
                                           component=component, auto_size=auto_size,
                                           automatic=automatic)

        return run_tool(_run, context="Creating mesh sequence")

    def mesh_features(mesh: str | None = None, component: str | None = None,
                      model: str | None = None) -> str:
        """List the features (and child features) of a mesh sequence.

        Includes each feature's type, tag, label, selection and current
        properties (build metadata omitted).

        Args:
            mesh: mesh sequence tag (None = first mesh sequence in the model).
            component: component tag (None = auto-detect from the mesh tag).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return {"mesh": tag_of(sequence), "sdim": int(sequence.getSDim()),
                    "features": meshing.list_features(sequence)}

        return run_tool(_run, context="Listing mesh features")

    def mesh_add_feature(feature_type: str, mesh: str | None = None,
                         tag: str | None = None,
                         properties: dict[str, Any] | None = None,
                         selection: list[int] | None = None,
                         named: str | None = None, all_entities: bool = False,
                         entity_dim: int | None = None, parent: str | None = None,
                         component: str | None = None,
                         model: str | None = None) -> str:
        """Create a mesh feature of any COMSOL type (generic escape hatch).

        Valid types come from ``catalog_mesh_features`` (e.g. FreeTet, FreeTri,
        Map, Sweep, BndLayer, Size, SizeExpression, Distribution, Refine, Import,
        CopyFace, CornerRefinement, Vertex, ...).

        Args:
            feature_type: COMSOL mesh feature type, e.g. "FreeTet".
            mesh: mesh sequence tag (None = first).
            tag: feature tag (None = auto from the type, e.g. "ftet1").
            properties: feature properties, e.g. {"method": "delaunay"}.
                Property names must match COMSOL's; use mesh_features to read the
                available names of existing features.
            selection: geometric entity numbers to select.
            named: named selection tag to select instead.
            all_entities: select all entities of ``entity_dim``.
            entity_dim: selection dimension (3=domains, 2=boundaries, 1=edges,
                0=points). Default depends on the feature type (FreeTet=domains,
                FreeTri/Map=boundaries in 3D, BndLayerProp=boundaries).
            parent: parent feature tag for child features (e.g. BndLayerProp under
                a BndLayer, CornerProp under CornerRefinement).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            sdim = int(sequence.getSDim())
            feature_tag = tag or meshing.unique_feature_tag(
                sequence, _tag_prefix(meshing.validate_feature_type(feature_type, sdim)))
            return meshing.add_feature(
                sequence, feature_type, tag=feature_tag, properties=properties,
                selection=selection, named=named, all_entities=all_entities,
                entity_dim=entity_dim, parent=parent)

        return run_tool(_run, context=f"Creating mesh feature '{feature_type}'")

    def mesh_set_property(mesh: str | None = None, feature: str | None = None,
                          property: str | None = None, value: Any = None,
                          properties: dict[str, Any] | None = None,
                          component: str | None = None,
                          model: str | None = None) -> str:
        """Set properties on an existing mesh feature (e.g. FreeTet method, BL layers).

        Args:
            mesh: mesh sequence tag (None = first).
            feature: mesh feature tag, e.g. "ftet1" (None = the last feature).
            property: one property name, e.g. "method", "blnlayers".
            value: value for ``property``.
            properties: alternatively a dict of several properties.
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Example:
            mesh_set_property(feature="ftet1", properties={"method": "delaunay"})
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            target = meshing.find_feature(sequence, feature)
            props: dict[str, Any] = dict(properties or {})
            if property is not None:
                props[property] = value
            if not props:
                return {"mesh": tag_of(sequence), "feature": tag_of(target),
                        "properties": meshing.read_properties(target),
                        "message": "No properties given; returning current values."}
            outcome = meshing.set_properties(target, props)
            return {"mesh": tag_of(sequence), "feature": tag_of(target),
                    **outcome, "properties": meshing.read_properties(target)}

        return run_tool(_run, context="Setting mesh feature property")

    # ------------------------------------------------------------------
    # Sizing
    # ------------------------------------------------------------------
    def mesh_auto_size(size: int = 5, mesh: str | None = None,
                       component: str | None = None,
                       model: str | None = None) -> str:
        """Use a COMSOL predefined mesh size (1 = extremely fine ... 9 = extremely coarse).

        Args:
            size: predefined size level 1..9 (default 5 = normal).
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            result = meshing.auto_mesh_size(sequence, size)
            return {"mesh": tag_of(sequence), **result,
                    "features": meshing.list_features(sequence)}

        return run_tool(_run, context="Setting automatic mesh size")

    def mesh_set_size(hmax: str | None = None, hmin: str | None = None,
                      hgrad: str | None = None, hcurve: str | None = None,
                      hnarrow: str | None = None, hauto: int | None = None,
                      mesh: str | None = None, feature: str | None = None,
                      selection: list[int] | None = None,
                      named: str | None = None, all_entities: bool = False,
                      entity_dim: int | None = None,
                      user_controlled: bool = True,
                      component: str | None = None,
                      model: str | None = None) -> str:
        """Set explicit mesh size properties (hmax, hmin, growth rate, ...).

        When ``user_controlled=True`` (default) the sequence is switched to a
        user-controlled mesh (``automatic(false)``), which is required for manual
        sizes to take effect.  Without ``selection`` the global ``size`` feature
        is edited; with a selection a localized ``Size`` feature is created.

        Args:
            hmax: maximum element size, e.g. "0.05" (model length unit) or "5[mm]".
            hmin: minimum element size.
            hgrad: maximum element growth rate (e.g. "1.5").
            hcurve: curvature factor (e.g. "0.6").
            hnarrow: resolution of narrow regions (e.g. "0.5").
            hauto: predefined size level 1..9 (sets automatic sizing).
            mesh: mesh sequence tag (None = first).
            feature: existing size feature tag to edit (None = global "size").
            selection: domain/boundary numbers for a localized size feature.
            named: named selection tag for the size feature.
            all_entities: apply the localized size to all entities.
            entity_dim: selection dimension for the localized size (default geom dim).
            user_controlled: switch the sequence to a user-controlled mesh (default true).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Example:
            mesh_set_size(hmax="0.02", hmin="0.002", hgrad="1.3")
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            values = {key: value for key, value in (
                ("hmax", hmax), ("hmin", hmin), ("hgrad", hgrad),
                ("hcurve", hcurve), ("hnarrow", hnarrow), ("hauto", hauto))
                if value is not None}
            if not values:
                return {"mesh": tag_of(sequence),
                        "features": meshing.list_features(sequence),
                        "message": "No size values given; returning current features.",
                        "available_parameters": _SIZE_PROPERTIES}
            if user_controlled:
                try:
                    sequence.automatic(False)
                except Exception:
                    pass
            properties = dict(values)
            localized = selection is not None or named is not None or all_entities
            if localized:
                sdim = int(sequence.getSDim())
                tag = feature or meshing.unique_feature_tag(sequence, "size")
                created = meshing.add_feature(
                    sequence, "Size", tag=tag,
                    selection=selection, named=named, all_entities=all_entities,
                    entity_dim=entity_dim if entity_dim is not None else sdim)
                size_feature = sequence.feature().get(tag)
                outcome = meshing.set_size_properties(size_feature, properties)
                return {"mesh": tag_of(sequence), "feature": tag_of(size_feature),
                        "created": created.get("created", True), **outcome,
                        "properties": meshing.read_properties(size_feature),
                        "selection": meshing.selection_summary(size_feature)}
            try:
                size_feature = sequence.feature().get(feature or "size")
            except Exception:
                tag = feature or meshing.unique_feature_tag(sequence, "size")
                return meshing.add_feature(sequence, "Size", tag=tag,
                                           properties=properties)
            outcome = meshing.set_size_properties(size_feature, properties)
            return {"mesh": tag_of(sequence), "feature": tag_of(size_feature),
                    **outcome, "properties": meshing.read_properties(size_feature)}

        return run_tool(_run, context="Setting mesh size")

    # ------------------------------------------------------------------
    # Domain / boundary mesh features
    # ------------------------------------------------------------------
    def mesh_free_tet(properties: dict[str, Any] | None = None,
                      selection: list[int] | None = None,
                      named: str | None = None, all_domains: bool = True,
                      mesh: str | None = None,
                      component: str | None = None,
                      model: str | None = None) -> str:
        """Create (or configure) a FreeTet feature and select domains to mesh.

        Args:
            properties: FreeTet properties, e.g. {"method": "delaunay"} or
                {"optlevel": "high"}. Known names: method, smoothcontrol,
                smoothmaxiter, smoothmaxdepth, optlevel, numlayer,
                xscale/yscale/zscale, ...
            selection: domain numbers to mesh (default all domains).
            named: named selection of domains instead of ``selection``.
            all_domains: mesh all domains (default true; ignored when
                ``selection``/``named`` given).
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            sdim = int(sequence.getSDim())
            if sdim != 3:
                raise ComsolMCPError(
                    f"FreeTet requires a 3D geometry (mesh has sdim={sdim}).",
                    hint="Use mesh_free_tri for 2D meshes.",
                    code="wrong_dimension",
                )
            try:
                sequence.automatic(False)
            except Exception:
                pass
            feature, created = _reuse_or_add(sequence, "FreeTet",
                                             properties=properties)
            geom_tag = jstr(sequence.geom())
            selection_info = meshing.apply_selection(
                feature, geom_tag, sdim, entities=selection, named=named,
                all_entities=all_domains and selection is None and not named)
            result = meshing.feature_overview(feature)
            result.update({"created": created, "mesh": tag_of(sequence),
                           "selection": selection_info,
                           "properties": meshing.read_properties(feature)})
            return result

        return run_tool(_run, context="Configuring FreeTet mesh")

    def mesh_free_tri(properties: dict[str, Any] | None = None,
                      selection: list[int] | None = None,
                      named: str | None = None, all_entities: bool = True,
                      entity_dim: int | None = None, mesh: str | None = None,
                      component: str | None = None,
                      model: str | None = None) -> str:
        """Create (or configure) a FreeTri feature (2D domains, or 3D boundaries).

        Args:
            properties: FreeTri properties, e.g. {"method": "delaunay",
                "smoothmaxiter": "4"}.
            selection: entity numbers to mesh (2D: domains; 3D: boundaries).
            named: named selection instead of ``selection``.
            all_entities: select all entities of the chosen dimension (default true).
            entity_dim: selection dimension (2D geometry: 2 = domains; 3D
                geometry: 2 = boundaries). Default is handled per dimension.
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            sdim = int(sequence.getSDim())
            try:
                sequence.automatic(False)
            except Exception:
                pass
            dim = entity_dim if entity_dim is not None else meshing.default_entity_dim(
                "FreeTri", sdim)
            feature, created = _reuse_or_add(sequence, "FreeTri",
                                             properties=properties)
            geom_tag = jstr(sequence.geom())
            selection_info = meshing.apply_selection(
                feature, geom_tag, dim, entities=selection, named=named,
                all_entities=all_entities and selection is None and not named)
            result = meshing.feature_overview(feature)
            result.update({"created": created, "mesh": tag_of(sequence),
                           "selection": selection_info,
                           "properties": meshing.read_properties(feature)})
            return result

        return run_tool(_run, context="Configuring FreeTri mesh")

    def mesh_mapped(properties: dict[str, Any] | None = None,
                    selection: list[int] | None = None,
                    named: str | None = None, all_entities: bool = True,
                    entity_dim: int | None = None, mesh: str | None = None,
                    component: str | None = None,
                    model: str | None = None) -> str:
        """Create a mapped mesh feature (quadrilateral/hexahedral surfaces).

        In 2D the mapped mesh covers domains (quad elements); in 3D it maps
        boundary faces.  The mapped region needs a compatible shape (4 edges);
        COMSOL reports a clear error otherwise.

        Args:
            properties: Map properties, e.g. {"interpmethod": "auto"}.
            selection: domain/face numbers to map.
            named: named selection instead of ``selection``.
            all_entities: select all domains/faces of the chosen dimension (default true).
            entity_dim: selection dimension (default 2: domains in 2D geometry,
                boundaries in 3D geometry).
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            sdim = int(sequence.getSDim())
            try:
                sequence.automatic(False)
            except Exception:
                pass
            dim = entity_dim if entity_dim is not None else _default_map_dim(sdim)
            feature, created = _reuse_or_add(sequence, "Map",
                                             properties=properties)
            replaced: list[str] = []
            if created and sdim <= 2:
                # In 2D a mapped mesh replaces the automatic free-tri domain mesh.
                replaced = _remove_domain_meshers(sequence)
            geom_tag = jstr(sequence.geom())
            selection_info = meshing.apply_selection(
                feature, geom_tag, dim, entities=selection, named=named,
                all_entities=all_entities and selection is None and not named)
            result = meshing.feature_overview(feature)
            result.update({"created": created, "mesh": tag_of(sequence),
                           "selection": selection_info,
                           "replaced_features": replaced,
                           "properties": meshing.read_properties(feature)})
            return result

        return run_tool(_run, context="Configuring mapped mesh")

    def mesh_sweep(properties: dict[str, Any] | None = None,
                   domains: list[int] | None = None, named: str | None = None,
                   source_faces: list[int] | None = None,
                   target_faces: list[int] | None = None,
                   all_domains: bool = True, mesh: str | None = None,
                   component: str | None = None,
                   model: str | None = None) -> str:
        """Create a swept mesh feature (hexahedral/prism elements along a sweep path).

        Args:
            properties: Sweep properties, e.g. {"element": "hex", "sweeppath": "auto"}
                (element: "hex" | "hexdominant" | "prism"; default hexdominant).
            domains: domain numbers to sweep (default all domains).
            named: named selection of domains instead of ``domains``.
            source_faces: source boundary numbers (optional; COMSOL picks the
                source automatically from the domain topology by default).
            target_faces: target boundary numbers (optional).
            all_domains: sweep all domains (default true; ignored when
                ``domains``/``named`` given).
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Example:
            mesh_sweep(domains=[1], source_faces=[1], properties={"element": "hex"})
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            sdim = int(sequence.getSDim())
            if sdim != 3:
                raise ComsolMCPError(
                    f"Sweep requires a 3D geometry (mesh has sdim={sdim}).",
                    hint="Use mesh_mapped / mesh_free_tri for 2D meshes.",
                    code="wrong_dimension",
                )
            try:
                sequence.automatic(False)
            except Exception:
                pass
            feature, created = _reuse_or_add(sequence, "Sweep",
                                             properties=properties)
            replaced: list[str] = []
            if created:
                # A swept mesh replaces the automatic tet/tri domain feature.
                replaced = _remove_domain_meshers(sequence)
            geom_tag = jstr(sequence.geom())
            domain_selection = meshing.apply_selection(
                feature, geom_tag, 3, entities=domains, named=named,
                all_entities=all_domains and domains is None and not named)
            result = meshing.feature_overview(feature)
            result.update({"created": created, "mesh": tag_of(sequence),
                           "selection": domain_selection,
                           "replaced_features": replaced,
                           "properties": meshing.read_properties(feature)})
            for property_name, faces in (("sourceface", source_faces),
                                         ("targetface", target_faces)):
                if not faces:
                    continue
                try:
                    selection = feature.selection(property_name)
                    selection.geom(geom_tag, 2)
                    selection.set(jcast([int(face) for face in faces]))
                    result[property_name] = [int(face) for face in selection.entities()]
                except Exception as exc:  # noqa: BLE001 - reported, not fatal
                    result.setdefault("selection_errors", {})[property_name] = str(exc)[:200]
            return result

        return run_tool(_run, context="Configuring swept mesh")

    def mesh_boundary_layers(layers: int = 3, stretching: float = 1.2,
                             thickness: str | None = None,
                             thickness_type: str = "first",
                             domains: list[int] | None = None,
                             boundaries: list[int] | None = None,
                             named: str | None = None,
                             all_domains: bool = True,
                             all_boundaries: bool = True,
                             properties: dict[str, Any] | None = None,
                             mesh: str | None = None,
                             component: str | None = None,
                             model: str | None = None) -> str:
        """Add boundary layers (prism elements) on selected boundaries.

        Creates a ``BndLayer`` feature (selecting domains) with a
        ``BndLayerProp`` child (selecting faces).  COMSOL only generates the
        layers when the child has a face selection, so this tool always assigns
        one (all faces by default).

        Args:
            layers: number of boundary layers (default 3).
            stretching: stretching factor between consecutive layers (default 1.2).
            thickness: first-layer thickness or total thickness, e.g. "0.01" or
                "1[mm]"; omit to keep COMSOL's automatic thickness.
            thickness_type: "first" (default, thickness = first layer height) or
                "total" (thickness = total boundary-layer thickness).
            domains: domain numbers that receive boundary layers (default all).
            boundaries: face numbers that get layers (default all faces).
            named: named selection for the domains.
            all_domains: apply to all domains (default true).
            all_boundaries: apply to all boundaries (default true).
            properties: extra BndLayer/BndLayerProp properties, e.g.
                {"sharpcorners": "split", "method": "latest"}.
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Example:
            mesh_boundary_layers(layers=4, stretching=1.3, thickness="0.005",
                                 boundaries=[1, 2, 3])
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            sdim = int(sequence.getSDim())
            try:
                sequence.automatic(False)
            except Exception:
                pass
            extra = dict(properties or {})
            layer_feature, created = _reuse_or_add(sequence, "BndLayer")
            try:
                prop_feature = layer_feature.feature().get("blp")
            except Exception:
                prop_feature = layer_feature.feature().create("blp", "BndLayerProp")
            layer_props: dict[str, Any] = {}
            prop_values: dict[str, Any] = {}
            for name, value in extra.items():
                if name in _BND_LAYER_FEATURE_PROPERTIES:
                    layer_props[name] = value
                else:
                    prop_values[name] = value
            if layer_props:
                meshing.set_properties(layer_feature, layer_props)
            if int(layers) > 0:
                prop_values["blnlayers"] = str(int(layers))
            if stretching is not None:
                prop_values["blstretch"] = str(float(stretching))
            if thickness:
                kind = str(thickness_type or "first").strip().lower()
                if kind in ("total", "blhtot", "overall"):
                    prop_values["inittype"] = "blhtot"
                    prop_values["blhtot"] = str(thickness)
                else:
                    prop_values["inittype"] = "blhmin"
                    prop_values["blhmin"] = str(thickness)
            if prop_values:
                meshing.set_properties(prop_feature, prop_values)
            geom_tag = jstr(sequence.geom())
            domain_selection = meshing.apply_selection(
                layer_feature, geom_tag, sdim, entities=domains, named=named,
                all_entities=all_domains and domains is None and not named)
            face_selection = meshing.apply_selection(
                prop_feature, geom_tag, max(1, sdim - 1), entities=boundaries,
                named=None, all_entities=all_boundaries and boundaries is None)
            return {"mesh": tag_of(sequence), "created": created,
                    "feature": meshing.feature_overview(layer_feature),
                    "domains": domain_selection,
                    "boundaries": face_selection,
                    "properties": meshing.read_properties(prop_feature)}
        return run_tool(_run, context="Configuring boundary layers")

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------
    def mesh_run(mesh: str | None = None, feature: str | None = None,
                 component: str | None = None,
                 model: str | None = None) -> str:
        """Build the mesh sequence (shortcut for the COMSOL "Build All").

        Args:
            mesh: mesh sequence tag (None = first).
            feature: optional feature tag; when given it is validated and the
                whole sequence is built (COMSOL builds all features in order).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Returns:
            {"ran", "n_elem", "n_elem_by_type", "n_vertex", "min_quality",
             "mean_quality", "is_complete", ...}
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return meshing.run(sequence, feature)

        return run_tool(_run, context="Building mesh")

    def mesh_build(mesh: str | None = None, feature: str | None = None,
                   component: str | None = None,
                   model: str | None = None) -> str:
        """Build (or rebuild) the mesh — alias of ``mesh_run``.

        Args:
            mesh: mesh sequence tag (None = first).
            feature: optional feature tag to validate before building.
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """
        return mesh_run(mesh=mesh, feature=feature, component=component, model=model)

    # ------------------------------------------------------------------
    # Statistics / quality
    # ------------------------------------------------------------------
    def mesh_stats(mesh: str | None = None, component: str | None = None,
                   model: str | None = None) -> str:
        """Mesh statistics: element/vertex counts, quality, type flags, volume.

        Args:
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Returns:
            {"n_elem", "n_elem_by_type", "n_vertex", "min_quality",
             "mean_quality", "has_second_order_elements", "is_complete", ...}
            plus mesh problems.  Note: the clientapi has no max-quality getter.
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            data = meshing.stats(sequence)
            data.update(meshing.mesh_problems(sequence))
            return data

        return run_tool(_run, context="Reading mesh statistics")

    def mesh_quality(mesh: str | None = None, bins: int = 10,
                     mesh_type: str | None = None,
                     component: str | None = None,
                     model: str | None = None) -> str:
        """Mesh quality: min/mean quality and a quality-distribution histogram.

        Args:
            mesh: mesh sequence tag (None = first).
            bins: number of histogram bins (default 10).
            mesh_type: element type to analyse ("tet", "tri", "quad", "hex",
                "prism"); None = all element types present.
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            if int(bins) < 2 or int(bins) > 100:
                raise ComsolMCPError("bins must be between 2 and 100.",
                                     code="invalid_argument")
            return meshing.quality_info(sequence, bins=int(bins),
                                        mesh_type=mesh_type)

        return run_tool(_run, context="Reading mesh quality")

    def mesh_element_counts(mesh: str | None = None,
                            types: list[str] | None = None,
                            max_entities: int = 200,
                            component: str | None = None,
                            model: str | None = None) -> str:
        """Element counts per geometric entity (domains for tets, boundaries for tris).

        Useful to verify which domains/boundaries are meshed and whether a simple
        geometry was meshed as expected.

        Args:
            mesh: mesh sequence tag (None = first).
            types: element types to count ("tet", "tri", "quad", "hex", "prism",
                "edg", "vtx"); None = all present types.
            max_entities: cap on reported entities per type (default 200).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return meshing.element_counts(sequence, types=types,
                                          max_entities=int(max_entities))

        return run_tool(_run, context="Counting mesh elements")

    # ------------------------------------------------------------------
    # Export / import / cleanup
    # ------------------------------------------------------------------
    def mesh_export(path: str | None = None, format: str = "stl",
                    stl_format: str | None = "binary",
                    mesh: str | None = None, component: str | None = None,
                    model: str | None = None) -> str:
        """Export the built mesh to a file (STL, NASTRAN, 3MF, PLY, native, ...).

        Args:
            path: target file path (absolute, or relative to the artifact root).
                When omitted a timestamped file under ``<artifact_root>/mesh/``
                is created.  The correct extension is appended when missing.
            format: "stl" (default, binary STL) | "stlbin" | "stlascii" |
                "nastran" | "3mf" | "ply" | "native" | "sectionwise".
                COMSOL 6.4 has **no** VTU mesh export.
            stl_format: for STL exports: "binary" (default) or "text".
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        Returns:
            {"path": "<absolute file>", "size": <bytes>, "export_type": ...}.
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return meshing.export(sequence, path=path, export_type=format,
                                  stl_format=stl_format)

        return run_tool(_run, context="Exporting mesh")

    def mesh_import(mesh: str | None = None, source: str | None = None,
                    properties: dict[str, Any] | None = None,
                    tag: str | None = None,
                    selection: list[int] | None = None,
                    named: str | None = None, all_entities: bool = False,
                    entity_dim: int | None = None,
                    component: str | None = None,
                    model: str | None = None) -> str:
        """Import a mesh into a mesh sequence (COMSOL ``Import`` mesh feature).

        COMSOL imports meshes from another mesh sequence, a geometry or a result
        dataset.  The source is configured through feature properties — e.g.
        ``source="sequence"`` plus ``properties={"sequence": "mesh1"}``, or
        ``source="dataset"`` plus ``properties={"dataset": "dset1"}``.

        Args:
            mesh: target mesh sequence tag (None = first).
            source: source kind ("sequence", "geom", "dataset"); optional.
            properties: extra Import properties (sequence, geom, dataset, ...).
            tag: feature tag (default auto "imp1").
            selection: domain/entity numbers for the import feature.
            named: named selection instead of ``selection``.
            all_entities: select all entities of ``entity_dim``.
            entity_dim: selection dimension (default: geometry dimension).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return meshing.import_mesh(
                sequence, source=source, properties=properties, tag=tag,
                selection=selection, named=named, all_entities=all_entities,
                entity_dim=entity_dim)

        return run_tool(_run, context="Importing mesh")

    def mesh_clear(mesh: str | None = None, component: str | None = None,
                   model: str | None = None) -> str:
        """Clear the built mesh data (keep the sequence and its features).

        Args:
            mesh: mesh sequence tag (None = first).
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return meshing.clear(sequence)

        return run_tool(_run, context="Clearing mesh")

    def mesh_remove(mesh: str, component: str | None = None,
                    model: str | None = None) -> str:
        """Remove an entire mesh sequence from its component.

        Args:
            mesh: mesh sequence tag, e.g. "mesh1".
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """

        def _run():
            m = app.models.get(model)
            comp = meshing._find_component_for_mesh(m, mesh, component)  # noqa: SLF001
            return meshing.remove_sequence(comp, mesh)

        return run_tool(_run, context=f"Removing mesh sequence '{mesh}'")

    def mesh_remove_feature(mesh: str | None = None, feature: str | None = None,
                            component: str | None = None,
                            model: str | None = None) -> str:
        """Remove one mesh feature (and its child features) from a sequence.

        Args:
            mesh: mesh sequence tag (None = first).
            feature: feature tag to remove, e.g. "ftet1".
            component: component tag (None = auto-detect).
            model: model name/tag (None = current model).
        """
        if not feature:
            return dumps({"ok": False, "code": "missing_argument",
                          "error": "Provide feature='<tag>' (see mesh_features)."})

        def _run():
            m, (_comp, sequence) = _sequence(model, mesh, component)
            return meshing.remove_feature(sequence, feature)

        return run_tool(_run, context=f"Removing mesh feature '{feature}'")

    for fn in (mesh_list, mesh_create_sequence, mesh_features, mesh_add_feature,
               mesh_set_property, mesh_auto_size, mesh_set_size, mesh_free_tet,
               mesh_free_tri, mesh_mapped, mesh_sweep, mesh_boundary_layers,
               mesh_run, mesh_build, mesh_stats, mesh_quality, mesh_element_counts,
               mesh_export, mesh_import, mesh_clear, mesh_remove,
               mesh_remove_feature):
        add_tool(server, fn)
