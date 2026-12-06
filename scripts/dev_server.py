"""Start / stop a shared COMSOL server for development and testing.

Using one COMSOL server with ``-multi on`` lets many test processes and agents
connect cheaply (~2 s) instead of starting their own server (~7-15 s).

Usage::

    python scripts/dev_server.py --ensure     # start if not running, wait until ready
    python scripts/dev_server.py --status
    python scripts/dev_server.py --stop

The server listens on port 2059 by default (configurable with --port).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / ".dev"
STATE_FILE = STATE_DIR / "comsol_server.json"
LOG_FILE = STATE_DIR / "comsol_server.log"
STOP_FILE = STATE_DIR / "comsol_server.stop"
DEFAULT_PORT = 2059


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=15)
        return str(pid) in out.stdout
    except Exception:
        return False


def ensure(port: int = DEFAULT_PORT, cores: int | None = None, wait_s: int = 300) -> int:
    """Ensure a shared server is listening on ``port``; returns the port."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if port_open(port):
        return port
    # Is a hub process alive but still starting?
    state = read_state()
    if state.get("port") == port and _pid_alive(state.get("hub_pid", 0)):
        if wait_for(port, wait_s):
            return port
    STOP_FILE.unlink(missing_ok=True)
    for attempt in range(2):
        with open(LOG_FILE, "a", encoding="utf-8") as log:
            log.write(f"\n=== starting dev server {time.strftime('%Y-%m-%d %H:%M:%S')} (attempt {attempt+1}) ===\n")
            log.flush()
            flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--run", "--port", str(port),
                 "--cores", str(cores or 0)],
                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=flags, close_fds=True,
            )
        deadline = time.time() + wait_s
        while time.time() < deadline:
            state = read_state()
            if state.get("port") == port and port_open(port):
                time.sleep(0.3)
                return port
            if proc.poll() is not None:
                break
            time.sleep(0.5)
        # Server failed to come up; kill leftovers and retry once.
        if port_open(port):
            return port
        try:
            taskkill = ["taskkill", "/PID", str(proc.pid), "/T", "/F"]
            subprocess.run(taskkill, capture_output=True, timeout=20)
        except Exception:
            pass
        time.sleep(1)
    tail = ""
    try:
        tail = "\n".join(LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
    except Exception:
        pass
    raise SystemExit(f"Shared COMSOL server did not start on port {port}. Log tail:\n{tail}")


def wait_for(port: int, wait_s: int) -> bool:
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.5)
    return False


def wait_closed(port: int, wait_s: int = 90) -> bool:
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if not port_open(port):
            return True
        time.sleep(0.5)
    return False


def status(port: int = DEFAULT_PORT) -> dict:
    state = read_state()
    report = {
        "port": port,
        "listening": port_open(port),
        "state": state,
        "hub_alive": _pid_alive(state.get("hub_pid", 0)),
        "server_alive": _pid_alive(state.get("server_pid", 0)),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def stop(port: int = DEFAULT_PORT) -> None:
    state = read_state()
    STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    STOP_FILE.write_text("stop", encoding="utf-8")
    deadline = time.time() + 40
    hub = state.get("hub_pid", 0)
    while time.time() < deadline:
        if not _pid_alive(hub) and not port_open(port):
            break
        time.sleep(0.5)
    for pid_name in ("hub_pid", "server_pid"):
        pid = state.get(pid_name, 0)
        if pid and _pid_alive(pid):
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20)
            except Exception:
                pass
    # Kill any process still listening on the port (orphaned COMSOL server).
    try:
        conns = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=20)
        for line in conns.stdout.splitlines():
            if f":{port}" in line and "LISTENING" in line:
                pid = int(line.split()[-1])
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20)
    except Exception:
        pass
    if not wait_closed(port, 60):
        print(json.dumps({"ok": False, "warning": f"port {port} still listening after stop"}))
    STOP_FILE.unlink(missing_ok=True)
    STATE_FILE.unlink(missing_ok=True)
    print(json.dumps({"ok": True, "stopped": True, "port": port}))


def run(port: int, cores: int) -> None:
    """Foreground hub process: owns the COMSOL server and waits for a stop request."""
    import mph
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    server = mph.Server(cores=(cores or None), port=port, multi=True, timeout=300)
    STATE_FILE.write_text(json.dumps({
        "port": server.port,
        "server_pid": server.process.pid,
        "hub_pid": os.getpid(),
        "started": time.time(),
        "cores": cores,
    }, indent=2), encoding="utf-8")
    try:
        while not STOP_FILE.exists():
            if not server.running():
                break
            time.sleep(0.5)
    finally:
        try:
            server.stop()
        except Exception:
            pass
        STATE_FILE.unlink(missing_ok=True)
        STOP_FILE.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shared COMSOL server for development/testing")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ensure", action="store_true", help="start the server if needed")
    group.add_argument("--start", action="store_true", help="start the server (foreground)")
    group.add_argument("--stop", action="store_true", help="stop the server")
    group.add_argument("--status", action="store_true", help="print server status")
    group.add_argument("--run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--cores", type=int, default=0)
    args = parser.parse_args(argv)
    if args.run:
        run(args.port, args.cores)
        return 0
    if args.stop:
        stop(args.port)
        return 0
    if args.status:
        status(args.port)
        return 0
    if args.start:
        run(args.port, args.cores)
        return 0
    ensure(args.port, args.cores or None)
    print(json.dumps({"ok": True, "port": args.port, "listening": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
