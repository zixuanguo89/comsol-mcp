"""MCP tools: built-in COMSOL knowledge base (guides, help search, workflows).

These tools need no COMSOL session: the curated guides are package data and the
help search reads the offline HTML documentation installed with COMSOL.
"""

from __future__ import annotations

from ..core import knowledge
from ..errors import translate
from .common import App, add_tool, dumps


def _ok(data: dict) -> str:
    return dumps({"ok": True, **data})


def _error(exc: BaseException) -> str:
    return dumps(translate(exc).to_dict())


def register(server, app: App) -> None:
    def docs_list() -> str:
        """List the curated COMSOL guides bundled with this server.

        Use this first when you need COMSOL domain knowledge (modelling workflow,
        geometry/physics/materials/mesh/study/results/plot/animation guides, API
        quirks, units, troubleshooting). Then call ``docs_get(name=...)`` to read one.
        """
        try:
            loaded = knowledge.guides()
            items = []
            for name in knowledge.guide_names():
                guide = loaded[name]
                items.append({
                    "name": guide["name"],
                    "title": guide["title"],
                    "summary": guide["summary"],
                    "lines": guide["lines"],
                    "related_tools": guide["related_tools"],
                    "related_guides": guide["related_guides"],
                })
            return _ok({
                "count": len(items),
                "guides": items,
                "help_docs": knowledge.help_info(build=False),
                "hint": "Read one with docs_get(name=...). Search all with "
                        "docs_search(query=..., scope='guides'), or search the installed "
                        "COMSOL HTML manual with scope='help'.",
            })
        except BaseException as exc:  # noqa: BLE001 - returned as structured error
            return _error(exc)

    def docs_get(name: str) -> str:
        """Return one curated COMSOL guide as Markdown text.

        Available guides: getting_started, workflow_overview, geometry_guide,
        physics_guide, materials_guide, meshing_guide, study_solver_guide,
        results_guide, plotting_guide, animation_guide, troubleshooting,
        api_cheatsheet, units_and_expressions.

        Args:
            name: guide name or alias (e.g. "geometry", "mesh", "study", "results",
                "animation", "api", "units"). Call docs_list for the full list.
        """
        try:
            guide = knowledge.resolve_guide(name)
            payload = {
                known: guide[known] for known in
                ("name", "title", "summary", "content", "bytes", "lines", "related_tools",
                 "related_guides")
            }
            payload["hint"] = ("Use docs_search(query=...) to find things inside the guides, "
                               "or docs_workflow(goal=...) for a recommended tool sequence.")
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    def docs_search(query: str, scope: str = "guides", limit: int = 10) -> str:
        """Search the knowledge base: curated guides and/or the installed COMSOL docs.

        Args:
            query: free-text query, e.g. "heat flux boundary", "jacobian", "animation gif",
                "solid.mises", "selection empty".
            scope: "guides" (default, 13 curated guides), "help" (search the offline
                COMSOL 6.4 HTML documentation installed on this machine; manual,
                programming reference and API javadoc), or "all" (both).
            limit: maximum results (1-50, default 10).
        """
        try:
            payload = knowledge.search(query, scope=scope, limit=limit)
            payload["hint"] = ("Use docs_get(name=...) for full guide content, docs_list for "
                               "the guide index, or docs_workflow(goal=...) for a tool sequence.")
            return _ok(payload)
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    def docs_workflow(goal: str | None = None) -> str:
        """Recommend an ordered MCP tool sequence and guides for a modelling goal.

        Curated workflows exist for steady/transient heat transfer, structural
        mechanics, fluid flow, acoustics, electromagnetics, wave optics, particle
        tracing, parametric sweeps, animations and starting from an installed example
        model.

        Args:
            goal: free text, e.g. "steady heat transfer", "stress analysis of a bracket",
                "laminar flow in a channel", "animate temperature", "parametric sweep".
                Omit to list all available workflows.
        """
        try:
            return _ok(knowledge.workflow(goal))
        except BaseException as exc:  # noqa: BLE001
            return _error(exc)

    for fn in (docs_list, docs_get, docs_search, docs_workflow):
        add_tool(server, fn)
