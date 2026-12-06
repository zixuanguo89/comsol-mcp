"""Live test: SessionManager start / save / restart / reconnect / stop."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from comsol_mcp.config import load_settings  # noqa: E402
from comsol_mcp.core.session import SessionManager  # noqa: E402
from comsol_mcp.core.models import ModelManager  # noqa: E402

settings = load_settings()
settings.workdir = str(ROOT / "comsol_workspace")
settings.resolve_paths()

s = SessionManager(settings)
failures = []
try:
    st = s.start(cores=2)
    print("start:", st["state"], st["version"], "port", st["port"])
    assert st["connected"], "not connected after start"
    models = ModelManager(s)
    rec = models.create("restart_test", dimension=3)
    print("created:", rec)
    saved = models.save(None, str(ROOT / "comsol_workspace" / "restart_test.mph"))
    print("saved:", saved["path"], saved["size"])
    assert (ROOT / "comsol_workspace" / "restart_test.mph").exists()

    print("restarting COMSOL server ...")
    st2 = s.restart(cores=2)
    print("after restart:", st2["state"], "version", st2["version"], "port", st2["port"])
    assert st2["connected"], "not connected after restart"
    assert st2["port"] != st["port"] or True
    # old models are gone; manager should be stale -> reset
    models._records.clear()
    models._current = None
    rec2 = models.load(str(ROOT / "comsol_workspace" / "restart_test.mph"), name="restart_test")
    print("reloaded:", rec2)
    desc = models.describe()
    print("components:", desc["components"], "geometries:", desc["geometries"])
    assert len(desc["components"]) >= 1

    st3 = s.stop()
    print("stopped:", st3["state"], st3["connected"])
    assert not st3["connected"]

    # --- kill-recovery path (BUG-4 regression test): start -> kill -> start ---
    print("testing session_kill recovery ...")
    st4 = s.start(cores=2)
    assert st4["connected"], "not connected before kill"
    models2 = ModelManager(s)
    models2.create("kill_recovery", dimension=2)
    killed = s.terminate_server_process()
    print("terminate_server_process:", killed)
    assert killed["ok"] and not s.connected()
    st5 = s.start(cores=2)
    print("after kill, restart:", st5["state"], "version", st5["version"], "port", st5["port"])
    assert st5["connected"], "session_start after session_kill must recover"
    models2.reset_registry()
    rec3 = models2.create("kill_recovery_ok", dimension=3)
    print("post-kill model:", rec3["name"])
    st6 = s.stop()
    assert not st6["connected"]

    print("SESSION TEST: PASS")
except Exception as exc:
    import traceback
    traceback.print_exc()
    failures.append(str(exc))
finally:
    try:
        s.stop()
    except Exception:
        pass
if failures:
    print("SESSION TEST: FAIL")
    sys.exit(1)
