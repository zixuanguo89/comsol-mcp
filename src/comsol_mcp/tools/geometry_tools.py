"""MCP tools: COMSOL geometry building and inspection (``geom_*``).

Covers the full geometry workflow: geometry sequences, primitives, Boolean and
transform operations, extrusions/revolutions/sweeps/lofts, fillets/chamfers,
work planes, imports/exports, selection features that map to global entity
numbers (for boundary conditions), feature property editing, and measurements
on the finalized geometry.

All tools run on the serialized COMSOL executor via :func:`run_tool`; property
writes go through :func:`jset` (see ``core.jutil``) to avoid JPype overload
ambiguities.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import geometry as gcore
from ..core import workspace
from ..core.jutil import jcast, jstr
from .common import App, add_tool, run_tool


def _computed_props(feature, computed: dict[str, Any],
                    user: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """Filter convenience properties to those the feature actually supports.

    User-supplied ``user`` properties are kept as-is (they are validated strictly
    by ``apply_properties``), computed ones are silently skipped when the current
    geometry dimension does not provide them (e.g. ``displz`` in 2D).
    """
    supported, skipped = gcore.filter_supported_properties(feature, computed)
    supported.update({k: v for k, v in (user or {}).items() if v is not None})
    return supported, skipped

#: Friendly aliases for ``geom_primitive``.
_PRIMITIVE_ALIASES = {
    "block": "Block", "box": "Block", "cuboid": "Block",
    "cylinder": "Cylinder", "cyl": "Cylinder",
    "sphere": "Sphere", "ball": "Sphere",
    "cone": "Cone",
    "torus": "Torus",
    "pyramid": "Pyramid",
    "hexahedron": "Hexahedron",
    "tetrahedron": "Tetrahedron", "tet": "Tetrahedron",
    "ellipsoid": "Ellipsoid",
    "helix": "Helix",
    "point": "Point", "pt": "Point",
    "linesegment": "LineSegment", "line": "LineSegment",
    "polygon": "Polygon", "poly": "Polygon",
    "rectangle": "Rectangle", "rect": "Rectangle",
    "square": "Square",
    "circle": "Circle", "disk": "Circle",
    "ellipse": "Ellipse",
    "interval": "Interval",
}

_BOOLEAN_TYPES = {"union": "Union", "intersection": "Intersection",
                  "difference": "Difference", "compose": "Compose",
                  "partition": "Partition"}

_TRANSFORM_TYPES = {
    "move": "Move", "copy": "Copy", "rotate": "Rotate", "scale": "Scale",
    "mirror": "Mirror", "array": "Array", "rigidtransform": "RigidTransform",
    "rigid": "RigidTransform",
}


def _expressions(values: Any) -> Any:
    """Turn a scalar/list of numbers into COMSOL expression strings."""
    if values is None:
        return None
    if isinstance(values, (list, tuple)):
        return [str(v) if not isinstance(v, bool) else v for v in values]
    return str(values)


def _normalized_selection(entities: Any, objects: list[str] | None) -> list[tuple[str, list[int]]]:
    """Normalize an entity specification to ``[(geometry_object, [ids])]``."""
    if entities is None:
        return []
    if isinstance(entities, dict):
        return [(str(obj), [int(e) for e in ids]) for obj, ids in entities.items()]
    ids = [int(e) for e in entities]
    if not ids:
        return []
    if not objects:
        raise gcore.ComsolMCPError(
            "Entity numbers are object-local in geometry features; also pass the "
            "geometry object name(s).",
            hint="Pass objects=['blk1'] or a dict entities={'blk1': [1,2,3]}.",
            code="missing_objects",
        )
    if len(objects) == 1:
        return [(objects[0], ids)]
    raise gcore.ComsolMCPError(
        "Pass entities as a dict {'object': [entity numbers]} when several objects exist.",
        hint="Example: entities={'blk1': [1, 2], 'cyl1': [3]}.",
        code="ambiguous_objects",
    )


def _default_objects(geom) -> list[str]:
    return gcore.object_names(geom)


def register(server, app: App) -> None:
    # ------------------------------------------------------------------
    # model / sequence helpers
    # ------------------------------------------------------------------
    def _geom(model=None, geometry="geom1", component=None):
        return gcore.resolve_geometry(app, model, geometry, component)

    # ------------------------------------------------------------------
    # 1. geometry sequences
    # ------------------------------------------------------------------
    def geom_list(model: str | None = None) -> str:
        """List the geometry sequences of all components with their settings.

        Args:
            model: model name/tag (None = current model).
        Returns per-geometry dimension, axisymmetry, length unit, feature count,
        entity counts (if built) and bounding box.
        """
        def _run():
            m = app.models.get(model)
            jm = m.java
            out = []
            for pair in gcore.geometry_tags(jm):
                item: dict[str, Any] = {"component": pair["component"],
                                       "geometry": pair["geometry"]}
                try:
                    g = jm.geom(pair["geometry"])
                except Exception as exc:  # pragma: no cover
                    item["error"] = str(exc)[:200]
                    out.append(item)
                    continue
                item.update(gcore.geometry_settings(g))
                item["n_features"] = len(gcore.user_feature_tags(g))
                item["features"] = gcore.user_feature_tags(g)
                try:
                    item["counts"] = gcore.counts(g)
                except Exception:
                    item["counts"] = None
                try:
                    item["bbox"] = gcore.bbox(g)
                except Exception:
                    item["bbox"] = None
                item["problems"] = gcore.problems(g)
                out.append(item)
            return {"geometries": out, "count": len(out)}
        return run_tool(_run, context="geom_list")

    def geom_create(geometry: str = "geom1", component: str | None = None,
                    dimension: Any = 3, axisymmetric: bool = False,
                    model: str | None = None) -> str:
        """Create a new geometry sequence for a component.

        Args:
            geometry: tag of the new geometry (must be unique in the model), e.g. "geom2".
            component: component tag (None = first component, usually "comp1").
            dimension: 3 (3D), 2 (2D), 1 (1D), or "2Daxi" for axisymmetric 2D.
            axisymmetric: mark a 2D geometry as axisymmetric (same as dimension="2Daxi").
            model: model name/tag (None = current model).
        """
        def _run():
            created = gcore.create_geometry(app, model, component=component,
                                            geometry=geometry, dimension=dimension,
                                            axisymmetric=axisymmetric)
            created["geometries"] = [
                {"component": p["component"], "geometry": p["geometry"]}
                for p in gcore.geometry_tags(app.models.get(model).java)
            ]
            return created
        return run_tool(_run, context="geom_create")

    def geom_build(geometry: str = "geom1", upto: str | None = None,
                   model: str | None = None) -> str:
        """Build a geometry sequence (all features or up to one feature).

        Args:
            geometry: geometry sequence tag (default "geom1").
            upto: build only features up to and including this feature tag (None = all).
            model: model name/tag (None = current model).
        Returns entity counts, bounding box, object names and any build problems.
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            result = gcore.build(g, upto, context=f"Building geometry '{geometry}'")
            result.update({
                "geometry": geometry,
                "bbox": _try(gcore.bbox, g),
                "objects": gcore.object_names(g),
                "features": gcore.list_features(g),
            })
            return result
        return run_tool(_run, context="geom_build")

    def geom_run_feature(tag: str, geometry: str = "geom1",
                         model: str | None = None) -> str:
        """Build the geometry up to and including one feature.

        The returned counts reflect the current build state; call ``geom_build``
        afterwards to build (and finalize) the whole sequence.

        Args:
            tag: feature tag to run up to (e.g. "blk1", "dif1").
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            feature = gcore.get_feature(g, tag)
            result = gcore.build(g, tag,
                                 context=f"Building geometry up to feature '{tag}'")
            result.update({
                "geometry": geometry,
                "feature": gcore.feature_info(feature),
                "features": gcore.user_feature_tags(g),
                "bbox": _try(gcore.bbox, g),
            })
            return result
        return run_tool(_run, context="geom_run_feature")

    def geom_validate(geometry: str = "geom1", build: bool = False,
                      model: str | None = None) -> str:
        """Check a geometry sequence for problems (optionally rebuild first).

        Args:
            geometry: geometry sequence tag (default "geom1").
            build: run the sequence first to collect build errors (slower but thorough).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            build_error = None
            if build:
                try:
                    g.run()
                except Exception as exc:
                    build_error = " ".join(str(exc).strip().splitlines()[:4])[:600]
            probs = gcore.problems(g)
            return {
                "geometry": geometry,
                "valid": not probs and not build_error,
                "problems": probs,
                "build_error": build_error,
                "features": gcore.list_features(g),
                "settings": gcore.geometry_settings(g),
            }
        return run_tool(_run, context="geom_validate")

    def geom_stats(geometry: str = "geom1", model: str | None = None) -> str:
        """Summarize a geometry: space dimension, entity counts, bbox, objects.

        Args:
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        Entity dimensions: 3 = domains, 2 = boundaries (faces), 1 = edges, 0 = points.
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            return {
                "geometry": geometry,
                "settings": gcore.geometry_settings(g),
                "counts": gcore.counts(g),
                "bbox": _try(gcore.bbox, g),
                "objects": gcore.objects_info(g),
                "n_features": len(gcore.user_feature_tags(g)),
                "features": gcore.user_feature_tags(g),
                "problems": gcore.problems(g),
            }
        return run_tool(_run, context="geom_stats")

    def geom_bbox(geometry: str = "geom1", objects: list[str] | None = None,
                  model: str | None = None) -> str:
        """Return the bounding box of the geometry (or of selected objects).

        Args:
            geometry: geometry sequence tag (default "geom1").
            objects: object names to include (None = whole geometry).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            result: dict[str, Any] = {"geometry": geometry}
            if objects:
                boxes = []
                for name in objects:
                    try:
                        obj = g.obj(jstr(name))
                        boxes.append({"object": name,
                                      "bbox": gcore.flat_bbox([float(v) for v in obj.getBoundingBox()])})
                    except Exception as exc:
                        boxes.append({"object": name, "error": str(exc)[:200]})
                result["objects"] = boxes
            else:
                result.update(gcore.bbox(g))
            result["all_objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_bbox")

    # ------------------------------------------------------------------
    # 2. entity information
    # ------------------------------------------------------------------
    def geom_entity_info(entity_dim: int = 2, filter_bbox: list | None = None,
                         condition: str = "inside", tol: float = 1e-9,
                         limit: int = 100, geometry: str = "geom1",
                         model: str | None = None) -> str:
        """Enumerate geometry entities with bbox, center and measure (area/volume/length).

        Use this to choose entity numbers for boundary conditions, e.g. find the
        top faces of a block (filter_bbox with zmin=zmax=0.02).

        Args:
            entity_dim: 3 = domains, 2 = boundaries/faces, 1 = edges, 0 = points
                (in 2D use 2 = domains, 1 = boundaries, 0 = points).
            filter_bbox: optional [xmin,xmax,ymin,ymax(,zmin,zmax)] with null for
                unbounded sides, e.g. [null,null,null,null,0.019,0.021].
            condition: how to compare an entity bbox with filter_bbox:
                "inside" (default), "intersects", or "center".
            tol: tolerance for the bbox comparison (in geometry length units).
            limit: maximum number of entities returned (default 100, max 500).
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, comp, g, _ = _geom(model, geometry)
            return gcore.entity_info(comp, g, int(entity_dim), filter_bbox=filter_bbox,
                                     condition=condition, tol=float(tol),
                                     limit=int(limit))
        return run_tool(_run, context="geom_entity_info")

    # ------------------------------------------------------------------
    # 3. generic feature creation
    # ------------------------------------------------------------------
    def geom_add(feature_type: str, tag: str | None = None, label: str | None = None,
                 properties: dict[str, Any] | None = None, build: bool = True,
                 geometry: str = "geom1", component: str | None = None,
                 model: str | None = None) -> str:
        """Create any geometry feature (type from the geometry catalog).

        Args:
            feature_type: COMSOL geometry feature type, e.g. "Block", "Cylinder",
                "Difference", "Array", "BoxSelection", "Fillet3D", "Import".
                Invalid types return suggestions from the catalog.
            tag: feature tag (None = generated from the catalog tag prefix).
            label: optional display label.
            properties: dict of feature properties, e.g. {"size": ["0.1","0.05","0.02"]}.
            build: build the sequence after creating the feature (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, feature_type, tag=tag, label=label)
            applied = gcore.apply_properties(feature, properties)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied, "feature": info}
            result["built"] = False
            if build:
                result.update(gcore.build(g, context=f"Building {canonical} '{info['tag']}'"))
                result["objects"] = gcore.object_names(g)
                result["bbox"] = _try(gcore.bbox, g)
            result["features"] = gcore.user_feature_tags(g)
            return result
        return run_tool(_run, context="geom_add")

    # ------------------------------------------------------------------
    # 4. primitives
    # ------------------------------------------------------------------
    def geom_primitive(kind: str, size: Any = None, pos: Any = None, r: Any = None,
                       h: Any = None, axis: Any = None, rot: Any = None,
                       rmin: Any = None, rmaj: Any = None, semiaxes: Any = None,
                       turns: Any = None, points: Any = None, connames: Any = None,
                       properties: dict[str, Any] | None = None,
                       tag: str | None = None, label: str | None = None,
                       build: bool = True, geometry: str = "geom1",
                       component: str | None = None, model: str | None = None) -> str:
        """Create a primitive geometry object with ergonomic aliases.

        Args:
            kind: Block | Cylinder | Sphere | Cone | Torus | Pyramid | Hexahedron |
                Tetrahedron | Ellipsoid | Helix | Point | LineSegment | Polygon |
                Rectangle | Square | Circle | Ellipse | Interval
                (aliases: box, ball, rect, disk, line...).
            size: size expressions; Block [l,w,h], Rectangle [w,h], Square/Interval
                scalar. Units follow the geometry length unit, e.g. ["0.1","0.05","0.02"].
            pos: position [x,y] or [x,y,z] (base point; see ``base`` property).
            r: radius (Cylinder/Sphere/Cone/Circle/Torus major radius).
            h: height (Cylinder/Cone).
            axis: axis direction vector (3 values) or "x"/"y"/"z".
            rot: rotation angle in degrees (about pos / z-axis).
            rmin: minor radius (Torus/Helix).
            rmaj: major radius (Torus/Helix; overrides r for those kinds).
            semiaxes: Ellipsoid semi-axes [a,b,c] (overrides r).
            turns: Helix number of turns.
            points: Hexahedron 3x8 / Tetrahedron 3x4 coordinate matrix (rows x,y,z)
                or LineSegment endpoints [[x1,y1(,z1)],[x2,y2(,z2)]].
            connames: LineSegment coordinate overrides {"coord1": [...], "coord2": [...]}.
            properties: extra/override COMSOL properties, e.g. {"base": "center"}.
            tag: feature tag (None = automatic, e.g. blk1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            text = (kind or "").strip().lower().replace(" ", "").replace("_", "")
            ftype = _PRIMITIVE_ALIASES.get(text)
            if ftype is None:
                close = [v for v in dict.fromkeys(_PRIMITIVE_ALIASES.values())
                         if text[:3] in v.lower()]
                raise gcore.ComsolMCPError(
                    f"Unknown primitive kind '{kind}'.",
                    hint=f"Use one of {sorted(set(_PRIMITIVE_ALIASES.values()))}. "
                         f"Close matches: {sorted(set(close)) or 'none'}.",
                    code="unknown_primitive",
                )
            _, _, _, g, _ = _geom(model, geometry, component)
            props: dict[str, Any] = {}
            if ftype == "Block":
                if size is not None:
                    props["size"] = _expressions(size)
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if axis is not None:
                    props["axis"] = axis
                if rot is not None:
                    props["rot"] = rot
            elif ftype == "Cylinder":
                props.update({"r": r, "h": h})
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if axis is not None:
                    props["axis"] = axis
                if rot is not None:
                    props["rot"] = rot
            elif ftype == "Sphere":
                props.update({"r": r})
                if pos is not None:
                    props["pos"] = _expressions(pos)
            elif ftype == "Cone":
                props.update({"r": r, "h": h})
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if axis is not None:
                    props["axis"] = axis
            elif ftype == "Torus":
                props["rmaj"] = rmaj if rmaj is not None else r
                props["rmin"] = rmin
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if axis is not None:
                    props["axis"] = axis
            elif ftype == "Ellipsoid":
                if semiaxes is not None:
                    props["semiaxes"] = _expressions(semiaxes)
                elif r is not None:
                    props["semiaxes"] = [r, r, r]
                if pos is not None:
                    props["pos"] = _expressions(pos)
            elif ftype == "Helix":
                props["rmaj"] = rmaj if rmaj is not None else r
                props["rmin"] = rmin
                if turns is not None:
                    props["turns"] = turns
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if axis is not None:
                    props["axis"] = axis
            elif ftype == "Point":
                if pos is not None:
                    props["p"] = _point_row_matrix(pos)
            elif ftype == "LineSegment":
                if points is not None and len(points) >= 2:
                    props["coord1"] = _expressions(points[0])
                    props["coord2"] = _expressions(points[1])
                if connames:
                    props.update(connames)
            elif ftype == "Polygon":
                if points is not None:
                    props["x"] = _expressions([p[0] for p in points])
                    props["y"] = _expressions([p[1] for p in points])
                    if any(len(p) > 2 for p in points):
                        props["z"] = _expressions([p[2] for p in points])
            elif ftype == "Rectangle":
                if size is not None:
                    props["size"] = _expressions(size)
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if rot is not None:
                    props["rot"] = rot
            elif ftype == "Square":
                if size is not None:
                    props["size"] = size
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if rot is not None:
                    props["rot"] = rot
            elif ftype == "Circle":
                props["r"] = r
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if rot is not None:
                    props["rot"] = rot
            elif ftype == "Ellipse":
                if semiaxes is not None:
                    props["semiaxes"] = _expressions(semiaxes)
                elif size is not None:
                    props["semiaxes"] = _expressions(size)
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if rot is not None:
                    props["rot"] = rot
            elif ftype == "Interval":
                if size is not None:
                    props["len"] = _expressions(size)
                if pos is not None:
                    props["left"] = _expressions(pos)
            if points is not None and ftype in ("Hexahedron", "Tetrahedron"):
                props["p"] = points
            if properties:
                props.update(properties)
            props = {k: v for k, v in props.items() if v is not None}
            feature, canonical = gcore.create_feature(g, ftype, tag=tag, label=label)
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied, "feature": info}
            result["built"] = False
            if build:
                result.update(gcore.build(g, context=f"Building {canonical} '{info['tag']}'"))
                result["objects"] = gcore.object_names(g)
                result["counts"] = gcore.counts(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_primitive")

    # ------------------------------------------------------------------
    # 5. Boolean operations
    # ------------------------------------------------------------------
    def geom_boolean(operation: str, input: list[str] | None = None,
                     subtract: list[str] | None = None, formula: str | None = None,
                     keep: bool | None = None, intbnd: bool | None = None,
                     properties: dict[str, Any] | None = None,
                     tag: str | None = None, label: str | None = None,
                     build: bool = True, geometry: str = "geom1",
                     component: str | None = None, model: str | None = None) -> str:
        """Combine geometric objects with a Boolean operation.

        Args:
            operation: Union | Intersection | Difference | Compose | Partition
                (case-insensitive; "difference" removes ``subtract`` from ``input``).
            input: object names to combine, e.g. ["blk1","cyl1"] or ["blk1"].
            subtract: objects to subtract (Difference only), e.g. ["cyl1"].
            formula: set formula for Compose, e.g. "blk1+cyl1-blk2".
            keep: keep input objects (Union/Intersection/Compose).
            intbnd: keep interior boundaries ("on"/"off", bool accepted).
            properties: extra properties, e.g. {"keepadd": "on"}.
            tag: feature tag (None = automatic, e.g. dif1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            op = _BOOLEAN_TYPES.get((operation or "").strip().lower())
            if op is None:
                raise gcore.ComsolMCPError(
                    f"Unknown Boolean operation '{operation}'.",
                    hint=f"Use one of {sorted(set(_BOOLEAN_TYPES.values()))}.",
                    code="unknown_boolean",
                )
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, op, tag=tag, label=label)
            if input:
                gcore._set_object_selection(feature, "input", input)
            if subtract and op == "Difference":
                gcore._set_object_selection(feature, "input2", subtract)
            props: dict[str, Any] = dict(properties or {})
            if formula is not None:
                props.setdefault("formula", formula)
            if keep is not None:
                props.setdefault("keep", "on" if keep else "off")
            if intbnd is not None:
                props["intbnd"] = "on" if intbnd else "off"
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied,
                                      "input": input, "subtract": subtract}
            result["built"] = False
            if build:
                result.update(gcore.build(g, context=f"Building Boolean {canonical} '{info['tag']}'"))
                result["objects"] = gcore.object_names(g)
                result["counts"] = gcore.counts(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_boolean")

    # ------------------------------------------------------------------
    # 6. transforms
    # ------------------------------------------------------------------
    def geom_transform(operation: str, objects: list[str] | None = None,
                       displ: Any = None, pos: Any = None, axis: Any = None,
                       rot: Any = None, factor: Any = None, size: Any = None,
                       properties: dict[str, Any] | None = None,
                       tag: str | None = None, label: str | None = None,
                       build: bool = True, geometry: str = "geom1",
                       component: str | None = None, model: str | None = None) -> str:
        """Move, copy, rotate, scale, mirror, array or rigidly transform objects.

        Args:
            operation: Move | Copy | Rotate | Scale | Mirror | Array | RigidTransform.
            objects: object names to transform (e.g. ["blk1"]).
            displ: translation vector for Move/Copy/Array, e.g. ["0.1","0","0"].
            pos: center point for Rotate/Scale/Mirror, e.g. ["0.05","0.025","0"].
            axis: axis/normal vector for Rotate/Mirror, e.g. ["0","0","1"] or "z".
            rot: rotation angle in degrees (Rotate/RigidTransform).
            factor: scale factor (Scale), scalar or [sx,sy,sz].
            size: array size (Array): integer (linear) or [n1,n2,n3] (rectangular/3D).
            properties: extra COMSOL properties (e.g. {"keep": "on"}).
            tag: feature tag (None = automatic, e.g. mov1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            op = _TRANSFORM_TYPES.get((operation or "").strip().lower())
            if op is None:
                raise gcore.ComsolMCPError(
                    f"Unknown transform operation '{operation}'.",
                    hint=f"Use one of {sorted(set(_TRANSFORM_TYPES.values()))}.",
                    code="unknown_transform",
                )
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, op, tag=tag, label=label)
            if objects:
                gcore._set_object_selection(feature, "input", objects)
            computed: dict[str, Any] = {}
            sdim = int(g.getSDim())
            if op in ("Move", "Copy"):
                if displ is not None:
                    values = displ if isinstance(displ, (list, tuple)) else [displ]
                    for index, name in enumerate(("displx", "disply", "displz")):
                        if index < len(values):
                            computed[name] = _expressions(values[index])
                if pos is not None and op == "Move":
                    computed["specify"] = "pos"
                    computed["oldpos"] = "coord"
                    computed["oldposcoord"] = _expressions(pos)
                    computed["newpos"] = "coord"
                    for index, name in enumerate(("newposx", "newposy", "newposz")):
                        if isinstance(pos, (list, tuple)) and index < len(pos):
                            computed[name] = str(pos[index])
            elif op == "Rotate":
                if rot is not None:
                    computed["rot"] = rot
                if pos is not None:
                    computed["pos"] = _expressions(pos)
                if axis is not None and sdim == 3:
                    if isinstance(axis, str) and axis.lower() in ("x", "y", "z"):
                        computed["axistype"] = axis.lower()
                    else:
                        computed["axistype"] = "cartesian"
                        computed["ax3"] = _expressions(axis) if isinstance(axis, (list, tuple)) else [axis]
            elif op == "Scale":
                if factor is not None:
                    computed["factor"] = (_expressions(factor)
                                          if isinstance(factor, (list, tuple)) else str(factor))
                if pos is not None:
                    computed["pos"] = _expressions(pos)
            elif op == "Mirror":
                if pos is not None:
                    computed["pos"] = _expressions(pos)
                if axis is not None:
                    computed["axis"] = _expressions(axis) if isinstance(axis, (list, tuple)) else [axis]
            elif op == "Array":
                if size is not None:
                    if isinstance(size, (list, tuple)) and len(size) > 1:
                        computed["fullsize"] = [int(v) for v in size]
                        computed["type"] = "three-dimensional" if sdim == 3 else "rectangular"
                    else:
                        computed["size"] = int(size)
                if displ is not None:
                    values = displ if isinstance(displ, (list, tuple)) else [displ]
                    computed["displ"] = _expressions(values)
            elif op == "RigidTransform":
                if displ is not None:
                    computed["displ"] = _expressions(displ)
                if rot is not None:
                    computed["rot"] = rot
                if axis is not None and sdim == 3:
                    if isinstance(axis, str) and axis.lower() in ("x", "y", "z"):
                        computed["axistype"] = axis.lower()
                    else:
                        computed["axistype"] = "cartesian"
                        computed["ax3"] = _expressions(axis)
            props, skipped = _computed_props(feature, computed, properties)
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied,
                                      "skipped_properties": skipped, "objects": objects}
            result["built"] = False
            if build:
                result.update(gcore.build(g, context=f"Building {canonical} '{info['tag']}'"))
                result["object_names"] = gcore.object_names(g)
                result["counts"] = gcore.counts(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_transform")

    # ------------------------------------------------------------------
    # 7. extrude / revolve / sweep / loft / thicken / midsurface
    # ------------------------------------------------------------------
    def geom_extrude(distance: Any = 1.0, input_objects: list[str] | None = None,
                     scale: Any = None, twist: Any = None,
                     properties: dict[str, Any] | None = None,
                     tag: str | None = None, label: str | None = None,
                     build: bool = True, geometry: str = "geom1",
                     component: str | None = None, model: str | None = None) -> str:
        """Extrude 2D work-plane objects (or planar faces) into 3D.

        Args:
            distance: extrusion distance expression/humber, e.g. 0.2 or "0.2".
                A list creates several layers, e.g. [0.1, "0.2"].
            input_objects: work-plane tags/objects to extrude (None = objects of the
                last preceding work plane).
            scale: scale factor of the extrusion top (optional).
            twist: twist angle in degrees (optional).
            properties: extra COMSOL properties for the Extrude feature.
            tag: feature tag (None = automatic, e.g. ext1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, "Extrude", tag=tag, label=label)
            if input_objects:
                gcore._set_object_selection(feature, "input", input_objects)
            props: dict[str, Any] = dict(properties or {})
            if distance is not None:
                if isinstance(distance, (list, tuple)):
                    props.setdefault("distance", _expressions(distance))
                else:
                    props.setdefault("distance", str(distance))
            if scale is not None:
                props.setdefault("scale", _expressions(scale)
                                 if isinstance(scale, (list, tuple)) else str(scale))
            if twist is not None:
                props.setdefault("twist", str(twist))
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied}
            if build:
                result.update(gcore.build(g, context=f"Building Extrude '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_extrude")

    def geom_revolve(angle: float = 360.0, input_objects: list[str] | None = None,
                     pos: Any = None, axis: Any = None,
                     properties: dict[str, Any] | None = None,
                     tag: str | None = None, label: str | None = None,
                     build: bool = True, geometry: str = "geom1",
                     component: str | None = None, model: str | None = None) -> str:
        """Revolve 2D work-plane objects into 3D.

        Args:
            angle: revolution angle in degrees (360 = full revolution).
            input_objects: work-plane tags/objects to revolve (None = last work plane).
            pos: point on the axis in the work-plane local system, e.g. [0, 0].
            axis: axis direction in the work-plane local system, e.g. [0, 1].
            properties: extra COMSOL properties (e.g. {"axistype": "2d"}).
            tag: feature tag (None = automatic, e.g. rev1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, "Revolve", tag=tag, label=label)
            if input_objects:
                gcore._set_object_selection(feature, "input", input_objects)
            props: dict[str, Any] = dict(properties or {})
            if float(angle) >= 359.999:
                props.setdefault("angtype", "full")
            else:
                props.setdefault("angtype", "specang")
                props.setdefault("angle1", "0")
                props.setdefault("angle2", str(angle))
            if pos is not None:
                props.setdefault("pos", _expressions(pos))
            if axis is not None:
                props.setdefault("axis", _expressions(axis))
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied}
            if build:
                result.update(gcore.build(g, context=f"Building Revolve '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_revolve")

    def geom_sweep(entities: Any = None, entity_dim: int = 2,
                   spine: Any = None, properties: dict[str, Any] | None = None,
                   tag: str | None = None, label: str | None = None,
                   build: bool = True, geometry: str = "geom1",
                   component: str | None = None, model: str | None = None) -> str:
        """Sweep faces/edges/points along a spine curve.

        Args:
            entities: entities to sweep as {"object": [entity numbers]}, e.g.
                {"blk1": [3]}; or a flat list with a single object in the geometry.
            entity_dim: dimension of the entities to sweep (default 2 = faces).
            spine: spine edges as {"object": [edge numbers]}, e.g. {"ls1": [1]}.
            properties: extra COMSOL properties (e.g. {"keep": "on"}).
            tag: feature tag (None = automatic, e.g. swe1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, "Sweep", tag=tag, label=label)
            objects = _default_objects(g)
            pairs = _normalized_selection(entities, objects)
            sel = feature.selection("enttosweep")
            sel.init(jcast(int(entity_dim)))
            for obj, ids in pairs:
                sel.set(obj, jcast(ids))
            spine_pairs = _normalized_selection(spine, objects)
            for obj, ids in spine_pairs:
                feature.selection("edge").set(obj, jcast(ids))
            applied = gcore.apply_properties(feature, properties)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied}
            if build:
                result.update(gcore.build(g, context=f"Building Sweep '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_sweep")

    def geom_loft(profiles: list[str] | None = None,
                  properties: dict[str, Any] | None = None,
                  tag: str | None = None, label: str | None = None,
                  build: bool = True, geometry: str = "geom1",
                  component: str | None = None, model: str | None = None) -> str:
        """Loft between a list of profile faces/edges/points.

        Args:
            profiles: geometry object names used as loft profiles, in order,
                e.g. ["wp1", "wp2"] or named-selection tags.
            properties: extra COMSOL properties (e.g. {"unite": "on"}).
            tag: feature tag (None = automatic, e.g. loft1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, "Loft", tag=tag, label=label)
            if profiles:
                try:
                    feature.selection("profile").set(jcast([str(p) for p in profiles]))
                except Exception:
                    gcore._set_object_selection(feature, "profile", profiles)
            applied = gcore.apply_properties(feature, properties)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied, "profiles": profiles}
            if build:
                result.update(gcore.build(g, context=f"Building Loft '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_loft")

    def geom_thicken(objects: list[str] | None = None, entities: Any = None,
                     entity_dim: int | None = None, thickness: Any = None,
                     offset: str | None = None,
                     upthick: Any = None, downthick: Any = None, keep: bool | None = None,
                     properties: dict[str, Any] | None = None,
                     tag: str | None = None, label: str | None = None,
                     build: bool = True, geometry: str = "geom1",
                     component: str | None = None, model: str | None = None) -> str:
        """Thicken surfaces/boundaries into a solid shell (3D) or 2D thicken.

        In 3D the COMSOL ``Thicken`` feature operates on whole SURFACE objects
        (e.g. a primitive created with ``properties={"type": "surface"}``) and
        turns them into solid shells; in 2D ``Thicken2D`` operates on boundary
        edges.

        Args:
            objects: surface object names to thicken (3D), e.g. ["blk1"]
                (None = all current objects). In 2D these are ignored.
            entities: boundaries to thicken as {"object": [edge numbers]} (2D only).
            entity_dim: entity dimension for the 2D selection (default 1 = boundaries).
            thickness: total thickness (symmetric offset), e.g. 0.002.
            offset: "symmetric" (default) or "asymmetric".
            upthick: upward thickness for asymmetric offset.
            downthick: downward thickness for asymmetric offset.
            keep: keep input objects.
            properties: extra COMSOL properties.
            tag: feature tag (None = automatic, e.g. thi1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            sdim = int(g.getSDim())
            if sdim == 3:
                ftype = "Thicken"
                feature, canonical = gcore.create_feature(g, ftype, tag=tag, label=label)
                targets = objects or (list(entities.keys()) if isinstance(entities, dict) else None)
                targets = targets or _default_objects(g)
                gcore.set_object_selection(feature, "input", targets)
            else:
                ftype = "Thicken2D"
                dim = int(entity_dim) if entity_dim is not None else 1
                feature, canonical = gcore.create_feature(g, ftype, tag=tag, label=label)
                pairs = _normalized_selection(entities, objects or _default_objects(g))
                sel = feature.selection("input")
                sel.init(jcast(dim))
                for obj, ids in pairs:
                    sel.set(obj, jcast(ids))
            props: dict[str, Any] = dict(properties or {})
            if offset is not None:
                props.setdefault("offset", offset)
            if thickness is not None:
                props.setdefault("totalthick", str(thickness))
            if upthick is not None:
                props.setdefault("upthick", str(upthick))
            if downthick is not None:
                props.setdefault("downthick", str(downthick))
            if keep is not None:
                props.setdefault("keep", "on" if keep else "off")
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied}
            result["built"] = False
            if build:
                result.update(gcore.build(g, context=f"Building {canonical} '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_thicken")

    def geom_midsurface(objects: list[str] | None = None,
                        properties: dict[str, Any] | None = None,
                        tag: str | None = None, label: str | None = None,
                        build: bool = True, geometry: str = "geom1",
                        component: str | None = None, model: str | None = None) -> str:
        """Extract the midsurface of thin solid objects (3D).

        Args:
            objects: solid object names to extract the midsurface from
                (None = all current objects).
            properties: extra COMSOL properties (e.g. {"keep": "on"}).
            tag: feature tag (None = automatic, e.g. mid1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, "Midsurface", tag=tag, label=label)
            targets = objects or _default_objects(g)
            if targets:
                try:
                    gcore._set_object_selection(feature, "input", targets)
                except Exception:
                    pass
            applied = gcore.apply_properties(feature, properties)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied, "objects": targets}
            if build:
                result.update(gcore.build(g, context=f"Building Midsurface '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_midsurface")

    # ------------------------------------------------------------------
    # 8. work plane / fillet / chamfer
    # ------------------------------------------------------------------
    def geom_workplane(quickplane: str = "xy", quickx: Any = None, quicky: Any = None,
                       quickz: Any = None, planetype: str | None = None,
                       features: list[dict[str, Any]] | None = None,
                       properties: dict[str, Any] | None = None,
                       tag: str | None = None, label: str | None = None,
                       build: bool = True, geometry: str = "geom1",
                       component: str | None = None, model: str | None = None) -> str:
        """Create a work plane (and optionally 2D features inside it).

        Args:
            quickplane: coordinate plane of a quick work plane: xy | yz | zx | yx | zy | xz.
            quickx/quicky/quickz: offset coordinate of the plane (depends on quickplane).
            planetype: advanced work plane definition type (None = "quick").
            features: 2D features created inside the work plane, each a dict like
                {"type": "Rectangle", "size": ["1","0.5"], "pos": ["0","0"]}.
                Supported keys: type, tag, label, properties (+ the primitive aliases
                size/pos/r/rot/semiaxes).
            properties: extra WorkPlane properties.
            tag: feature tag (None = automatic, e.g. wp1).
            label: display label.
            build: build the sequence after creating/building the plane (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            feature, canonical = gcore.create_feature(g, "WorkPlane", tag=tag, label=label)
            props: dict[str, Any] = dict(properties or {})
            if planetype:
                props.setdefault("planetype", planetype)
            else:
                props.setdefault("quickplane", quickplane)
                if quickx is not None:
                    props.setdefault("quickx", str(quickx))
                if quicky is not None:
                    props.setdefault("quicky", str(quicky))
                if quickz is not None:
                    props.setdefault("quickz", str(quickz))
            applied = gcore.apply_properties(feature, props)
            inner = feature.geom()
            created_inner: list[dict[str, Any]] = []
            for spec in features or []:
                spec = dict(spec)
                inner_type = spec.pop("type", None) or spec.pop("kind", None)
                if not inner_type:
                    raise gcore.ComsolMCPError(
                        "Every work plane feature needs a 'type' (e.g. Rectangle, Circle).",
                        hint='Example: {"type": "Rectangle", "size": ["1","0.5"]}.',
                        code="missing_feature_type",
                    )
                inner_tag = spec.pop("tag", None)
                inner_label = spec.pop("label", None)
                inner_props: dict[str, Any] = dict(spec.pop("properties", None) or {})
                inner_props.update(_primitive_props(inner_type, spec))
                inner_feature, inner_canonical = gcore.create_feature(
                    inner, inner_type, tag=inner_tag, label=inner_label)
                applied_inner = gcore.apply_properties(inner_feature, inner_props)
                created_inner.append({"tag": jstr(inner_feature.tag()),
                                      "type": inner_canonical,
                                      "applied_properties": applied_inner})
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied,
                                      "inner_features": created_inner}
            if build:
                gcore.build(g, context=f"Building WorkPlane '{info['tag']}'")
                result["built"] = True
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_workplane")

    def geom_fillet(entities: Any = None, objects: list[str] | None = None,
                    radius: Any = 0.1, properties: dict[str, Any] | None = None,
                    tag: str | None = None, label: str | None = None,
                    build: bool = True, geometry: str = "geom1",
                    component: str | None = None, model: str | None = None) -> str:
        """Round corners/edges with a fillet (2D vertices or 3D edges).

        Args:
            entities: vertices to fillet in 2D as {"object": [vertex numbers]},
                or edges in 3D as {"object": [edge numbers]}. A flat list is
                accepted when the geometry has exactly one object.
            objects: object names (needed for a flat entity list with several objects).
            radius: fillet radius in geometry length units, e.g. 0.1.
            properties: extra COMSOL properties.
            tag: feature tag (None = automatic, e.g. fil1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            sdim = int(g.getSDim())
            ftype = "Fillet3D" if sdim == 3 else "Fillet"
            sel_name = "edge" if sdim == 3 else "point"
            feature, canonical = gcore.create_feature(g, ftype, tag=tag, label=label)
            pairs = _normalized_selection(entities, objects or _default_objects(g))
            for obj, ids in pairs:
                feature.selection(sel_name).set(obj, jcast(ids))
            props: dict[str, Any] = dict(properties or {})
            props.setdefault("radius", str(radius))
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied,
                                      "selected": [{"object": o, "entities": i} for o, i in pairs]}
            if build:
                result.update(gcore.build(g, context=f"Building {canonical} '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_fillet")

    def geom_chamfer(entities: Any = None, objects: list[str] | None = None,
                     distance: Any = None, properties: dict[str, Any] | None = None,
                     tag: str | None = None, label: str | None = None,
                     build: bool = True, geometry: str = "geom1",
                     component: str | None = None, model: str | None = None) -> str:
        """Bevel corners/edges with a chamfer (2D vertices or 3D edges).

        Args:
            entities: vertices to chamfer in 2D as {"object": [vertex numbers]},
                or edges in 3D as {"object": [edge numbers]}.
            objects: object names (for a flat entity list).
            distance: chamfer distance in length units (2D "dist"; 3D uses the
                COMSOL Chamfer3D radius-like property with the same value).
            properties: extra COMSOL properties (may override distance).
            tag: feature tag (None = automatic, e.g. cha1).
            label: display label.
            build: build after creation (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            sdim = int(g.getSDim())
            ftype = "Chamfer3D" if sdim == 3 else "Chamfer"
            sel_name = "edge" if sdim == 3 else "point"
            feature, canonical = gcore.create_feature(g, ftype, tag=tag, label=label)
            pairs = _normalized_selection(entities, objects or _default_objects(g))
            for obj, ids in pairs:
                feature.selection(sel_name).set(obj, jcast(ids))
            props: dict[str, Any] = dict(properties or {})
            if distance is not None:
                props.setdefault("dist" if sdim == 2 else "radius", str(distance))
            applied = gcore.apply_properties(feature, props)
            info = gcore.feature_info(feature)
            result: dict[str, Any] = {"tag": info["tag"], "type": canonical,
                                      "applied_properties": applied}
            if build:
                result.update(gcore.build(g, context=f"Building {canonical} '{info['tag']}'"))
                result["counts"] = gcore.counts(g)
                result["objects"] = gcore.object_names(g)
            return result
        return run_tool(_run, context="geom_chamfer")

    # ------------------------------------------------------------------
    # 9. import / export
    # ------------------------------------------------------------------
    def geom_import(filename: str, tag: str | None = None, label: str | None = None,
                    properties: dict[str, Any] | None = None, build: bool = True,
                    geometry: str = "geom1", component: str | None = None,
                    model: str | None = None) -> str:
        """Import a CAD or mesh file into the geometry sequence (STEP/IGES/DXF/STL...).

        Args:
            filename: absolute path to the file (STL, STEP, IGES, DXF, mphbin, ...).
            tag: feature tag (None = automatic, e.g. imp1).
            label: display label.
            properties: extra Import properties, e.g. {"importtype": "full3d",
                "type": "cad", "repairgeom": "on"} (COMSOL auto-detects most formats).
            build: build after importing (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry, component)
            result = gcore.import_geometry(g, filename, tag=tag, properties=properties,
                                           label=label)
            result["built"] = True
            result["features"] = gcore.user_feature_tags(g)
            return result
        return run_tool(_run, context="geom_import")

    def geom_export(export_type: str = "stl", path: str | None = None,
                    objects: list[str] | None = None, geometry: str = "geom1",
                    model: str | None = None) -> str:
        """Export geometry objects to a CAD/mesh file (STL, STEP, IGES, DXF, ACIS...).

        Args:
            export_type: stl | stlascii | step | iges | dxf | acisbin | acisascii |
                parasolidbin | parasolidascii | nativebin | nativeascii.
                (VTK/3MF are not supported by COMSOL geometry export.)
            path: output file path; when omitted the file goes to the artifact
                workspace with an automatic name.
            objects: geometry object names to export (None = current objects).
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        Returns the absolute file path, size and confirmed existence.
        """
        def _run():
            m, _, _, g, _ = _geom(model, geometry)
            canonical = gcore.normalize_export_type(export_type)
            if path:
                target = Path(path).expanduser()
                if not target.is_absolute():
                    target = workspace.run_dir(kind="geom_export") / target
                target.parent.mkdir(parents=True, exist_ok=True)
            else:
                out_dir = workspace.run_dir(kind="geom_export")
                target = workspace.unique_path(out_dir, f"{geometry}_export",
                                               gcore.export_extension(canonical))
            return gcore.export_geometry(g, str(target), canonical, objects=objects)
        return run_tool(_run, context="geom_export")

    # ------------------------------------------------------------------
    # 10. selection features (inside the geometry sequence)
    # ------------------------------------------------------------------
    def geom_selection_actions(selection_type: str, tag: str | None = None,
                               entity_dim: int = 2,
                               entities: dict[str, list[int]] | None = None,
                               xmin: Any = None, xmax: Any = None,
                               ymin: Any = None, ymax: Any = None,
                               zmin: Any = None, zmax: Any = None,
                               condition: str | None = None,
                               pos: Any = None, r: Any = None,
                               axis: Any = None, input: list[str] | None = None,
                               add: list[str] | None = None,
                               subtract: list[str] | None = None,
                               expression: str | None = None,
                               cumulative: str | None = None,
                               properties: dict[str, Any] | None = None,
                               label: str | None = None, build: bool = True,
                               geometry: str = "geom1", component: str | None = None,
                               model: str | None = None) -> str:
        """Create a geometry-sequence selection feature and return matched entity numbers.

        The returned numbers are GLOBAL entity numbers of the finalized geometry
        (the same numbering physics boundary conditions use), so they can be
        passed straight to physics/material/feature selections.

        Args:
            selection_type: BoxSelection | BallSelection | CylinderSelection |
                DiskSelection | ExplicitSelection | AdjacentSelection | UnionSelection |
                IntersectionSelection | DifferenceSelection | ComplementSelection |
                LogicalExpressionSelection.
            tag: selection feature tag (None = automatic, e.g. boxsel1).
            entity_dim: entity dimension to select: 3=domains, 2=boundaries, 1=edges,
                0=points, -1=whole objects (default 2).
            entities: explicit entities for ExplicitSelection as {"object": [ids]}.
            xmin/xmax/ymin/ymax/zmin/zmax: box limits (BoxSelection); null = unbounded.
            condition: intersects | inside | somevertex | allvertices.
            pos: position for BallSelection ([x,y,z]) or CylinderSelection/DiskSelection
                (Disk: [x,y]; Cylinder: 3D base point).
            r: radius (Ball/Cylinder/Disk) or cylinder outer radius.
            axis: axis for CylinderSelection, e.g. ["0","0","1"] or "z".
            input/add/subtract: tags of *preceding* selection features used by the
                set-operation selections (Union/Intersection/Difference/Complement/
                Adjacent/LogicalExpression).
            expression: logical expression for LogicalExpressionSelection, e.g.
                "sel1&!sel2" (use input tags).
            cumulative: also create a cumulative selection with this tag and let the
                new feature contribute to it.
            properties: extra selection feature properties (e.g. {"selshow": "off"}).
            label: display label.
            build: build the geometry after creating the selection (default true).
            geometry: geometry sequence tag (default "geom1").
            component: component tag (None = auto).
            model: model name/tag (None = current model).
        """
        def _run():
            _, jm, _, g, gtag = _geom(model, geometry, component)
            props: dict[str, Any] = dict(properties or {})
            stype = (selection_type or "").strip().lower()
            if stype.startswith("box"):
                for key, value in (("xmin", xmin), ("xmax", xmax), ("ymin", ymin),
                                   ("ymax", ymax), ("zmin", zmin), ("zmax", zmax)):
                    if value is not None:
                        props[key] = str(value)
            elif stype.startswith("ball"):
                if pos is not None:
                    values = list(pos)
                    for index, key in enumerate(("posx", "posy", "posz")):
                        if index < len(values):
                            props[key] = str(values[index])
                if r is not None:
                    props["r"] = str(r)
            elif stype.startswith("cylinder"):
                if pos is not None:
                    props["pos"] = _expressions(pos)
                if r is not None:
                    props["r"] = str(r)
                if axis is not None:
                    if isinstance(axis, str) and axis.lower() in ("x", "y", "z"):
                        props["axistype"] = axis.lower()
                    else:
                        props["axistype"] = "cartesian"
                        props["ax3"] = _expressions(axis)
            elif stype.startswith("disk"):
                if pos is not None:
                    values = list(pos)
                    for index, key in enumerate(("posx", "posy")):
                        if index < len(values):
                            props[key] = str(values[index])
                if r is not None:
                    props["r"] = str(r)
            if condition is not None:
                props["condition"] = condition
            if input:
                props["input"] = [str(t) for t in input]
            if add:
                props["add"] = [str(t) for t in add]
            if subtract:
                props["subtract"] = [str(t) for t in subtract]
            if expression is not None:
                props["expression"] = expression
            cumulative_tag = None
            if cumulative:
                cumulative_tag = str(cumulative)
                try:
                    g.selection().create(cumulative_tag, "CumulativeSelection")
                except Exception as exc:
                    raise gcore.ComsolMCPError(
                        f"Could not create cumulative selection '{cumulative_tag}': {exc}",
                        hint="Use a unique tag, or omit 'cumulative'.",
                        code="cumulative_selection_failed",
                    ) from exc
                props.setdefault("contributeto", cumulative_tag)
            feature = gcore.create_selection_feature(
                g, selection_type, tag=tag, entity_dim=int(entity_dim),
                properties=props, explicit=entities, label=label)
            # ExplicitSelection uses an entity selection named "selection";
            # all other selection features store their result as a cumulative
            # geometry selection with the feature tag.
            info = gcore.feature_info(feature)
            resolved = gcore.resolve_selection(jm, g, gtag, info["tag"], int(entity_dim))
            result: dict[str, Any] = {
                "tag": info["tag"],
                "type": info["type"],
                "entity_dim": int(entity_dim),
                "matched": resolved.get("entities"),
                "n_matched": len(resolved.get("entities") or []) if resolved.get("entities") is not None else None,
                "objects": resolved.get("objects"),
                "source": resolved.get("source"),
                "cumulative": cumulative_tag,
                "features": gcore.user_feature_tags(g),
                "counts": gcore.counts(g),
            }
            return result
        return run_tool(_run, context="geom_selection_actions")

    # ------------------------------------------------------------------
    # 11. feature editing
    # ------------------------------------------------------------------
    def geom_delete_feature(tag: str, geometry: str = "geom1",
                            model: str | None = None) -> str:
        """Delete a feature from a geometry sequence.

        Args:
            tag: feature tag to delete (e.g. "cyl1"; the automatic "fin" cannot be deleted).
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            feature = gcore.get_feature(g, tag)
            if tag in gcore._FINALIZE_TAGS:
                raise gcore.ComsolMCPError(
                    "The automatic Finalize feature cannot be deleted.",
                    hint="Delete user features instead (see geom_stats for tags).",
                    code="cannot_delete_finalize",
                )
            try:
                g.feature().remove(tag)
            except Exception as exc:
                raise gcore.translate(exc, context=f"Deleting geometry feature '{tag}'") from exc
            return {"removed": tag, "features": gcore.user_feature_tags(g)}
        return run_tool(_run, context="geom_delete_feature")

    def geom_reorder_feature(tag: str, index: int, geometry: str = "geom1",
                             model: str | None = None) -> str:
        """Move a feature to a new position in the geometry build order.

        Args:
            tag: feature tag to move.
            index: target 0-based position among user features (0 = first).
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            gcore.get_feature(g, tag)
            try:
                g.feature().move(tag, jcast(int(index)))
            except Exception as exc:
                raise gcore.translate(exc, context=f"Moving geometry feature '{tag}' to index {index}") from exc
            return {"moved": tag, "index": int(index),
                    "features": gcore.user_feature_tags(g),
                    "build": gcore.build(g, context="Rebuilding after reorder")}
        return run_tool(_run, context="geom_reorder_feature")

    def geom_get_properties(tag: str, include_allowed: bool = False,
                            geometry: str = "geom1",
                            model: str | None = None) -> str:
        """Return all properties of a geometry feature (with value types).

        Args:
            tag: feature tag (e.g. "blk1").
            include_allowed: include allowed values (validates enums such as "on"/"off").
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            feature = gcore.get_feature(g, tag)
            return {"tag": tag, "feature": gcore.feature_info(feature),
                    "properties": gcore.get_feature_properties(
                        feature, include_types=True, include_allowed=include_allowed)}
        return run_tool(_run, context="geom_get_properties")

    def geom_set_properties(tag: str, properties: dict[str, Any],
                            build: bool = False, geometry: str = "geom1",
                            model: str | None = None) -> str:
        """Set properties on a geometry feature (expressions may include units).

        Args:
            tag: feature tag (e.g. "blk1").
            properties: dict of property name -> value, e.g. {"size": ["0.2","0.1","0.05"]}
                or {"r": "0.01"}. Invalid names return the available properties.
            build: rebuild the geometry after setting (default false).
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            feature = gcore.get_feature(g, tag)
            applied = gcore.apply_properties(feature, properties)
            result: dict[str, Any] = {"tag": tag, "applied_properties": applied}
            if build:
                result.update(gcore.build(g, context=f"Rebuilding after setting '{tag}'"))
                result["counts"] = gcore.counts(g)
                result["bbox"] = _try(gcore.bbox, g)
            return result
        return run_tool(_run, context="geom_set_properties")

    def geom_rename_feature(tag: str, label: str | None = None,
                            new_tag: str | None = None, geometry: str = "geom1",
                            model: str | None = None) -> str:
        """Change a feature's display label and/or its tag.

        Args:
            tag: current feature tag.
            label: new display label (None = keep).
            new_tag: new programmatic tag (None = keep). Referenced selections may
                need updating afterwards.
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, _, _, g, _ = _geom(model, geometry)
            feature = gcore.get_feature(g, tag)
            if label is not None:
                feature.label(label)
            if new_tag:
                try:
                    feature.tag(new_tag)
                except Exception as exc:
                    raise gcore.translate(exc, context=f"Renaming feature tag '{tag}' -> '{new_tag}'") from exc
            return {"tag": new_tag or tag, "label": label,
                    "features": gcore.user_feature_tags(g)}
        return run_tool(_run, context="geom_rename_feature")

    # ------------------------------------------------------------------
    # 12. measurement
    # ------------------------------------------------------------------
    def geom_measure(entity_dim: int = 3, entities: list[int] | None = None,
                     geometry: str = "geom1", model: str | None = None) -> str:
        """Measure volume/area/length/bbox of selected entities on the finalized geometry.

        Args:
            entity_dim: 3 = domains (volume), 2 = boundaries/faces (area),
                1 = edges (length), 0 = points (coordinates). In 2D: 2 = domains
                (area), 1 = boundaries (length), 0 = points.
            entities: 1-based global entity numbers (None = all entities of that dimension).
            geometry: geometry sequence tag (default "geom1").
            model: model name/tag (None = current model).
        Returns the primary metric (volume/area/length), bbox, vertex coords and
        the selected entity list.
        """
        def _run():
            _, _, comp, g, _ = _geom(model, geometry)
            return gcore.measure(comp, g, int(entity_dim), entities)
        return run_tool(_run, context="geom_measure")

    # ------------------------------------------------------------------
    # registration
    # ------------------------------------------------------------------
    for fn in (
        geom_list, geom_create, geom_build, geom_run_feature, geom_validate,
        geom_stats, geom_bbox, geom_entity_info, geom_add, geom_primitive,
        geom_boolean, geom_transform, geom_extrude, geom_revolve, geom_sweep,
        geom_loft, geom_thicken, geom_midsurface, geom_workplane, geom_fillet,
        geom_chamfer, geom_import, geom_export, geom_selection_actions,
        geom_delete_feature, geom_reorder_feature, geom_get_properties,
        geom_set_properties, geom_rename_feature, geom_measure,
    ):
        add_tool(server, fn)


# ---------------------------------------------------------------------------
# Small helpers used by several tools (module level, pure Python)
# ---------------------------------------------------------------------------

def _try(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


def _point_row_matrix(pos: Any) -> Any:
    """Build a COMSOL ``p`` matrix for a Point feature (3 rows x 1 column)."""
    values = list(pos) if isinstance(pos, (list, tuple)) else [pos]
    return [[str(v)] for v in values]


def _primitive_props(inner_type: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Translate primitive alias keywords to COMSOL properties (work plane features)."""
    props: dict[str, Any] = {}
    kind = str(inner_type).strip().lower()
    if kind.startswith("rect"):
        if spec.get("size") is not None:
            props["size"] = _expressions(spec["size"])
        if spec.get("pos") is not None:
            props["pos"] = _expressions(spec["pos"])
    elif kind.startswith("square"):
        if spec.get("size") is not None:
            props["size"] = spec["size"]
        if spec.get("pos") is not None:
            props["pos"] = _expressions(spec["pos"])
    elif kind.startswith("circle"):
        if spec.get("r") is not None:
            props["r"] = spec["r"]
        if spec.get("pos") is not None:
            props["pos"] = _expressions(spec["pos"])
    elif kind.startswith("ellipse"):
        if spec.get("semiaxes") is not None:
            props["semiaxes"] = _expressions(spec["semiaxes"])
        elif spec.get("size") is not None:
            props["semiaxes"] = _expressions(spec["size"])
        if spec.get("pos") is not None:
            props["pos"] = _expressions(spec["pos"])
    elif kind.startswith("polygon"):
        points = spec.get("points")
        if points:
            props["x"] = _expressions([p[0] for p in points])
            props["y"] = _expressions([p[1] for p in points])
    elif kind.startswith("linesegment"):
        if spec.get("points") is not None and len(spec["points"]) >= 2:
            props["coord1"] = _expressions(spec["points"][0])
            props["coord2"] = _expressions(spec["points"][1])
    if spec.get("rot") is not None:
        props["rot"] = spec["rot"]
    return props
