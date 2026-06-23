#!/usr/bin/env python3
"""One-command launcher for cpg-sales-intelligence.

Run from the repo root with the system Python (3.11+):

    python run.py --install        # first run: install deps + build warehouse + start servers
    python run.py                  # thereafter: just start the servers
    python run.py --rebuild        # force-rebuild the warehouse
    python run.py --no-browser     # don't auto-open the dashboard
    python run.py --api-port 9000 --ui-port 9501

What it does, in order:

1. Bootstraps `.env` from `.env.example` if missing; warns + offers an
   interactive paste when `OPENAI_API_KEY` is empty (Narrate / Ask tabs
   need it; everything else doesn't).
2. With `--install`: `pip install -r requirements.txt` + `pip install -e .`
   (uses `sys.executable` so the dev's active venv wins).
3. Builds `data/warehouse.duckdb` via `python -m pipeline` if it's
   missing (or `--rebuild` was passed).
4. Starts API (`uvicorn api.app:app --port 8000`) and UI (`streamlit run
   code/ui/app.py --server.port 8501`) as subprocesses; both inherit the
   parent's stdout / stderr so logs stream live.
5. Polls `http://localhost:<api-port>/health` until 200, then opens the
   browser at the UI URL.
6. On Ctrl+C (or either child dying) terminates both cleanly — process
   group on POSIX, CTRL_BREAK on Windows.

Friendly error if a required dependency is missing: prints
`python run.py --install` and exits without traceback.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

# Resolved once at import so test helpers can override per-call instead.
REPO_ROOT = Path(__file__).resolve().parent
ENV_FILE = REPO_ROOT / ".env"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
WAREHOUSE_DB = REPO_ROOT / "data" / "warehouse.duckdb"
CODE_DIR = REPO_ROOT / "code"

DEFAULT_API_PORT = 8000
DEFAULT_UI_PORT = 8501
HEALTH_TIMEOUT_SECONDS = 45

REQUIRED_MODULES: list[tuple[str, str]] = [
    ("duckdb",    "duckdb"),
    ("fastapi",   "fastapi"),
    ("uvicorn",   "uvicorn"),
    ("streamlit", "streamlit"),
    ("requests",  "requests"),
]


# --------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run",
        description="One-command launcher for cpg-sales-intelligence (no Docker).",
    )
    parser.add_argument("--install", action="store_true",
                        help="pip install -r requirements.txt && pip install -e .")
    parser.add_argument("--rebuild", action="store_true",
                        help="rebuild data/warehouse.duckdb even if present")
    parser.add_argument("--no-browser", action="store_true",
                        help="don't auto-open the dashboard in a browser")
    parser.add_argument("--api-port", type=int, default=DEFAULT_API_PORT,
                        help=f"API port (default {DEFAULT_API_PORT})")
    parser.add_argument("--ui-port", type=int, default=DEFAULT_UI_PORT,
                        help=f"UI port (default {DEFAULT_UI_PORT})")
    return parser


# -------------------------------------------------- URL helpers (tested)


def health_url(api_port: int) -> str:
    return f"http://localhost:{api_port}/health"


def ui_url(ui_port: int) -> str:
    return f"http://localhost:{ui_port}"


# ------------------------------------------------ .env bootstrap (tested)


def _read_env_value(name: str, *, env_file: Path = ENV_FILE) -> str:
    """Return the value of `name` in `env_file`, or '' if missing/empty."""
    if not env_file.exists():
        return ""
    for raw in env_file.read_text().splitlines():
        line = raw.strip()
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    return ""


def _write_env_value(name: str, value: str, *, env_file: Path = ENV_FILE) -> None:
    """Set `name=value` in `env_file`, preserving every other line."""
    lines = env_file.read_text().splitlines() if env_file.exists() else []
    out: list[str] = []
    replaced = False
    for line in lines:
        if line.strip().startswith(f"{name}="):
            out.append(f"{name}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{name}={value}")
    env_file.write_text("\n".join(out) + "\n")


def bootstrap_env(
    *,
    env_file: Path = ENV_FILE,
    env_example: Path = ENV_EXAMPLE,
    interactive: bool = True,
    input_fn=None,
) -> bool:
    """Make sure `.env` exists. If `OPENAI_API_KEY` is empty AND interactive,
    offer to paste one. Returns True iff the key is non-empty afterwards.
    """
    input_fn = input_fn or input

    if not env_file.exists():
        if env_example.exists():
            shutil.copy(env_example, env_file)
            print(f"[run] created {env_file.name} from {env_example.name}")
        else:
            env_file.write_text("OPENAI_API_KEY=\n")
            print(f"[run] created empty {env_file.name} (no .env.example found)")

    if _read_env_value("OPENAI_API_KEY", env_file=env_file):
        return True

    print()
    print("[run] OPENAI_API_KEY is empty in .env.")
    print("      The sales / forecast tabs and the API work fine without it.")
    print("      The Narrate + Ask tabs (LLM-narrated insights) need it.")

    if not interactive:
        return False

    print()
    try:
        pasted = input_fn(
            "[run] Paste a key now (or press Enter to skip): "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return False

    if pasted:
        _write_env_value("OPENAI_API_KEY", pasted, env_file=env_file)
        print(f"[run] saved key to {env_file.name}")
        return True
    return False


# -------------------------------------------------- dependency + warehouse


def check_required_modules(modules: list[tuple[str, str]] = None) -> None:
    """Fail loudly + helpfully if any runtime dep is missing."""
    modules = modules or REQUIRED_MODULES
    missing: list[str] = []
    for module_name, pip_name in modules:
        try:
            __import__(module_name)
        except ImportError:
            missing.append(pip_name)
    if missing:
        sys.stderr.write(
            "[run] missing dependencies: " + ", ".join(missing) + "\n"
            "[run] run: python run.py --install\n"
        )
        sys.exit(2)


def install_dependencies(repo_root: Path = REPO_ROOT) -> None:
    print("[run] installing dependencies (pip install -r requirements.txt) ...")
    rc = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
        cwd=repo_root,
    ).returncode
    if rc != 0:
        sys.exit(f"[run] pip install -r requirements.txt failed (exit {rc})")
    print("[run] installing project (pip install -e .) ...")
    rc = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-e", "."],
        cwd=repo_root,
    ).returncode
    if rc != 0:
        sys.exit(f"[run] pip install -e . failed (exit {rc})")
    print("[run] dependencies installed.")


def ensure_warehouse(
    *,
    db_path: Path = WAREHOUSE_DB,
    repo_root: Path = REPO_ROOT,
    rebuild: bool = False,
) -> None:
    if db_path.exists() and not rebuild:
        print(f"[run] warehouse present at {db_path.relative_to(repo_root)} "
              f"(use --rebuild to regenerate)")
        return

    print("[run] building warehouse via python -m pipeline ...")
    env = _child_env(repo_root)
    rc = subprocess.run(
        [sys.executable, "-m", "pipeline"],
        cwd=repo_root, env=env,
    ).returncode
    if rc != 0:
        sys.exit(f"[run] pipeline failed (exit {rc})")
    print("[run] warehouse ready.")


# -------------------------------------------------- subprocess management


def _child_env(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "code")
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def _popen_kwargs() -> dict:
    """Cross-platform process-group setup so Ctrl+C tears down children cleanly."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"preexec_fn": os.setsid}


def start_api(
    api_port: int,
    *,
    repo_root: Path = REPO_ROOT,
    popen=subprocess.Popen,
) -> subprocess.Popen:
    cmd = [
        sys.executable, "-m", "uvicorn", "api.app:app",
        "--host", "0.0.0.0",
        "--port", str(api_port),
    ]
    return popen(cmd, cwd=repo_root, env=_child_env(repo_root), **_popen_kwargs())


def start_ui(
    ui_port: int,
    api_port: int,
    *,
    repo_root: Path = REPO_ROOT,
    popen=subprocess.Popen,
) -> subprocess.Popen:
    env = _child_env(repo_root)
    env["API_BASE_URL"] = f"http://localhost:{api_port}"
    cmd = [
        sys.executable, "-m", "streamlit", "run", "code/ui/app.py",
        "--server.port", str(ui_port),
        "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
    ]
    return popen(cmd, cwd=repo_root, env=env, **_popen_kwargs())


def wait_for_health(url: str, *, timeout: int = HEALTH_TIMEOUT_SECONDS) -> bool:
    """Poll `url` until it returns 200 or `timeout` seconds elapse."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def terminate_process(proc: subprocess.Popen, name: str) -> None:
    if proc.poll() is not None:
        return
    print(f"[run] stopping {name} ...")
    try:
        if sys.platform == "win32":
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        print(f"[run] {name} did not stop in 10s — killing")
        proc.kill()
        proc.wait()


# --------------------------------------------------------- main loop


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    bootstrap_env(interactive=sys.stdin.isatty())

    if args.install:
        install_dependencies()

    check_required_modules()
    ensure_warehouse(rebuild=args.rebuild)

    api_proc = start_api(args.api_port)
    print(f"[run] API: http://localhost:{args.api_port}  (waiting for /health ...)")

    if not wait_for_health(health_url(args.api_port)):
        sys.stderr.write("[run] API failed to come up within "
                         f"{HEALTH_TIMEOUT_SECONDS}s.\n")
        terminate_process(api_proc, "api")
        return 1
    print("[run] API healthy.")

    ui_proc = start_ui(args.ui_port, args.api_port)
    print(f"[run] UI: {ui_url(args.ui_port)}  (starting ...)")

    if not args.no_browser:
        # Streamlit takes a second to bind; opening too early gets a refused
        # connection on some platforms. Two seconds is enough in practice.
        time.sleep(2)
        try:
            webbrowser.open(ui_url(args.ui_port))
        except Exception as exc:  # noqa: BLE001 — webbrowser surface is wide
            print(f"[run] could not auto-open browser: {exc}")

    print()
    print("=" * 60)
    print(f"  API docs : http://localhost:{args.api_port}/docs")
    print(f"  Dashboard: {ui_url(args.ui_port)}")
    print("  Ctrl+C to stop both processes.")
    print("=" * 60)
    print()

    try:
        while True:
            if api_proc.poll() is not None:
                print(f"[run] API exited unexpectedly (rc={api_proc.returncode})")
                break
            if ui_proc.poll() is not None:
                print(f"[run] UI exited unexpectedly (rc={ui_proc.returncode})")
                break
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[run] Ctrl+C received.")

    terminate_process(ui_proc, "ui")
    terminate_process(api_proc, "api")
    print("[run] shutdown complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
