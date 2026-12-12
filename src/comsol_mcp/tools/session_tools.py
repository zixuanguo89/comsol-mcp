"""MCP tools: COMSOL session lifecycle."""

from __future__ import annotations

from .common import App, add_tool, dumps, error, ok, run_tool


def register(server, app: App) -> None:
    def session_start(cores: int | None = None, version: str | None = None,
                      port: int | None = None, standalone: bool = False) -> str:
        """Start COMSOL and connect (client-server mode by default).

        Args:
            cores: number of solver cores (None/0 = all available cores).
            version: COMSOL version string such as "6.4" (None = newest installed).
            port: server port (0/None = pick a free port automatically).
            standalone: true = run COMSOL in-process (faster, less isolated).
        Returns session status including version, licensed modules and loaded models.
        """
        return run_tool(lambda: app.session.start(cores=cores, version=version, port=port,
                                                  standalone=standalone), context="session_start")

    def session_connect(port: int, host: str | None = None) -> str:
        """Connect to an already running COMSOL server (``comsolmphserver``).

        Args:
            port: TCP port the COMSOL server listens on (default COMSOL port is 2036).
            host: hostname or IP of the server (default localhost).
        """
        def attach():
            if app.session.connected():
                client = app.session.client
                if client.port != port or (host and host != client.host):
                    return {"ok": False, "error": "Already connected. Save work before switching servers."}
            else:
                app.session.connect(port, host)
                app.models.reset_registry()
            return {"port": port, "models": app.models.sync_from_client(),
                    "current": app.models.current_name()}
        return run_tool(attach, context="session_connect")

    def session_status() -> str:
        """Return COMSOL session state, version, licensed modules and loaded models."""
        return run_tool(lambda: app.session.status(), context="session_status")

    def session_stop() -> str:
        """Disconnect the client and shut down the managed COMSOL server."""
        def _stop():
            result = app.session.stop()
            app.models.reset_registry()
            return result
        return run_tool(_stop, context="session_stop")

    def session_restart(cores: int | None = None, version: str | None = None) -> str:
        """Restart the COMSOL server process and reconnect (recovery / clean state).

        All models are unloaded by COMSOL; save them with model_save first and
        reload afterwards with model_load.
        """
        def _restart():
            result = app.session.restart(cores=cores, version=version)
            app.models.reset_registry()
            result["note"] = "COMSOL restarted; previously loaded models were unloaded."
            return result
        return run_tool(_restart, context="session_restart")

    def session_kill() -> str:
        """Force-kill the managed COMSOL server process (escape hatch).

        Use when a solve hangs and ``job_cancel`` cannot stop it. Afterwards call
        ``session_start`` to bring COMSOL back (models must be reloaded/saved first).
        """
        return run_tool(lambda: app.session.terminate_server_process(), context="session_kill")

    def job_list(status: str | None = None, limit: int = 20) -> str:
        """List background jobs (solves, animations, batch evaluations).

        Args:
            status: filter by pending | running | success | error | cancelled.
            limit: maximum number of jobs to return (newest first).
        """
        jobs = app.jobs.list(limit=limit, status=status)
        return dumps({"ok": True, "jobs": [j.to_dict() for j in jobs], "count": len(jobs)})

    def job_status(job_id: str, include_result: bool = False) -> str:
        """Return the status / progress of a background job."""
        job = app.jobs.get(job_id)
        if job is None:
            return dumps({"ok": False, "error": f"Job '{job_id}' not found.", "code": "job_not_found"})
        return dumps({"ok": True, **job.to_dict(include_result=include_result)})

    def job_cancel(job_id: str) -> str:
        """Request cancellation of a background job.

        Cancellation is cooperative: it stops multi-step jobs between steps and is
        ignored (documented) by a single monolithic COMSOL solve.
        """
        job = app.jobs.cancel(job_id)
        if job is None:
            return dumps({"ok": False, "error": f"Job '{job_id}' not found.", "code": "job_not_found"})
        return dumps({"ok": True, **job.to_dict()})

    def job_wait(job_id: str, timeout_s: float = 60.0) -> str:
        """Wait up to ``timeout_s`` seconds for a job to finish, then return its status."""
        job = app.jobs.wait(job_id, timeout=timeout_s)
        if job is None:
            return dumps({"ok": False, "error": f"Job '{job_id}' not found.", "code": "job_not_found"})
        return dumps({"ok": True, **job.to_dict(include_result=True)})

    for fn in (session_start, session_connect, session_status, session_stop,
               session_restart, session_kill, job_list, job_status, job_cancel, job_wait):
        add_tool(server, fn)
