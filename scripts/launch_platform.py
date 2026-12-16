"""Desktop launcher: ensure the local platform is running, then open team channel."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
HEALTH_URL = "http://127.0.0.1:8787/healthz"
TEAM_URL = "http://127.0.0.1:8787/team"


def is_healthy() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=1.2) as response:
            return 200 <= response.status < 300
    except Exception:
        return False


def start_server() -> None:
    if not PYTHON.exists():
        raise FileNotFoundError(f"Virtual environment python not found: {PYTHON}")
    log_dir = ROOT / "data" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = open(log_dir / "server.log", "a", encoding="utf-8")
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    subprocess.Popen(
        [
            str(PYTHON),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8787",
        ],
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        creationflags=flags,
        close_fds=True,
    )
    for _ in range(40):
        time.sleep(0.25)
        if is_healthy():
            return


def main() -> None:
    open_browser = "--no-browser" not in sys.argv
    if not is_healthy():
        start_server()
    if open_browser:
        webbrowser.open(TEAM_URL)


if __name__ == "__main__":
    main()
