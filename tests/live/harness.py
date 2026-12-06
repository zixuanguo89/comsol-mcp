"""Live-test harness: connect to the shared COMSOL dev server quickly.

Every agent/test can use::

    from harness import LiveSession

    with LiveSession("geometry") as live:
        model = live.model            # mph.Model with a component + geometry
        live.client                   # mph.Client
        live.run(lambda: ...)         # direct MPh/Java work

or for a script with no model setup::

    with LiveSession("probe", create_model=False) as live:
        client = live.client

Connection strategy (IMPORTANT for parallel agents):
COMSOL's server allows only ONE client at a time; multiple parallel agents must
NOT share it (an extra connect attempt can break the current user's session).
Therefore the harness starts a PRIVATE COMSOL server process per test session by
default (`shared=False`). It takes ~15-25 s but is reliable and isolated.

Pass ``shared=True`` only for quick single-user checks when you know nobody else
is connected; pass ``own=True`` to force a private session explicitly.
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEV_PORT = 2059

sys.path.insert(0, str(ROOT / "src"))


def ensure_server(port: int = DEV_PORT) -> int:
    import importlib.util
    script = ROOT / "scripts" / "dev_server.py"
    spec = importlib.util.spec_from_file_location("dev_server", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.ensure(port)


class LiveSession:
    """Context manager giving a connected MPh client (shared server preferred)."""

    def __init__(self, tag: str = "test", *, create_model: bool = True,
                 dimension: int = 3, port: int = DEV_PORT, own: bool = False,
                 shared: bool = False, components: bool = True, timeout_s: int = 120):
        self.tag = tag
        self.create_model = create_model
        self.dimension = dimension
        self.port = port
        self.own = own
        self.shared = shared or own is False and os.environ.get("COMSOL_TEST_SHARED") == "1"
        self.components = components
        self.timeout_s = timeout_s
        self.client = None
        self.model = None
        self.server = None
        self.mode = "disconnected"
        self._mph = None

    # ------------------------------------------------------------------
    def _connect_private(self):
        """Start a private COMSOL server process and connect to it."""
        mph = self._mph
        cores = int(os.environ.get("COMSOL_TEST_CORES", "2")) or None
        last_error = None
        for attempt in range(3):
            self.server = mph.Server(cores=cores, port=0, timeout=240)
            try:
                self.client.connect(self.server.port)
                self.mode = "private"
                return
            except Exception as exc:  # pragma: no cover - transient
                last_error = exc
                try:
                    self.server.stop()
                except Exception:
                    pass
                time.sleep(2)
        raise RuntimeError(f"Could not connect to a private COMSOL server: {last_error}")

    def __enter__(self) -> "LiveSession":
        import mph
        self._mph = mph
        t0 = time.time()
        self.client = mph.Client(host=None)  # JVM in clientapi mode, not connected yet
        if self.own or not self.shared:
            self._connect_private()
        else:
            try:
                ensure_server(self.port)
            except SystemExit as exc:
                print(f"[harness] shared server unavailable ({exc}); using a private server")
            if self.server is None:
                last_error = None
                for attempt in range(4):
                    try:
                        self.client.connect(self.port)
                        self.mode = "shared"
                        break
                    except Exception as exc:
                        last_error = exc
                        time.sleep(2)
                if self.mode != "shared":
                    print(f"[harness] shared server busy ({last_error}); using a private server")
                    self._connect_private()
        self.connect_time = time.time() - t0
        if self.create_model:
            self.model = self.client.create(f"test_{self.tag}")
            if self.dimension and self.components:
                comp = self.model.java.component().create("comp1", True)
                comp.geom().create("geom1", int(self.dimension))
        return self

    # ------------------------------------------------------------------
    def run(self, fn, *args, **kwargs):
        """Run arbitrary Python/COMSOL code (same process/thread)."""
        return fn(*args, **kwargs)

    def __exit__(self, exc_type, exc, tb) -> None:
        errors = []
        if self.client is not None:
            try:
                self.client.clear()
            except Exception:
                errors.append("clear failed")
            try:
                self.client.disconnect()
            except Exception:
                errors.append("disconnect failed")
        if self.server is not None:
            try:
                self.server.stop()
            except Exception:
                errors.append("server stop failed")
        self.client = None
        if exc_type is None and errors:
            print("harness cleanup warnings:", errors)


@contextlib.contextmanager
def model_context(tag: str = "test", dimension: int = 3):
    with LiveSession(tag, dimension=dimension) as live:
        yield live.model, live.client


def main_wrapper(fn):
    """Decorator: run a test function and print a summary."""
    def wrapper(*args, **kwargs):
        failures = []
        t0 = time.time()
        try:
            result = fn(*args, **kwargs)
            if result is False:
                failures.append("test returned False")
        except Exception:
            failures.append(traceback.format_exc())
        print(f"\n{'='*70}\n{'PASS' if not failures else 'FAIL'} in {time.time()-t0:.1f}s")
        if failures:
            print("\n".join(failures))
            return 1
        return 0
    return wrapper


if __name__ == "__main__":
    # Self-test.
    with LiveSession("harness_selftest") as live:
        print("connected in %.1fs (%s)" % (live.connect_time, live.mode), live.client)
        model = live.model
        print("model:", model.name())
        comp = model.java.component("comp1")
        geom = comp.geom("geom1")
        blk = geom.create("blk1", "Block")
        blk.set("size", ["1", "1", "1"])
        geom.run()
        print("domains:", geom.getNDomains(), "boundaries:", geom.getNBoundaries())
    print("self-test OK")
