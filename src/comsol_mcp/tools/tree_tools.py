"""MCP tools: universal model-tree access (browse / inspect / edit any node)."""

from __future__ import annotations

from typing import Any

from ..core import tree
from .common import App, add_tool, dumps, run_tool


def register(server, app: App) -> None:
    def _model(model):
        return app.models.get(model)

    def tree_children(path: str = "", model: str | None = None) -> str:
        """List the child nodes of a model-tree node (groups, features, properties).

        Args:
            path: node path such as "physics/ht" or "geometries/geom1/blk1".
                  Empty string lists the model root groups.
            model: model name/tag (None = current model).
        """
        return run_tool(lambda: {"path": path or "/", "children": tree.children_of(_model(model), path)},
                        context="tree_children")

    def tree_info(path: str = "", model: str | None = None,
                  include_properties: bool = False, include_children: bool = False) -> str:
        """Show a node's tag, label, feature type, active state and selection.

        Args:
            path: model-tree path (e.g. "physics/ht/temp1").
            model: model name/tag (None = current model).
            include_properties: also return all property values (can be large).
            include_children: also return child nodes.
        """
        return run_tool(lambda: tree.node_info(_model(model), path,
                                               include_properties=include_properties,
                                               include_children=include_children),
                        context="tree_info")

    def tree_properties(path: str, model: str | None = None) -> str:
        """Return all settable property names and values of a node."""
        def _props():
            java = tree.resolve_java(_model(model), path)
            return {"path": path, "properties": tree.jprops(java)}
        return run_tool(_props, context="tree_properties")

    def tree_get_property(path: str, name: str, model: str | None = None) -> str:
        """Read one property from a node."""
        return run_tool(lambda: tree.get_property(_model(model), path, name),
                        context="tree_get_property")

    def tree_set_property(path: str, name: str, value: Any, model: str | None = None) -> str:
        """Set one property on a node.

        ``value`` may be a string (expressions with units, e.g. "300[K]"), a number,
        a boolean, or a list (e.g. ["1","1","1"] for sizes). Use ``tree_properties``
        first to discover property names.
        """
        return run_tool(lambda: tree.set_property(_model(model), path, name, value),
                        context="tree_set_property")

    def tree_set_properties(path: str, properties: dict[str, Any], model: str | None = None) -> str:
        """Set multiple properties on one node in a single call."""
        def _set():
            m = _model(model)
            results = {}
            java = tree.resolve_java(m, path)
            for key, value in properties.items():
                tree.jset(java, key, value)
                results[key] = value
            return {"ok": True, "path": path, "properties": results}
        return run_tool(_set, context="tree_set_properties")

    def tree_create(path: str, feature_type: str, tag: str | None = None,
                    label: str | None = None, extra_args: list[Any] | None = None,
                    model: str | None = None) -> str:
        """Create a child feature under a container node (generic escape hatch).

        Examples: path="physics/ht", feature_type="HeatFluxBoundary",
        extra_args=[2]; path="functions", feature_type="Analytic";
        path="plots", feature_type="PlotGroup3D".
        Use the catalog tools to discover valid feature types.
        """
        return run_tool(lambda: tree.create_child(_model(model), path, feature_type,
                                                  tag=tag, label=label, extra_args=extra_args),
                        context="tree_create")

    def tree_remove(path: str, model: str | None = None) -> str:
        """Remove a feature node from the model tree."""
        return run_tool(lambda: tree.remove_node(_model(model), path), context="tree_remove")

    def tree_rename(path: str, new_label: str, model: str | None = None) -> str:
        """Rename a node (display label, not tag)."""
        return run_tool(lambda: tree.rename_node(_model(model), path, new_label), context="tree_rename")

    def tree_retag(path: str, new_tag: str, model: str | None = None) -> str:
        """Change a node's tag (programmatic identifier)."""
        return run_tool(lambda: tree.retag_node(_model(model), path, new_tag), context="tree_retag")

    def tree_toggle(path: str, active: bool | None = None, model: str | None = None) -> str:
        """Enable/disable a feature node (None = flip)."""
        return run_tool(lambda: tree.toggle_node(_model(model), path, active), context="tree_toggle")

    def tree_run(path: str, model: str | None = None) -> str:
        """Execute the node's run action (build geometry, generate mesh, run study, ...)."""
        return run_tool(lambda: tree.run_node(_model(model), path), context="tree_run")

    def tree_find(pattern: str, root: str = "", max_depth: int = 6,
                  model: str | None = None) -> str:
        """Search the model tree for nodes whose label or tag matches a regex.

        Args:
            pattern: regular expression, e.g. "temp|T0" or "^ht".
            root: subtree to search from ("" = whole model).
            max_depth: recursion depth limit.
        """
        return run_tool(lambda: {"matches": tree.find_nodes(_model(model), pattern, root=root,
                                                            max_depth=max_depth)},
                        context="tree_find")

    def tree_dump(root: str = "", max_depth: int = 2, include_properties: bool = False,
                  model: str | None = None) -> str:
        """Dump a bounded JSON tree of part of the model tree."""
        return run_tool(lambda: tree.dump_tree(_model(model), root, max_depth=max_depth,
                                               include_properties=include_properties),
                        context="tree_dump")

    def tree_selection_get(path: str, model: str | None = None) -> str:
        """Show the entities / named selection assigned to a node."""
        return run_tool(lambda: tree.selection_info(_model(model), path), context="tree_selection_get")

    def tree_selection_set(path: str, entities: list[int] | str | None = None,
                           model: str | None = None) -> str:
        """Assign entities to a node's selection.

        Args:
            path: feature node path (e.g. "physics/ht/temp1").
            entities: list of entity numbers, a named-selection tag, or "all".
                      Pass null/empty to clear the selection.
        """
        return run_tool(lambda: tree.set_selection(_model(model), path, entities),
                        context="tree_selection_set")

    for fn in (tree_children, tree_info, tree_properties, tree_get_property,
               tree_set_property, tree_set_properties, tree_create, tree_remove,
               tree_rename, tree_retag, tree_toggle, tree_run, tree_find, tree_dump,
               tree_selection_get, tree_selection_set):
        add_tool(server, fn)
