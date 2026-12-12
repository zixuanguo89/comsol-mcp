"""COMSOL session lifecycle management (start / connect / stop / restart).

MPh wraps COMSOL's singleton ``ModelUtil`` client.  Only one client can exist
per Python process, but it *can* disconnect and reconnect to a newly started
COMSOL server, which is what :meth:`SessionManager.restart` exploits for
recovery.  The COMSOL server process itself is started through
``comsolmphserver`` (client–server mode) which keeps the model in a separate,
crash-isolatable process.
"""

from __future__ import annotations

import atexit
import os
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ..config import Settings, settings as global_settings
from ..errors import ComsolMCPError, NotStartedError, translate


class SessionManager:
    """Owns the MPh client and the COMSOL server process."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or global_settings()
        self._client = None          # mph.Client
        self._server = None          # mph.Server
        self.state = "disconnected"  # disconnected | starting | connected | error
        self.last_error: str | None = None
        self.started_at: float | None = None
        self.mode = "client-server"
        self._lock = threading.RLock()
        self._register_atexit()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def client(self):
        return self._client

    @property
    def server(self):
        return self._server

    def connected(self) -> bool:
        if self._client is None:
            return False
        try:
            if self._client.standalone if hasattr(self._client, "standalone") else False:
                return self.state == "connected"
            return bool(self._client.port) and self.state == "connected"
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def _import_mph(self):
        try:
            import mph  # noqa: F401
            return mph
        except Exception as exc:  # pragma: no cover
            raise ComsolMCPError(
                "The Python package 'mph' is not installed or cannot be imported.",
                hint="Run: pip install mph jpype1",
                code="dependency_missing",
            ) from exc

    def _reset_client_link(self) -> None:
        """Clear a dead/stale client connection so it can reconnect to a new server.

        COMSOL's ModelUtil keeps the client object for the whole process lifetime,
        and after a server crash ``client.disconnect()`` raises
        ``IllegalStateException: Tried to disconnect while not connected`` while
        leaving the stale port attribute set — which then blocks reconnect.  This
        helper makes the MPh client object reusable.
        """
        client = self._client
        if client is None:
            return
        try:
            if getattr(client, "port", None):
                client.disconnect()
        except Exception:
            pass
        try:
            if getattr(client, "port", None):
                client.port = None
            if getattr(client, "host", None):
                client.host = None
        except Exception:
            pass

    def start(self, *, cores: int | None = None, version: str | None = None,
              port: int | None = None, standalone: bool | None = None,
              force: bool = False) -> dict:
        """Start COMSOL (server + client) if it is not already running."""
        with self._lock:
            if self.connected() and not force:
                return self.status()
            mph = self._import_mph()
            version = version or self.settings.version
            cores = cores if cores is not None else (self.settings.cores or None)
            port = port if port is not None else (self.settings.server_port or 0)
            if standalone is None:
                standalone = self.settings.session_mode == "stand-alone"
            # Recover a stale client link left behind by a crashed/killed server.
            if self._client is not None and getattr(self._client, "port", None) and self.state != "connected":
                self._reset_client_link()
            self.state = "starting"
            self.last_error = None
            t0 = time.time()
            try:
                if standalone:
                    self.mode = "stand-alone"
                    if self._client is not None and not self._client.standalone:
                        raise ComsolMCPError(
                            "This MCP process already connected to a COMSOL server; "
                            "it cannot switch to stand-alone mode without a restart.",
                            code="mode_conflict",
                        )
                    if self._client is None:
                        self._client = mph.Client(cores=cores, version=version)
                    self.state = "connected"
                else:
                    self.mode = "client-server"
                    if self._server is not None and self._server.running():
                        pass  # reuse existing server
                    else:
                        options = {}
                        prefs = os.getenv("COMSOL_MCP_PREFSDIR")
                        if prefs:
                            directory = Path(prefs).expanduser().resolve()
                            directory.mkdir(parents=True, exist_ok=True)
                            options["arguments"] = ["-prefsdir", str(directory)]
                        self._server = mph.Server(
                            cores=cores,
                            version=version,
                            port=port,
                            multi=self.settings.server_multi,
                            timeout=self.settings.start_timeout,
                            **options,
                        )
                    if self._client is None:
                        self._client = mph.Client(version=version, port=self._server.port,
                                                  host=self.settings.connect_host)
                    else:
                        self._client.connect(self._server.port, self.settings.connect_host)
                    self.state = "connected"
                self.started_at = time.time()
                return self.status(elapsed_s=round(time.time() - t0, 2))
            except Exception as exc:
                self.state = "error"
                err = translate(exc, context="Starting COMSOL")
                self.last_error = err.message
                # Clean up a half-started server, keep the client for retry.
                try:
                    if self._server is not None and self._server.running():
                        self._server.stop()
                except Exception:
                    pass
                raise err

    def connect(self, port: int, host: str | None = None) -> dict:
        """Connect the existing client to an external COMSOL server."""
        with self._lock:
            mph = self._import_mph()
            host = host or self.settings.connect_host
            if self._client is None:
                self._client = mph.Client(version=self.settings.version, port=port, host=host)
            else:
                if self._client.port:
                    self._client.disconnect()
                self._client.connect(port, host)
            self.state = "connected"
            self.mode = "client-server"
            self.started_at = time.time()
            return self.status()

    def connect_or_start(self, port: int | None = None) -> dict:
        """Connect to ``port`` when given, otherwise start a local session."""
        if port:
            return self.connect(port)
        return self.start()

    def stop(self, *, stop_server: bool = True) -> dict:
        with self._lock:
            messages = []
            try:
                if self._client is not None and getattr(self._client, "port", None):
                    self._client.clear()
                    self._client.disconnect()
                    messages.append("client disconnected")
            except Exception as exc:
                messages.append(f"client disconnect issue: {exc}")
            self._reset_client_link()
            if stop_server and self._server is not None:
                try:
                    if self._server.running():
                        self._server.stop()
                        messages.append("COMSOL server stopped")
                except Exception as exc:
                    messages.append(f"server stop issue: {exc}")
                self._server = None
            self.state = "disconnected"
            self.started_at = None
            return {"ok": True, "messages": messages, **self.status()}

    def restart(self, **kwargs: Any) -> dict:
        """Restart the COMSOL server (and reconnect the client)."""
        with self._lock:
            self.stop(stop_server=True)
            time.sleep(0.5)
            return self.start(**kwargs)

    def ensure(self) -> Any:
        """Return a connected MPh client, auto-starting COMSOL when enabled."""
        if self.connected():
            return self._client
        if self.settings.autostart:
            self.start()
            if self.connected():
                return self._client
        raise NotStartedError()

    def terminate_server_process(self) -> dict:
        """Force-kill the managed COMSOL server process (recovery escape hatch).

        The MPh client object is kept and its stale link is cleared, so a
        subsequent ``session_start`` / ``session_restart`` can bring COMSOL back
        without restarting the MCP server process.
        """
        with self._lock:
            killed = False
            if self._server is not None and self._server.running():
                try:
                    self._server.process.kill()
                    killed = True
                except Exception:
                    pass
            self._server = None
            self._reset_client_link()
            self.last_error = "COMSOL server process was killed."
            self.state = "disconnected"
            return {"ok": True, "killed": killed, "state": self.state,
                    "hint": "Call session_start (or session_restart) to bring COMSOL back; "
                            "previously loaded models were lost."}

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    def status(self, elapsed_s: float | None = None) -> dict:
        data: dict[str, Any] = {
            "ok": True,
            "state": self.state,
            "connected": self.connected(),
            "mode": self.mode,
            "version": None,
            "port": None,
            "host": None,
            "cores": None,
            "modules": [],
            "models": [],
            "uptime_s": round(time.time() - self.started_at, 1) if self.started_at else None,
            "comsol_root": self.settings.comsol_root,
            "workdir": self.settings.workdir,
            "last_error": self.last_error,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        }
        if elapsed_s is not None:
            data["start_elapsed_s"] = elapsed_s
        c = self._client
        if c is not None:
            try:
                data["version"] = str(c.version)
                data["mode"] = "stand-alone" if getattr(c, "standalone", False) else "client-server"
                data["port"] = getattr(c, "port", None)
                data["host"] = getattr(c, "host", None)
                try:
                    data["cores"] = int(c.cores)
                except Exception:
                    pass
                try:
                    data["modules"] = sorted(c.modules())
                except Exception:
                    pass
                try:
                    data["models"] = sorted(c.names())
                except Exception:
                    pass
            except Exception:
                pass
        if self._server is not None:
            data["server_port"] = self._server.port
            data["server_running"] = self._server.running()
        return data

    # ------------------------------------------------------------------
    def _register_atexit(self) -> None:
        def _cleanup():
            if self.settings.keep_alive:
                return
            try:
                if self._client is not None and getattr(self._client, "port", None):
                    self._client.disconnect()
            except Exception:
                pass
            try:
                if self._server is not None and self._server.running():
                    self._server.stop()
            except Exception:
                pass

        atexit.register(_cleanup)


# Process-wide singleton, populated by the server at import time.
SESSION: SessionManager | None = None


def session() -> SessionManager:
    global SESSION
    if SESSION is None:
        SESSION = SessionManager()
    return SESSION
