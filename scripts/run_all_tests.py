"""Run the full unit test suite and optionally the live integration tests.

Usage:
    python scripts/run_all_tests.py                 # unit tests only
    python scripts/run_all_tests.py --live          # unit + all live tests
    python scripts/run_all_tests.py --live --only geometry,physics

Live tests are plain scripts under tests/live/ that print PASS/FAIL; they are
executed one after another (each connects to the shared COMSOL dev server).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def env() -> dict:
    e = dict(os.environ)
    e["PYTHONPATH"] = str(SRC) + os.pathsep + e.get("PYTHONPATH", "")
    e["PYTHONIOENCODING"] = "utf-8"
    e["COMSOL_MCP_WORKDIR"] = str(ROOT / "comsol_workspace")
    return e


def run(cmd: list[str], timeout: int = 900) -> tuple[int, str]:
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env(), capture_output=True, text=True,
                          timeout=timeout, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out + f"\n[{time.time()-t0:.1f}s]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="also run live COMSOL tests")
    parser.add_argument("--only", default="", help="comma separated live test name filter")
    args = parser.parse_args()

    failures: list[str] = []
    print("=" * 70)
    print("UNIT TESTS (pytest)")
    print("=" * 70)
    rc, out = run([sys.executable, "-m", "pytest", "tests/unit", "-q"], timeout=600)
    print(out[-6000:])
    if rc != 0:
        failures.append("unit tests")

    print("=" * 70)
    print("MCP SMOKE TEST (spawns server over stdio)")
    print("=" * 70)
    rc, out = run([sys.executable, "tests/live/mcp_smoke.py"], timeout=900)
    print(out[-8000:])
    if rc != 0:
        failures.append("mcp smoke")

    if args.live:
        filters = [f.strip() for f in args.only.split(",") if f.strip()]
        scripts = sorted((ROOT / "tests" / "live").glob("test_*.py"))
        scripts += sorted((ROOT / "tests" / "live").glob("e2e_*.py"))
        for script in scripts:
            name = script.stem.replace("test_", "").replace("e2e_", "e2e-")
            if filters and not any(f in name for f in filters):
                continue
            if script.name in ("test_session_manager.py",):
                continue  # starts its own private COMSOL session; run manually
            print("=" * 70)
            print(f"LIVE TEST: {script.name}")
            print("=" * 70)
            try:
                rc, out = run([sys.executable, str(script)], timeout=1800)
                print(out[-8000:])
                passed = rc == 0 and "FAIL" not in out.split("PASS")[-1][:200]
                if not passed:
                    failures.append(script.name)
            except subprocess.TimeoutExpired:
                failures.append(f"{script.name} (timeout)")
                print("TIMEOUT")

    print("\n" + "=" * 70)
    if failures:
        print("FAILURES:", failures)
        return 1
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
