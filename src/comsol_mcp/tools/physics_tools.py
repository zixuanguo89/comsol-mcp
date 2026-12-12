"""MCP tools: physics interfaces, boundary conditions and multiphysics couplings.

Covers the full physics-building workflow of COMSOL Multiphysics 6.4:

* list/add/remove/rename physics interfaces (catalog validated, dimension aware),
* generic feature creation (domains, boundaries, edges, points, sub-features)
  with selection and property assignment,
* ergonomic boundary-condition aliases (``temperature``, ``heat_flux``,
  ``convection``, ``inlet``, ``fixed``, ``ground``, ``port``, ...) for the most
  used physics interfaces,
* interface-level property groups (``Physics.prop()``: equation form, physical
  model properties, ...),
* multiphysics couplings (``ThermalExpansion``, ``NonIsothermalFlow``,
  ``ElectromagneticHeating``, ...).

All COMSOL access goes through :func:`run_tool` (single serialized worker
thread); values are written with :func:`jutil.jset` so JPype overload resolution
never fails.
"""

from __future__ import annotations

from typing import Any

from .. import catalog as type_catalog
from ..core import physics as ph
from ..core.jutil import jcast, jprops, jstr
from ..errors import ComsolMCPError
from .common import App, add_tool, dumps, run_tool, short_exc


def register(server, app: App) -> None:
    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _model(model: str | None):
        return app.models.get(model)

    def _model_java(model: str | None):
        return _model(model).java

    def _interface_context(interface: str, model: str | None):
        jm = _model_java(model)
        comp_tag, physics = ph.find_interface(jm, interface)
        sdim = ph.interface_space_dim(jm, comp_tag, physics)
        return jm, comp_tag, physics, sdim

    def _compact(properties: dict[str, Any] | None) -> dict[str, Any]:
        return ph.compact_properties(properties or {})

    # ==================================================================
    # Physics interfaces
    # ==================================================================

    def phys_list(model: str | None = None) -> str:
        """List every physics interface in the model.

        Returns, per interface: component, tag, label, type (e.g. "HeatTransfer"),
        target geometry tag, space dimension, feature count and active state.

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            interfaces = [ph.interface_info(jm, comp_tag, tag, physics)
                          for comp_tag, tag, physics in ph.all_physics(jm)]
            return {"interfaces": interfaces, "count": len(interfaces)}
        return run_tool(_run, context="phys_list")

    def phys_add(type: str, tag: str | None = None, label: str | None = None,
                 geom: str | None = None, component: str | None = None,
                 extra_dims: list[str] | None = None, model: str | None = None) -> str:
        """Add a physics interface or multiphysics interface to a component.

        The type is first looked up in the COMSOL 6.4 catalog (949 interfaces).
        Types outside the catalog are still attempted, so multiphysics
        interfaces/couplings that COMSOL only exposes at runtime also work:
        ``FluidStructureInteraction`` (creates spf + solid + moving mesh),
        ``NonIsothermalFlow``, ``TwoPhaseFlowPhaseField`` (needs LaminarFlow and
        PhaseField to exist first), ``TwoPhaseFlowLevelSet``, ...

        Args:
            type: catalog interface type, e.g. "HeatTransfer", "SolidMechanics",
                  "LaminarFlow", "Electrostatics", "PressureAcoustics",
                  "ElectromagneticWavesFrequencyDomain", "DilutedSpecies",
                  or a multiphysics interface such as "FluidStructureInteraction".
                  Tag prefixes ("ht") and descriptions are accepted too.
            tag: interface tag (None = catalog default prefix + number, e.g. "ht").
            label: optional display label (e.g. "Heat Transfer in Solids").
            geom: target geometry tag (None = first geometry of the component).
            component: component tag (None = first component).
            extra_dims: optional extra-dimension tags for reduced models.
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            canonical = ph.canonical_interface_type(type)
            known = canonical is not None
            candidate = canonical or str(type).strip()
            comp_tag = component or ph.default_component(jm)
            geom_tag = geom or ph.first_geometry(jm, comp_tag)
            space_dim = ph.geometry_space_dim(jm, comp_tag, geom_tag)
            if known and not ph.interface_supported_in_dimension(canonical, space_dim):
                raise ComsolMCPError(
                    f"Physics interface '{canonical}' is not available in "
                    f"{space_dim}D (geometry '{geom_tag}').",
                    hint=(f"'{canonical}' exists in: "
                          f"{ph.supported_dimension_labels(canonical)}. "
                          "Create/choose a geometry in a supported dimension."),
                    code="interface_dimension_mismatch",
                    details={"supported_dimensions": ph.supported_dimension_labels(canonical)},
                )
            container = ph.component_node(jm, comp_tag).physics()
            existing = [jstr(t) for t in container.tags()]
            new_tag = tag or ph.next_tag(
                existing, (ph.interface_tag_prefix(canonical) if known else "") or candidate[:3].lower())
            if new_tag in existing:
                raise ComsolMCPError(
                    f"A physics interface with tag '{new_tag}' already exists.",
                    hint=f"Existing interfaces: {existing}. Use phys_rename or pick another tag.",
                    code="duplicate_tag",
                )
            # COMSOL exposes two families of "physics" nodes: real interfaces
            # (physics().create) and multiphysics couplings that carry their own
            # dependent variables (multiphysics().create, e.g. TwoPhaseFlowPhaseField).
            # Try the physics container first, then fall back to multiphysics.
            created = None
            created_in = "physics"
            first_error: Exception | None = None
            try:
                if extra_dims:
                    created = container.create(new_tag, candidate, geom_tag,
                                               jcast([str(dim) for dim in extra_dims]))
                else:
                    created = container.create(new_tag, candidate, geom_tag)
            except Exception as exc:
                first_error = exc
            if created is None:
                try:
                    coupling_container = ph.component_node(jm, comp_tag).multiphysics()
                    coupling_existing = [jstr(t) for t in coupling_container.tags()]
                    if new_tag in coupling_existing:
                        raise ComsolMCPError(
                            f"A multiphysics node with tag '{new_tag}' already exists.",
                            hint=f"Existing couplings: {coupling_existing}.",
                            code="duplicate_tag",
                        )
                    created = coupling_container.create(new_tag, candidate, geom_tag)
                    created_in = "multiphysics"
                except Exception as exc:
                    raise ComsolMCPError(
                        f"COMSOL could not create physics interface '{candidate}': "
                        f"{short_exc(first_error) or exc}",
                        hint=("Check that the interface type is valid for this geometry "
                              "dimension and that its license is available. "
                              f"Close catalog matches: {ph.suggest_interface_type(str(type))}. "
                              "Multiphysics couplings (TwoPhaseFlowPhaseField, "
                              "TwoPhaseFlowLevelSet, ...) are created the same way and "
                              "need their constituent interfaces (LaminarFlow, PhaseField) "
                              "to exist first."),
                        code="interface_create_failed",
                    ) from exc
            if label:
                created.label(str(label))
            payload = ph.interface_info(jm, comp_tag, new_tag, created)
            payload["known_type"] = known
            payload["created_in"] = created_in
            return payload
        return run_tool(_run, context="phys_add")

    def phys_info(interface: str, model: str | None = None) -> str:
        """Show one physics interface: type, label, geometry, dimension, features,
        dependent-variable fields, interface-level property groups and BC aliases.

        Args:
            interface: interface tag, label or type (e.g. "ht").
            model: model name/tag (None = current model).
        """
        def _run():
            jm, comp_tag, physics, space_dim = _interface_context(interface, model)
            payload = ph.interface_info(jm, comp_tag, ph.tag_of(physics), physics)
            payload["space_dim"] = space_dim
            payload["features"] = ph.flat_features(physics)
            payload["fields"] = ph.interface_fields(physics)
            payload["property_groups"] = [
                {"tag": group["tag"], "label": group["label"]}
                for group in ph.interface_property_groups(physics, include_values=False)]
            payload["bc_aliases"] = {
                name: {"feature_type": rule.feature_type, "entity": rule.entity,
                       "description": rule.description,
                       "properties": rule.properties}
                for name, rule in ph.bc_aliases(ph.type_of(physics)).items()
            }
            return payload
        return run_tool(_run, context="phys_info")

    def phys_remove(interface: str, model: str | None = None) -> str:
        """Remove a physics interface (and all its features) from the model.

        Args:
            interface: interface tag, label or type (e.g. "ht").
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            comp_tag, physics = ph.find_interface(jm, interface)
            tag = jstr(physics.tag())
            ph.component_node(jm, comp_tag).physics().remove(tag)
            remaining = [t for t in (jstr(t) for t in
                                     ph.component_node(jm, comp_tag).physics().tags())]
            return {"removed": tag, "component": comp_tag, "remaining": remaining}
        return run_tool(_run, context="phys_remove")

    def phys_rename(interface: str, new_label: str | None = None,
                    new_tag: str | None = None, model: str | None = None) -> str:
        """Rename a physics interface (display label and/or programmatic tag).

        Args:
            interface: current interface tag or label.
            new_label: new display label shown in the COMSOL GUI (optional).
            new_tag: new programmatic tag (optional; must be unique).
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            comp_tag, physics = ph.find_interface(jm, interface)
            old_tag = jstr(physics.tag())
            if new_tag:
                existing = [jstr(t) for t in
                            ph.component_node(jm, comp_tag).physics().tags()]
                if new_tag in existing and new_tag != old_tag:
                    raise ComsolMCPError(
                        f"Physics interface tag '{new_tag}' already exists.",
                        hint=f"Existing tags: {existing}.",
                        code="duplicate_tag",
                    )
                physics.tag(str(new_tag))
            if new_label:
                physics.label(str(new_label))
            return {"old_tag": old_tag, **ph.interface_info(jm, comp_tag,
                                                           jstr(physics.tag()), physics)}
        return run_tool(_run, context="phys_rename")

    # ==================================================================
    # Physics features (boundary conditions, domain settings, ...)
    # ==================================================================

    def phys_features(interface: str, include_properties: bool = False,
                      model: str | None = None) -> str:
        """Return the nested feature tree of a physics interface.

        Every node has tag, label, COMSOL type, active state, entity dimension,
        selected entities / named selection. Sub-features (e.g. "Plasticity"
        under the Linear Elastic Model) appear as nested ``children``.

        Args:
            interface: interface tag/label/type (e.g. "ht").
            include_properties: also return every property value (can be large).
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, space_dim = _interface_context(interface, model)
            tree = ph.feature_tree(physics, include_properties=include_properties)
            return {"interface": jstr(physics.tag()), "type": ph.type_of(physics),
                    "component": comp_tag, "space_dim": space_dim,
                    "features": tree, "count": len(tree)}
        return run_tool(_run, context="phys_features")

    def phys_list_features(interface: str, include_properties: bool = False,
                           model: str | None = None) -> str:
        """Return a flat list of all physics features (including sub-features).

        Nested features carry a ``parent`` tag. Useful to quickly find feature
        tags for phys_set_property / phys_set_selection.

        Args:
            interface: interface tag/label/type (e.g. "ht").
            include_properties: also return property values for every feature.
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, space_dim = _interface_context(interface, model)
            features = ph.flat_features(physics, include_properties=include_properties)
            return {"interface": jstr(physics.tag()), "type": ph.type_of(physics),
                    "component": comp_tag, "space_dim": space_dim,
                    "features": features, "count": len(features)}
        return run_tool(_run, context="phys_list_features")

    def phys_add_feature(interface: str, feature_type: str, tag: str | None = None,
                         label: str | None = None, entity_dim: int | None = None,
                         selection: Any = None, named_selection: str | None = None,
                         all_entities: bool = False,
                         properties: dict[str, Any] | None = None,
                         parent: str | None = None, model: str | None = None) -> str:
        """Create a physics feature (boundary condition, domain setting, ...).

        ``feature_type`` must be a COMSOL type valid for the interface (verified
        against the catalog and, ultimately, COMSOL). Use ``parent`` to create a
        sub-feature inside an existing feature (e.g. Plasticity under the Linear
        Elastic Model).

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature_type: COMSOL feature type, e.g. "TemperatureBoundary",
                          "HeatFluxBoundary", "HeatSource", "Fixed", "InletBoundary".
            tag: new feature tag (None = auto "prefixN").
            label: optional display label.
            entity_dim: entity dimension (3=domains, 2=boundaries, 1=edges,
                        0=points in 3D; None = domain dimension of the geometry).
            selection: entity list (e.g. [1,2,3]), "all", or a named-selection tag.
            named_selection: named selection tag to assign instead of entities.
            all_entities: select all entities of the feature's dimension.
            properties: property dict, e.g. {"T0": "400[K]"}.
            parent: parent feature tag (or nested path "lemm1/pl1") for sub-features.
            model: model name/tag (None = current model).
        """
        def _run():
            jm, comp_tag, physics, space_dim = _interface_context(interface, model)
            iface_type = ph.type_of(physics)
            parent_feature = ph.resolve_feature(physics, parent) if parent else None
            if parent_feature is None:
                canonical = (ph.canonical_feature_type(iface_type, feature_type, space_dim)
                             or ph.canonical_feature_type(iface_type, feature_type))
                if canonical is None:
                    suggestions = ph.suggest_feature(iface_type, str(feature_type), space_dim)
                    raise ComsolMCPError(
                        f"Feature type '{feature_type}' is not valid for physics "
                        f"interface '{iface_type}'.",
                        hint=(f"Use phys_feature_types(interface='{iface_type}') to list "
                              f"valid types. Close matches: {suggestions}."),
                        code="unknown_feature_type",
                        details={"suggestions": suggestions,
                                 "interface_type": iface_type},
                    )
                container = physics
                dim = int(entity_dim) if entity_dim is not None else int(space_dim)
            else:
                canonical = str(feature_type).strip()
                known = canonical in ph.all_feature_types()
                if not known:
                    suggestions = ph.suggest(canonical, ph.all_feature_types())
                    raise ComsolMCPError(
                        f"Unknown physics feature type '{feature_type}'.",
                        hint=f"Close matches: {suggestions}. "
                             "Sub-feature types are parent specific.",
                        code="unknown_feature_type",
                        details={"suggestions": suggestions},
                    )
                container = parent_feature
                dim = int(entity_dim) if entity_dim is not None else int(space_dim)
            existing = [jstr(t) for t in container.feature().tags()]
            new_tag = tag or ph.next_tag(existing, ph.feature_tag_prefix(canonical))
            if new_tag in existing:
                raise ComsolMCPError(
                    f"A feature with tag '{new_tag}' already exists in this container.",
                    hint=f"Existing tags: {existing}. Pick another tag.",
                    code="duplicate_tag",
                )
            try:
                created = container.create(new_tag, canonical, dim)
            except Exception as exc:
                if parent_feature is not None:
                    try:  # some sub-features take no explicit entity dimension
                        created = container.create(new_tag, canonical)
                    except Exception:
                        raise ComsolMCPError(
                            f"COMSOL could not create feature '{canonical}' "
                            f"(entity dim {dim}): {exc}",
                            hint=("Check that the feature type is valid for this "
                                  "parent, interface and entity dimension."),
                            code="feature_create_failed",
                        ) from exc
                else:
                    raise ComsolMCPError(
                        f"COMSOL could not create feature '{canonical}' (entity dim {dim}): {exc}",
                        hint=("Check that the feature type is valid for this interface "
                              "and entity dimension. Domain features use entity_dim=3 "
                              "in 3D, boundary features entity_dim=2."),
                        code="feature_create_failed",
                    ) from exc
            if label:
                created.label(str(label))
            selection_payload = None
            if named_selection or all_entities or selection is not None:
                selection_payload = ph.set_feature_selection(
                    created, entities=selection, named=named_selection,
                    all_entities=all_entities)
            applied = ph.set_node_properties(
                created, properties, description=f"{iface_type} feature '{new_tag}'")
            summary = ph.feature_summary(created)
            return {"interface": jstr(physics.tag()), "interface_type": iface_type,
                    "component": comp_tag, "feature": summary, "tag": new_tag,
                    "properties": _compact(applied),
                    "property_names": ph.available_properties(created)}
        return run_tool(_run, context="phys_add_feature")

    def phys_add_bc(interface: str, bc: str, selection: Any = None,
                    named_selection: str | None = None, all_entities: bool = False,
                    properties: dict[str, Any] | None = None,
                    tag: str | None = None, label: str | None = None,
                    entity_dim: int | None = None,
                    model: str | None = None) -> str:
        """Create a boundary/domain condition through a friendly alias.

        Aliases map to the real COMSOL feature type and property names, and pre-set
        any required switches (e.g. convection sets HeatFluxType=ConvectiveHeatFlux,
        radiation sets epsilon_rad_mat=userdef). If ``bc`` is not a known alias it
        may still be a raw COMSOL feature type valid for that interface.

        Verified aliases by interface type:
          HeatTransfer: temperature(T0), heat_flux(q0_input), convection(h,Text),
            radiation(epsilon_rad,Tamb), heat_source(Q0), initial(Tinit), insulation;
          SolidMechanics: fixed, prescribed_displacement(Direction+U0 vector),
            roller, initial(u), and three load types:
            boundary_load with F/load = per-area traction [N/m^2] (ForceArea +
            forceReferenceArea), total_force/force = total force [N] (TotalForce +
            force), pressure/p = normal pressure [Pa] (FollowerPressure +
            pressure); pressure_load(p) = normal pressure shortcut;
            body_load with F/load = per-volume force [N/m^3] (ForceVolume +
            forceReferenceVolume) or total_force/force = total force [N];
            note: on a COMSOL BoundaryLoad/BodyLoad the property "F" is only the
            DERIVED resultant force - it does not apply a load, so these aliases
            write the real input properties instead;
          LaminarFlow: inlet(U0in), outlet(p0), wall, symmetry, volume_force(F), initial;
          Electrostatics: ground, electric_potential(V0), surface_charge(rhoqs),
            space_charge(rhoq), zero_charge, initial(V);
          ConductiveMedia (electric currents): terminal(TerminalType,V0,I0), ground,
            electric_potential(V0), normal_current_density(nJ), initial(V2);
          PressureAcoustics: sound_hard, sound_soft, normal_velocity(nvel),
            impedance(Zn), pressure(p0), initial(p2);
          ElectromagneticWavesFrequencyDomain: pec, pmc, port(PortName,Pin),
            scattering(IncidentField), initial(E);
          DilutedSpecies: concentration(c0), inflow(c0), outflow, no_flux,
            reactions(R_c), initial(initc).

        Args:
            interface: interface tag/label/type (e.g. "ht").
            bc: alias name (e.g. "temperature") or a raw COMSOL feature type.
            selection: entity list, "all", or a named-selection tag.
            named_selection: named selection tag to assign.
            all_entities: select all entities of the condition's dimension.
            properties: property values using real COMSOL names or documented
                        aliases, e.g. {"T0": "400[K]"} or {"T": "400[K]"}.
            tag: new feature tag (None = auto).
            label: optional display label.
            entity_dim: override the entity dimension (3=domains, 2=boundaries).
            model: model name/tag (None = current model).
        """
        def _run():
            jm, comp_tag, physics, space_dim = _interface_context(interface, model)
            iface_type = ph.type_of(physics)
            alias_name, rule = ph.find_bc_rule(iface_type, bc)
            if rule is None:
                canonical = (ph.canonical_feature_type(iface_type, bc, space_dim)
                             or ph.canonical_feature_type(iface_type, bc))
                if canonical is None:
                    available = ph.bc_aliases(iface_type)
                    raise ComsolMCPError(
                        f"Boundary condition '{bc}' is not known for interface "
                        f"'{iface_type}'.",
                        hint=(f"Aliases: {sorted(available)}. "
                              f"Close matches: {ph.suggest(bc, list(available) + ph.feature_types(iface_type, space_dim))}. "
                              f"Or pass a raw feature type from "
                              f"phys_feature_types(interface='{iface_type}')."),
                        code="unknown_bc",
                        details={"aliases": {name: r.description
                                             for name, r in available.items()}},
                    )
                rule = ph.BCRule(canonical, "boundary",
                                 f"Raw COMSOL feature type '{canonical}'.")
                alias_name = None
            user_properties = dict(properties or {})
            # Resolve the load/condition input mode BEFORE creating the feature so
            # conflicting inputs fail without leaving an orphan feature behind.
            prereq = rule.resolve_prereq(user_properties)
            dim = int(entity_dim) if entity_dim is not None else rule.entity_dim(space_dim)
            existing = [jstr(t) for t in physics.feature().tags()]
            new_tag = tag or ph.next_tag(existing, ph.feature_tag_prefix(rule.feature_type))
            if new_tag in existing:
                raise ComsolMCPError(
                    f"A feature with tag '{new_tag}' already exists in "
                    f"interface '{iface_type}'.",
                    hint=f"Existing tags: {existing}. Pick another tag.",
                    code="duplicate_tag",
                )
            created = None
            try:
                created = physics.create(new_tag, rule.feature_type, dim)
            except Exception as exc:
                raise ComsolMCPError(
                    f"COMSOL could not create '{rule.feature_type}' (entity dim {dim}) "
                    f"for '{iface_type}': {exc}",
                    hint=("The feature type may require a different entity dimension. "
                          "Pass entity_dim explicitly (2=boundaries, 3=domains in 3D)."),
                    code="feature_create_failed",
                ) from exc
            if label:
                created.label(str(label))
            applied: dict[str, Any] = {}
            for prop, value in prereq:
                expanded = value.expand(space_dim) if isinstance(value, ph.Vector) else value
                applied.update(ph.set_node_properties(
                    created, {prop: expanded},
                    description=f"{iface_type} feature '{new_tag}' (prerequisite)"))
            selection_payload = None
            if named_selection or all_entities or selection is not None:
                selection_payload = ph.set_feature_selection(
                    created, entities=selection, named=named_selection,
                    all_entities=all_entities)
            user_props = rule.expand_vector_props(user_properties, space_dim)
            applied.update(ph.set_node_properties(
                created, user_props, description=f"{iface_type} feature '{new_tag}'"))
            return {
                "interface": jstr(physics.tag()),
                "interface_type": iface_type,
                "component": comp_tag,
                "alias": alias_name,
                "feature_type": rule.feature_type,
                "description": rule.description,
                "tag": new_tag,
                "label": ph.label_of(created),
                "entity_dim": dim,
                "selection": selection_payload or ph.selection_summary(created),
                "properties": _compact(applied),
                "property_names": ph.available_properties(created),
            }
        return run_tool(_run, context="phys_add_bc")

    def phys_set_property(interface: str, feature: str, name: str, value: Any,
                          model: str | None = None) -> str:
        """Set one property on a physics feature (e.g. T0 of a temperature BC).

        Invalid property names return the available properties and close matches.
        Expressions use COMSOL unit syntax: "400[K]", "1e4[W/m^2]".

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature: feature tag or label (e.g. "temp1").
            name: COMSOL property name (e.g. "T0", "q0_input", "h", "V0").
            value: property value (string with units, number, bool or list).
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            target = ph.resolve_feature(physics, feature)
            description = f"{ph.type_of(physics)} feature '{ph.tag_of(target)}'"
            applied = ph.set_node_properties(target, {name: value},
                                             description=description)
            return {"interface": jstr(physics.tag()), "component": comp_tag,
                    "feature": ph.tag_of(target), "type": ph.type_of(target),
                    "properties": _compact(applied),
                    "property_names": ph.available_properties(target)}
        return run_tool(_run, context="phys_set_property")

    def phys_properties(interface: str, feature: str,
                        model: str | None = None) -> str:
        """Return all properties of a physics feature (values bounded).

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature: feature tag/label (e.g. "temp1"); nested paths use "a/b".
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            target = ph.resolve_feature(physics, feature)
            return {"interface": jstr(physics.tag()), "component": comp_tag,
                    "feature": ph.tag_of(target), "type": ph.type_of(target),
                    "properties": _compact(jprops(target))}
        return run_tool(_run, context="phys_properties")

    def phys_set_selection(interface: str, feature: str, entities: Any = None,
                           named: str | None = None, all_entities: bool = False,
                           model: str | None = None) -> str:
        """Assign entities (or a named selection / all entities) to a feature.

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature: feature tag/label (e.g. "temp1").
            entities: entity numbers [1,2,3], "all", or a named-selection tag.
            named: named selection tag (alternative to ``entities``).
            all_entities: select every entity of the feature's dimension.
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            target = ph.resolve_feature(physics, feature)
            selection = ph.set_feature_selection(
                target, entities=entities, named=named, all_entities=all_entities)
            return {"interface": jstr(physics.tag()), "component": comp_tag,
                    "feature": ph.tag_of(target), "type": ph.type_of(target),
                    "selection": selection}
        return run_tool(_run, context="phys_set_selection")

    def phys_get_selection(interface: str, feature: str,
                           model: str | None = None) -> str:
        """Show the entity dimension and selected entities of a physics feature.

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature: feature tag/label (e.g. "temp1").
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            target = ph.resolve_feature(physics, feature)
            return {"interface": jstr(physics.tag()), "component": comp_tag,
                    "feature": ph.tag_of(target), "type": ph.type_of(target),
                    "selection": ph.selection_summary(target)}
        return run_tool(_run, context="phys_get_selection")

    def phys_remove_feature(interface: str, feature: str,
                            model: str | None = None) -> str:
        """Remove a physics feature (COMSOL default/required features cannot be removed).

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature: feature tag/label (e.g. "temp1").
            model: model name/tag (None = current model).
        """
        def _run():
            jm, comp_tag, physics, _ = _interface_context(interface, model)
            parent, target = ph.resolve_feature_path(physics, feature)
            tag = ph.tag_of(target)
            feature_type = ph.type_of(target)
            try:
                parent.feature().remove(tag)
            except Exception as exc:
                raise ComsolMCPError(
                    f"COMSOL could not remove feature '{tag}': {exc}",
                    hint=("Required/default features (e.g. the Linear Elastic Model, "
                          "initial values, default insulation) cannot be removed. "
                          "Disable it with phys_toggle_feature instead."),
                    code="feature_remove_failed",
                ) from exc
            return {"interface": jstr(physics.tag()), "component": comp_tag,
                    "removed": tag, "type": feature_type}
        return run_tool(_run, context="phys_remove_feature")

    def phys_toggle_feature(interface: str, feature: str,
                            active: bool | None = None,
                            model: str | None = None) -> str:
        """Enable/disable a physics feature (None = flip its current state).

        Args:
            interface: interface tag/label/type (e.g. "ht").
            feature: feature tag/label (e.g. "temp1").
            active: True=enable, False=disable, None=toggle.
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            target = ph.resolve_feature(physics, feature)
            # Copy the closure parameter: assigning to ``active`` inside this
            # nested function would otherwise make it local and raise
            # UnboundLocalError when read.
            active_eff = active
            if active_eff is None:
                active_eff = not bool(target.isActive())
            try:
                target.active(bool(active_eff))
            except Exception as exc:
                tag = ph.tag_of(target)
                if active_eff is False:
                    raise ComsolMCPError(
                        f"COMSOL refused to disable feature '{tag}' in interface "
                        f"'{jstr(physics.tag())}': {exc}",
                        hint=("Some auto-created/required features (e.g. ins1, init1, "
                              "lemm1, the default insulation/initial values) cannot be "
                              "disabled in COMSOL 6.4. Add or configure another feature "
                              "instead, or modify the relevant property directly with "
                              "phys_set_property."),
                        code="feature_not_deactivatable",
                    ) from exc
                raise ComsolMCPError(
                    f"COMSOL refused to enable feature '{tag}': {exc}",
                    hint="Check that the feature type is valid and active in this context.",
                    code="feature_toggle_failed",
                ) from exc
            return {"interface": jstr(physics.tag()), "component": comp_tag,
                    "feature": ph.tag_of(target),
                    "active": bool(target.isActive()),
                    "requested_active": bool(active_eff)}
        return run_tool(_run, context="phys_toggle_feature")

    # ==================================================================
    # Interface-level properties (Physics.prop() groups)
    # ==================================================================

    def phys_interface_properties(interface: str, include_values: bool = True,
                                  model: str | None = None) -> str:
        """List interface-level property groups and their properties.

        These are the settings shown directly on the physics-interface node in
        COMSOL (e.g. "EquationForm" / advanced settings, "PhysicalModelProperty" /
        physical model, "ShapeProperty" / shape functions), not feature properties.

        Args:
            interface: interface tag/label/type (e.g. "ht").
            include_values: include current values (values are truncated).
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            groups = ph.interface_property_groups(physics, include_values=include_values)
            return {"interface": jstr(physics.tag()), "type": ph.type_of(physics),
                    "component": comp_tag, "groups": groups,
                    "count": len(groups)}
        return run_tool(_run, context="phys_interface_properties")

    def phys_set_interface_property(interface: str, name: str, value: Any,
                                    group: str | None = None,
                                    model: str | None = None) -> str:
        """Set one interface-level property (inside a Physics.prop() group).

        Args:
            interface: interface tag/label/type (e.g. "ht").
            name: property name, e.g. "form" (EquationForm) or "Tref"
                  (PhysicalModelProperty).
            value: new value, e.g. "Automatic" or "300[K]".
            group: property group tag/label; when omitted the property is searched
                   across all groups and must be unambiguous.
            model: model name/tag (None = current model).
        """
        def _run():
            _, comp_tag, physics, _ = _interface_context(interface, model)
            result = ph.set_interface_property(physics, group, name, value)
            return {"interface": jstr(physics.tag()), "type": ph.type_of(physics),
                    "component": comp_tag, "group": result["group"],
                    "properties": _compact(result["properties"])}
        return run_tool(_run, context="phys_set_interface_property")

    # ==================================================================
    # Catalog helpers
    # ==================================================================

    def phys_feature_types(interface: str, dimension: Any = None,
                           query: str | None = None, limit: int = 500) -> str:
        """List the feature types COMSOL allows inside a physics interface.

        Uses the shipped COMSOL 6.4 catalog (no COMSOL connection needed), with
        tag prefix and description for each type.

        Args:
            interface: interface type, tag prefix or description
                       (e.g. "HeatTransfer" or "ht").
            dimension: restrict to a space dimension: 3, "2D", "2daxi", "S3D", ...
                       (None = union over all dimensions).
            query: optional case-insensitive substring filter on type/description.
            limit: maximum number of feature types returned (default 500).
        """
        canonical = ph.canonical_interface_type(interface)
        if canonical is None:
            suggestions = ph.suggest_interface_type(str(interface))
            return dumps({"ok": False, "code": "unknown_interface_type",
                          "error": f"Unknown physics interface type '{interface}'.",
                          "hint": f"Close matches: {suggestions}.",
                          "details": {"suggestions": suggestions}})
        names = ph.feature_types(canonical, dimension)
        if query:
            lowered = str(query).lower()
            names = [name for name in names
                     if lowered in name.lower()
                     or lowered in (ph.feature_description(name) or "").lower()]
        total = len(names)
        names = names[:max(int(limit or 0), 1)]
        features = [{"type": name, "tag_prefix": ph.feature_tag_prefix(name),
                     "description": ph.feature_description(name)} for name in names]
        return dumps({"ok": True, "interface": canonical,
                      "dimension": dimension if dimension is not None else "all",
                      "features": features, "count": len(features),
                      "total_matching": total,
                      "truncated": total > len(features)})

    def phys_interfaces_catalog(dimension: Any = None, query: str | None = None,
                                limit: int = 200) -> str:
        """Search the catalog of physics interface types available in COMSOL 6.4.

        Args:
            dimension: restrict to a space dimension: 3, "2D", "2daxi", ... or None.
            query: case-insensitive substring filter on type/description
                   (e.g. "heat", "flow", "acoustic").
            limit: maximum number of interfaces returned (default 200).
        """
        items = type_catalog.physics_interfaces(
            dimension=dimension, query=query, limit=max(int(limit or 0), 1))
        return dumps({"ok": True, "dimension": dimension if dimension is not None else "all",
                      "interfaces": items, "count": len(items)})

    # ==================================================================
    # Multiphysics couplings
    # ==================================================================

    def multiphysics_list(model: str | None = None) -> str:
        """List multiphysics couplings (e.g. ThermalExpansion, NonIsothermalFlow).

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            couplings = []
            for comp_tag, tag, coupling in ph.all_couplings(jm):
                summary = ph.coupling_summary(coupling, include_properties=False)
                summary["component"] = comp_tag
                couplings.append(summary)
            return {"multiphysics": couplings, "count": len(couplings)}
        return run_tool(_run, context="multiphysics_list")

    def multiphysics_add(type: str, tag: str | None = None, label: str | None = None,
                         geom: str | None = None, entity_dim: int | None = None,
                         component: str | None = None,
                         model: str | None = None) -> str:
        """Add a multiphysics coupling between existing physics interfaces.

        Common types (live-verified): ThermalExpansion (heat+solid),
        NonIsothermalFlow (heat+flow), ElectromagneticHeating (heat+EM waves),
        AcousticStructureBoundary (acoustics+structure),
        FluidStructureInteractionBC (flow+structure). The coupling type is
        attempted on COMSOL; unknown types return close matches.

        Args:
            type: coupling type, e.g. "ThermalExpansion", "NonIsothermalFlow".
            tag: coupling tag (None = conventional prefix + number, e.g. "te1").
            label: optional display label.
            geom: geometry tag the coupling operates on (None = first geometry).
            entity_dim: entity dimension for boundary couplings (2 in 3D, 1 in 2D);
                        None tries the 3-argument form first.
            component: component tag (None = first component).
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            canonical = ph.canonical_coupling_type(type)
            known = canonical is not None
            candidate_type = canonical or str(type).strip()
            comp_tag = component or ph.default_component(jm)
            geom_tag = geom or ph.first_geometry(jm, comp_tag)
            space_dim = ph.geometry_space_dim(jm, comp_tag, geom_tag)
            container = ph.component_node(jm, comp_tag).multiphysics()
            existing = [jstr(t) for t in container.tags()]
            new_tag = tag or ph.next_tag(existing, ph.coupling_tag_prefix(candidate_type))
            if new_tag in existing:
                raise ComsolMCPError(
                    f"A multiphysics coupling with tag '{new_tag}' already exists.",
                    hint=f"Existing couplings: {existing}. Pick another tag.",
                    code="duplicate_tag",
                )
            if entity_dim is not None:
                attempts: list[tuple[Any, ...]] = [(geom_tag, int(entity_dim))]
            else:
                attempts = [(geom_tag,), (geom_tag, max(space_dim - 1, 0)),
                            (geom_tag, space_dim)]
            created = None
            last_error: Exception | None = None
            used_args: tuple[Any, ...] = ()
            for args in attempts:
                try:
                    created = container.create(new_tag, candidate_type, *args)
                    used_args = args
                    break
                except Exception as exc:  # try the next signature
                    last_error = exc
                    created = None
            if created is None:
                suggestions = ph.suggest_coupling_type(str(type))
                raise ComsolMCPError(
                    f"COMSOL could not create multiphysics coupling "
                    f"'{candidate_type}': {last_error}",
                    hint=(f"Known types include: {suggestions}. The coupling usually "
                          "requires its participating physics interfaces to exist "
                          "(e.g. ThermalExpansion needs HeatTransfer + SolidMechanics). "
                          "Use multiphysics_list / phys_list."),
                    code="coupling_create_failed",
                    details={"known_type": known,
                             "suggestions": suggestions,
                             "attempts": [list(args) for args in attempts]},
                )
            if label:
                created.label(str(label))
            summary = ph.coupling_summary(created)
            summary.update({"component": comp_tag, "known_type": known,
                            "create_args": list(used_args)})
            return summary
        return run_tool(_run, context="multiphysics_add")

    def multiphysics_remove(coupling: str, model: str | None = None) -> str:
        """Remove a multiphysics coupling.

        Args:
            coupling: coupling tag or label (e.g. "te1").
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            comp_tag, target = ph.find_coupling(jm, coupling)
            tag = jstr(target.tag())
            ph.component_node(jm, comp_tag).multiphysics().remove(tag)
            remaining = [jstr(t) for t in
                         ph.component_node(jm, comp_tag).multiphysics().tags()]
            return {"removed": tag, "component": comp_tag, "remaining": remaining}
        return run_tool(_run, context="multiphysics_remove")

    def multiphysics_get_features(coupling: str | None = None,
                                  include_properties: bool = False,
                                  model: str | None = None) -> str:
        """List multiphysics couplings with their sub-features.

        Args:
            coupling: coupling tag/label (None = all couplings).
            include_properties: include each coupling's property values.
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            if coupling:
                comp_tag, target = ph.find_coupling(jm, coupling)
                targets = [(comp_tag, target)]
            else:
                targets = [(comp_tag, target) for comp_tag, _tag, target
                           in ph.all_couplings(jm)]
            out = []
            for comp_tag, target in targets:
                summary = ph.coupling_summary(target, include_properties=include_properties)
                summary["component"] = comp_tag
                summary["children"] = ph.coupling_children(
                    target, include_properties=include_properties)
                out.append(summary)
            return {"multiphysics": out, "count": len(out)}
        return run_tool(_run, context="multiphysics_get_features")

    def multiphysics_add_feature(coupling: str, feature_type: str,
                                 tag: str | None = None, label: str | None = None,
                                 entity_dim: int | None = None,
                                 model: str | None = None) -> str:
        """Create a sub-feature inside a multiphysics coupling.

        Args:
            coupling: coupling tag/label (e.g. "te1").
            feature_type: COMSOL sub-feature type valid for that coupling.
            tag: sub-feature tag (None = auto).
            label: optional display label.
            entity_dim: entity dimension (None = COMSOL default).
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            comp_tag, target = ph.find_coupling(jm, coupling)
            sdim = ph.geometry_space_dim(jm, comp_tag, ph.first_geometry(jm, comp_tag))
            existing = [jstr(t) for t in target.feature().tags()]
            new_tag = tag or ph.next_tag(existing, ph.feature_tag_prefix(feature_type))
            if new_tag in existing:
                raise ComsolMCPError(
                    f"A sub-feature with tag '{new_tag}' already exists in "
                    f"coupling '{ph.tag_of(target)}'.",
                    hint=f"Existing tags: {existing}. Pick another tag.",
                    code="duplicate_tag",
                )
            arg_options: list[tuple[Any, ...]]
            if entity_dim is not None:
                arg_options = [(new_tag, str(feature_type), int(entity_dim))]
            else:
                arg_options = [(new_tag, str(feature_type)),
                               (new_tag, str(feature_type), max(sdim - 1, 0)),
                               (new_tag, str(feature_type), sdim)]
            created = None
            last_error: Exception | None = None
            for args in arg_options:
                try:
                    created = target.create(*args)
                    break
                except Exception as exc:
                    last_error = exc
                    created = None
            if created is None:
                raise ComsolMCPError(
                    f"COMSOL could not create sub-feature '{feature_type}' in "
                    f"coupling '{ph.tag_of(target)}': {last_error}",
                    hint=("Coupling sub-feature types are parent specific; use "
                          "multiphysics_get_features to inspect an existing coupling."),
                    code="coupling_feature_create_failed",
                )
            if label:
                created.label(str(label))
            summary = ph.coupling_summary(created)
            summary["component"] = comp_tag
            summary["parent"] = ph.tag_of(target)
            return summary
        return run_tool(_run, context="multiphysics_add_feature")

    def multiphysics_properties(coupling: str, model: str | None = None) -> str:
        """Return all properties of a multiphysics coupling (values bounded).

        Args:
            coupling: coupling tag/label (e.g. "te1").
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            comp_tag, target = ph.find_coupling(jm, coupling)
            return {"component": comp_tag, "tag": ph.tag_of(target),
                    "type": ph.type_of(target),
                    "properties": _compact(jprops(target))}
        return run_tool(_run, context="multiphysics_properties")

    def multiphysics_set_property(coupling: str, name: str, value: Any,
                                  model: str | None = None) -> str:
        """Set one property on a multiphysics coupling.

        Args:
            coupling: coupling tag/label (e.g. "te1").
            name: property name (e.g. "InputType", "Heat_physics", "Solid_physics").
            value: new value, e.g. "SecantCoefficient" or "ht".
            model: model name/tag (None = current model).
        """
        def _run():
            jm = _model_java(model)
            comp_tag, target = ph.find_coupling(jm, coupling)
            description = f"multiphysics coupling '{ph.tag_of(target)}'"
            applied = ph.set_node_properties(target, {name: value},
                                             description=description)
            return {"component": comp_tag, "tag": ph.tag_of(target),
                    "type": ph.type_of(target), "properties": _compact(applied),
                    "property_names": ph.available_properties(target)}
        return run_tool(_run, context="multiphysics_set_property")

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------
    for fn in (
        phys_list, phys_add, phys_info, phys_remove, phys_rename,
        phys_features, phys_list_features, phys_add_feature, phys_add_bc,
        phys_set_property, phys_properties, phys_set_selection,
        phys_get_selection, phys_remove_feature, phys_toggle_feature,
        phys_interface_properties, phys_set_interface_property,
        phys_feature_types, phys_interfaces_catalog,
        multiphysics_list, multiphysics_add, multiphysics_remove,
        multiphysics_get_features, multiphysics_add_feature,
        multiphysics_properties, multiphysics_set_property,
    ):
        add_tool(server, fn)
