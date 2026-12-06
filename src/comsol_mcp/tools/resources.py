"""MCP resources: read-only COMSOL state exposed as ``comsol://`` URIs.

Resources let a client subscribe to / read structured server state without
consuming a tool call.  All resources are read-only and cheap.
"""

from __future__ import annotations

import json

from ..core import tree
from .common import App, dumps


def register(server, app: App) -> None:
    @server.resource("comsol://status", name="COMSOL session status",
                     description="Current COMSOL session state, version, licensed modules, models.",
                     mime_type="application/json")
    def status_resource() -> str:
        return dumps(app.session.status())

    @server.resource("comsol://models", name="Loaded models",
                     description="Models currently loaded in COMSOL.",
                     mime_type="application/json")
    def models_resource() -> str:
        return dumps({"models": app.models.list(), "current": app.models.current_name()})

    @server.resource("comsol://catalogs/summary", name="Type catalog summary",
                     description="Counts of COMSOL physics/geometry/mesh/study/results types.",
                     mime_type="application/json")
    def catalogs_resource() -> str:
        from .. import catalog
        return dumps(catalog.summary())

    @server.resource("comsol://model/{name}/tree", name="Model tree",
                     description="Bounded JSON tree of a loaded model (2 levels deep).",
                     mime_type="application/json")
    def model_tree_resource(name: str) -> str:
        model = app.models.get(name)

        def _dump():
            return tree.dump_tree(model, None, max_depth=2)

        return dumps(app.executor.call(_dump))

    @server.resource("comsol://model/{name}/parameters", name="Model parameters",
                     description="Global parameters of a loaded model.",
                     mime_type="application/json")
    def model_parameters_resource(name: str) -> str:
        model = app.models.get(name)

        def _params():
            return {"parameters": model.parameters(evaluate=True)}

        return dumps(app.executor.call(_params))

    @server.resource("comsol://workspace", name="Workspace paths",
                     description="Artifact / model / scratch directories of this MCP server.",
                     mime_type="application/json")
    def workspace_resource() -> str:
        s = app.settings
        return dumps({
            "workdir": s.workdir,
            "artifact_root": s.artifact_root,
            "model_root": s.model_root,
            "scratch_root": s.scratch_root,
            "log_file": s.log_file,
        })
