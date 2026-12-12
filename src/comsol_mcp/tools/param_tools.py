"""MCP tools: global parameters, functions, variables and named selections."""

from __future__ import annotations

from typing import Any

from ..errors import ComsolMCPError
from .common import App, add_tool, run_tool


def _variable_node(jm):
    """Return the first global ``Variables`` node, creating ``var1`` if needed.

    ``model.variable()`` is the *list* of Variables features; values live on a
    node (``model.variable("var1")``), not on the list.
    """
    container = jm.variable()
    tags: list[str] = []
    try:
        tags = [str(t) for t in container.tags()]
    except Exception:
        tags = []
    if not tags:
        container.create("var1")
        tags = ["var1"]
    return jm.variable(tags[0])


def register(server, app: App) -> None:
    def _model(model):
        return app.models.get(model)

    # ------------------------------------------------------------------
    # Parameters
    # ------------------------------------------------------------------
    def parameter_set(values: dict[str, Any], descriptions: dict[str, str] | None = None,
                      model: str | None = None) -> str:
        """Define or update global model parameters.

        Args:
            values: mapping of parameter name to expression/number,
                    e.g. {"L": "0.1[m]", "T0": "293.15[K]", "n": 10}.
            descriptions: optional mapping of parameter name to description text.
        """
        def _set():
            m = _model(model)
            p = m.java.param()
            for name, value in values.items():
                texts = [name, value]
                if descriptions and name in descriptions:
                    texts.append(descriptions[name])
                p.set(*[tree_cast(v) for v in texts])
            return {"ok": True, "set": values}
        from ..core.tree import jcast as tree_cast
        return run_tool(_set, context="parameter_set")

    def parameter_get(name: str, evaluate: bool = False, model: str | None = None) -> str:
        """Get a global parameter expression (or its evaluated numeric value)."""
        def _get():
            m = _model(model)
            value = m.parameter(name, evaluate=evaluate)
            return {"ok": True, "name": name, "value": value}
        return run_tool(_get, context="parameter_get")

    def parameter_list(evaluate: bool = False, model: str | None = None) -> str:
        """List all global parameters as a name鈫抏xpression mapping."""
        return run_tool(lambda: {"parameters": _model(model).parameters(evaluate=evaluate)},
                        context="parameter_list")

    def parameter_descriptions(model: str | None = None) -> str:
        """Return the description text of every parameter."""
        return run_tool(lambda: {"descriptions": _model(model).descriptions()},
                        context="parameter_descriptions")

    def parameter_remove(names: list[str], model: str | None = None) -> str:
        """Remove one or more global parameters."""
        def _remove():
            m = _model(model)
            for name in names:
                m.java.param().remove(name)
            return {"ok": True, "removed": names}
        return run_tool(_remove, context="parameter_remove")

    # ------------------------------------------------------------------
    # Functions
    # ------------------------------------------------------------------
    def function_create(name: str, function_type: str = "Analytic",
                        expression: str | None = None, args: str | None = None,
                        filename: str | None = None, properties: dict[str, Any] | None = None,
                        model: str | None = None) -> str:
        """Create a global function (analytic, interpolation, step, ramp, ...).

        Args:
            name: function name (used as the function tag; callable as name(t)).
            function_type: COMSOL function type, e.g. Analytic, Interpolation,
                Piecewise, Step, Ramp, GaussianPulse, Random, Wave, Rectangle.
            expression: analytic expression, e.g. "sin(2*pi*f0*t)".
            args: argument list, e.g. "t" (default "t").
            filename: data file for Interpolation / External functions.
            properties: any additional feature properties to set.
        """
        def _create():
            m = _model(model)
            tag = name if name.isidentifier() else name.replace("-", "_").replace(" ", "_")
            feat = m.java.func().create(tag, function_type)
            if expression is not None:
                feat.set("expr", expression)
            if args is not None:
                feat.set("args", args)
            if filename is not None:
                feat.set("filename", filename)
            for key, value in (properties or {}).items():
                from ..core.tree import jcast
                feat.set(key, jcast(value))
            return {"ok": True, "name": name, "tag": tag, "type": function_type}
        return run_tool(_create, context="function_create")

    def function_list(model: str | None = None) -> str:
        """List global functions with their types and expressions."""
        def _list():
            m = _model(model)
            out = []
            container = m.java.func()
            for tag in [str(t) for t in container.tags()]:
                feat = container.get(tag)
                item = {"tag": tag, "label": str(feat.label())}
                for prop in ("expr", "args", "funcname", "filename", "sourcetype"):
                    try:
                        item[prop] = str(feat.getString(prop))
                    except Exception:
                        continue
                out.append(item)
            return {"functions": out}
        return run_tool(_list, context="function_list")

    def function_remove(name: str, model: str | None = None) -> str:
        """Remove a global function by tag/name."""
        def _remove():
            m = _model(model)
            m.java.func().remove(name)
            return {"ok": True, "removed": name}
        return run_tool(_remove, context="function_remove")

    # ------------------------------------------------------------------
    # Variables
    # ------------------------------------------------------------------
    def variable_set(name: str, expression: str, selection: list[int] | None = None,
                     model: str | None = None) -> str:
        """Define a global variable expression (``name = expression``)."""
        def _set():
            m = _model(model)
            node = _variable_node(m.java)
            node.set(str(name), str(expression))
            return {"ok": True, "name": name, "expression": expression}
        return run_tool(_set, context="variable_set")

    def variable_list(model: str | None = None) -> str:
        """List global variables."""
        def _list():
            m = _model(model)
            container = m.java.variable()
            names: list[str] = []
            try:
                for tag in [str(t) for t in container.tags()]:
                    node = m.java.variable(tag)
                    for name in [str(n) for n in node.varnames()]:
                        names.append(name)
            except Exception:
                names = [str(n) for n in container.varnames()]
            values = {}
            for name in names:
                try:
                    values[name] = str(container.get(name))
                except Exception:
                    values[name] = None
            return {"variables": values}
        return run_tool(_list, context="variable_list")

    def variable_remove(name: str, model: str | None = None) -> str:
        """Remove a global variable."""
        def _remove():
            m = _model(model)
            node = _variable_node(m.java)
            node.remove(str(name))
            return {"ok": True, "removed": name}
        return run_tool(_remove, context="variable_remove")

    # ------------------------------------------------------------------
    # Named selections (component-level)
    # ------------------------------------------------------------------
    def selection_create(name: str, entity_dim: int, geometry: str = "geom1",
                         kind: str = "Explicit", entities: list[int] | None = None,
                         properties: dict[str, Any] | None = None,
                         model: str | None = None) -> str:
        """Create a named selection on a component (usable by any physics feature).

        Args:
            name: selection tag.
            entity_dim: 3 = domains, 2 = boundaries/faces, 1 = edges, 0 = points.
            geometry: geometry sequence tag to attach to.
            kind: Explicit | Box | Ball | Cylinder | Disk | Adjacent | Union |
                  Intersection | Difference | Complement | LogicalExpression.
            entities: explicit entity numbers (for Explicit selections).
            properties: extra properties, e.g. {"xmin": "-1", "xmax": "1", "zmin": "0"}
                        for Box selections, or {"condition": "inside"}.
        """
        def _create():
            m = _model(model)
            jm = m.java
            comp_tags = [str(t) for t in jm.component().tags()]
            comp = jm.component(comp_tags[0])
            container = comp.selection()
            sel = container.create(name, kind)
            from ..core.tree import jcast
            # The entity dimension must be bound through geom(tag, dim); a
            # "entitydim" property does not exist and silently leaves the
            # selection at the default dimension (2 = boundaries in 3D, which
            # then makes boundary selections fail with "illegal entity number").
            geom_tag = str(geometry)
            if geom_tag not in [str(t) for t in comp.geom().tags()]:
                geom_tags = [str(t) for t in comp.geom().tags()]
                if geom_tags:
                    geom_tag = geom_tags[0]
            try:
                sel.geom(geom_tag, jcast(int(entity_dim)))
            except Exception:
                try:
                    sel.set("entitydim", jcast(int(entity_dim)))
                except Exception:
                    pass
            if entities is not None:
                ids = [int(e) for e in entities]
                if not ids:
                    raise ComsolMCPError(
                        f"Selection '{name}' was given an empty entity list.",
                        hint=("Pass at least one entity number (geom_entity_info lists them) "
                              "or omit 'entities' to keep the default selection."),
                        code="empty_selection")
                try:
                    sel.set(jcast(ids))
                except Exception:
                    sel.set("entities", jcast(ids))
            for key, value in (properties or {}).items():
                sel.set(key, jcast(value))
            return {"ok": True, "name": name, "type": kind, "entity_dim": entity_dim,
                    "entities": entities}
        return run_tool(_create, context="selection_create")

    def selection_list(model: str | None = None) -> str:
        """List named selections of every component."""
        def _list():
            m = _model(model)
            out = []
            comps = m.java.component()
            for ctag in [str(t) for t in comps.tags()]:
                comp = comps.get(ctag)
                sel_container = comp.selection()
                for stag in [str(t) for t in sel_container.tags()]:
                    sel = sel_container.get(stag)
                    item = {"component": ctag, "tag": stag, "label": str(sel.label())}
                    try:
                        item["type"] = str(sel.getType())
                    except Exception:
                        pass
                    out.append(item)
            return {"selections": out}
        return run_tool(_list, context="selection_list")

    def selection_get(name: str, model: str | None = None) -> str:
        """Show the entities contained in a named selection."""
        def _get():
            m = _model(model)
            comps = m.java.component()
            for ctag in [str(t) for t in comps.tags()]:
                comp = comps.get(ctag)
                sel_container = comp.selection()
                if name in [str(t) for t in sel_container.tags()]:
                    sel = sel_container.get(name)
                    entities = []
                    try:
                        entities = [int(e) for e in sel.entities()]
                    except Exception:
                        pass
                    return {"ok": True, "component": ctag, "tag": name,
                            "entities": entities, "count": len(entities)}
            return {"ok": False, "error": f"Selection '{name}' not found.", "code": "selection_not_found"}
        return run_tool(_get, context="selection_get")

    def selection_remove(name: str, model: str | None = None) -> str:
        """Remove a named selection."""
        def _remove():
            m = _model(model)
            comps = m.java.component()
            for ctag in [str(t) for t in comps.tags()]:
                comp = comps.get(ctag)
                sel_container = comp.selection()
                if name in [str(t) for t in sel_container.tags()]:
                    sel_container.remove(name)
                    return {"ok": True, "removed": name, "component": ctag}
            return {"ok": False, "error": f"Selection '{name}' not found.", "code": "selection_not_found"}
        return run_tool(_remove, context="selection_remove")

    for fn in (parameter_set, parameter_get, parameter_list, parameter_descriptions,
               parameter_remove, function_create, function_list, function_remove,
               variable_set, variable_list, variable_remove, selection_create,
               selection_list, selection_get, selection_remove):
        add_tool(server, fn)
