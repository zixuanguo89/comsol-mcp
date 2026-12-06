"""MCP tools: raw Java / Python escape hatch for power users.

``java_eval`` executes arbitrary Python statements inside the COMSOL executor
thread with the live Java objects in scope.  This is the ultimate fallback for
anything the curated tools do not cover yet: it has access to the complete
COMSOL Java API through JPype.

It is the user's own local machine and their own COMSOL installation, so this
is intentionally powerful. Set ``COMSOL_MCP_ALLOW_EVAL=0`` to disable it.
"""

from __future__ import annotations

import os
import time

from ..core import tree
from ..core.jutil import jcast, jget, jprops, jset, jsonify, label_of, tag_of
from .common import App, add_tool, dumps, run_tool


PREAMBLE = '''\
# Available names:
#   model    - mph.Model (use model.java for the clientapi model object)
#   jm       - the COMSOL clientapi java model (same as model.java)
#   client   - mph.Client (connected)
#   mph      - the mph module
#   jcast/jset/jget/jprops - property helpers (typed casting; avoids JPype ambiguity)
#   tree     - comsol_mcp.core.tree (resolve paths, list children, ...)
#   jsonify  - convert Java/numpy results to JSON-safe Python
#   np       - numpy
#   result   - assign to return a JSON-serialisable value
'''


def _eval_allowed() -> bool:
    return os.environ.get("COMSOL_MCP_ALLOW_EVAL", "1").strip().lower() not in {"0", "false", "no", "off"}


def register(server, app: App) -> None:
    def java_eval(code: str, model: str | None = None, timeout_s: float = 120.0) -> str:
        """Execute Python code against the live COMSOL Java API (escape hatch).

        The code runs inside the COMSOL worker thread. Assign to ``result`` to
        return a value. Example:
            code='''m = model.java
g = m.geom("geom1")
g.run()
result = {"domains": g.getNDomains(), "boundaries": g.getNBoundaries()}'''
            -> {"domains": 1, "boundaries": 6}

        Args:
            code: Python source. Names available: model, jm, client, mph, jcast,
                  jset, jget, jprops, tree, jsonify, np.
            model: model name/tag for ``model`` (None = current model).
            timeout_s: advisory timeout for the tool call.
        """
        if not _eval_allowed():
            return dumps({"ok": False, "code": "eval_disabled",
                          "error": "java_eval is disabled (COMSOL_MCP_ALLOW_EVAL=0)."})

        def _execute():
            import math
            import numpy as np
            m = app.models.get(model)
            client = app.session.client
            env = {
                "__name__": "__comsol_mcp_eval__",
                "model": m,
                "jm": m.java,
                "client": client,
                "mph": __import__("mph"),
                "jcast": jcast,
                "jset": jset,
                "jget": jget,
                "jprops": jprops,
                "tree": tree,
                "jsonify": jsonify,
                "np": np,
                "tag_of": tag_of,
                "label_of": label_of,
                "math": math,
            }
            t0 = time.perf_counter()
            try:
                exec(compile(code, "<java_eval>", "exec"), env)  # noqa: S102 - documented escape hatch
            except Exception:
                raise
            result = env.get("result")
            payload = {"ok": True, "result": jsonify(result),
                       "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}
            return payload

        return run_tool(_execute, context="java_eval")

    add_tool(server, java_eval)
