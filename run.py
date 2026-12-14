#!/usr/bin/env python3
"""One-command local launcher.

Creates the backend virtual environment, installs backend and frontend
dependencies, then starts the FastAPI backend and the Vite dev server together.
Press Ctrl+C to stop both. Uses only the Python standard library.
"""

import os
import shutil
import subprocess
import sys
import time
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV = BACKEND / ".venv"
MIN_PYTHON = (3, 10)


def fail(message: str) -> None:
    print(f"\nError: {message}", file=sys.stderr)
    sys.exit(1)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def setup_backend() -> None:
    if not venv_python().exists():
        print("Creating backend virtual environment...")
        venv.create(VENV, with_pip=True)
    print("Installing backend dependencies...")
    subprocess.run(
        [str(venv_python()), "-m", "pip", "install", "--quiet", "-r", "requirements.txt"],
        cwd=BACKEND,
        check=True,
    )


def setup_frontend(npm: str) -> None:
    print("Installing frontend dependencies...")
    subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=FRONTEND, check=True)


def main() -> None:
    if sys.version_info < MIN_PYTHON:
        fail(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ is required.")

    npm = shutil.which("npm")
    if npm is None:
        fail(
            "npm was not found. The React frontend needs Node.js 20.19+ or 22.12+ "
            "(https://nodejs.org)."
        )

    try:
        setup_backend()
        setup_frontend(npm)
    except subprocess.CalledProcessError as exc:
        fail(f"Dependency installation failed (exit code {exc.returncode}).")

    backend = subprocess.Popen(
        [str(venv_python()), "-m", "uvicorn", "app.main:app",
         "--reload", "--host", "127.0.0.1", "--port", "8000"],
        cwd=BACKEND,
    )
    frontend = subprocess.Popen([npm, "run", "dev"], cwd=FRONTEND)
    processes = [backend, frontend]

    print("\nBackend:  http://127.0.0.1:8000  (API docs at /docs)")
    print("Frontend: http://localhost:5173")
    print("Press Ctrl+C to stop.\n")

    try:
        # If either server exits on its own, stop the other one too.
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in processes:
            if p.poll() is None:
                p.terminate()
        for p in processes:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
