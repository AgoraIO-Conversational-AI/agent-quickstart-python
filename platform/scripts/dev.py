from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def configured_port(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        port = int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a valid port number.") from None
    if not 1 <= port <= 65535:
        raise SystemExit(f"{name} must be between 1 and 65535.")
    return port


def port_is_available(port: int) -> bool:
    addresses = (
        (socket.AF_INET, ("127.0.0.1", port)),
        (socket.AF_INET6, ("::1", port, 0, 0)),
    )
    for family, address in addresses:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(address)
            except OSError:
                return False
    return True


def find_available_port(preferred: int, reserved: set[int]) -> int:
    for port in range(preferred, min(preferred + 100, 65536)):
        if port not in reserved and port_is_available(port):
            return port
    raise SystemExit(
        f"Could not find an available port between {preferred} "
        f"and {min(preferred + 99, 65535)}."
    )


def sso_origin_and_port() -> tuple[str, int] | None:
    if os.getenv("AUTH_MODE", "bypass").lower() != "sso":
        return None
    redirect_uri = os.getenv("AGORA_SSO_REDIRECT_URI", "").strip()
    if not redirect_uri:
        return None
    parsed = urlsplit(redirect_uri)
    if not parsed.scheme or not parsed.hostname:
        raise SystemExit("AGORA_SSO_REDIRECT_URI must be an absolute URL.")
    default_port = 443 if parsed.scheme == "https" else 80
    return f"{parsed.scheme}://{parsed.netloc}", parsed.port or default_port


def stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)


def main() -> int:
    if not (PROJECT_ROOT / ".venv" / "bin" / "python").exists():
        raise SystemExit("Dependencies are missing. Run `bun run install` first.")

    sso_config = sso_origin_and_port()
    requested_frontend_port = configured_port("FRONTEND_PORT", 3000)
    if sso_config:
        public_origin, requested_frontend_port = sso_config
        if not port_is_available(requested_frontend_port):
            raise SystemExit(
                f"SSO requires frontend port {requested_frontend_port}, but it "
                "is already in use. Free that port or update and register "
                "AGORA_SSO_REDIRECT_URI."
            )
        frontend_port = requested_frontend_port
    else:
        frontend_port = find_available_port(requested_frontend_port, set())
        public_origin = f"http://localhost:{frontend_port}"

    requested_backend_port = configured_port("BACKEND_PORT", 8000)
    backend_port = find_available_port(
        requested_backend_port,
        {frontend_port},
    )

    if frontend_port != requested_frontend_port:
        print(
            f"Frontend port {requested_frontend_port} is busy; "
            f"using {frontend_port}.",
            flush=True,
        )
    if backend_port != requested_backend_port:
        print(
            f"Backend port {requested_backend_port} is busy; "
            f"using {backend_port}.",
            flush=True,
        )

    environment = os.environ.copy()
    environment["APP_PUBLIC_URL"] = public_origin
    environment["API_PROXY_TARGET"] = f"http://127.0.0.1:{backend_port}"

    print(f"Frontend: {public_origin}", flush=True)
    print(f"Backend:  http://127.0.0.1:{backend_port}", flush=True)
    print("Press Ctrl+C to stop both processes.", flush=True)

    backend = subprocess.Popen(
        [
            str(PROJECT_ROOT / ".venv" / "bin" / "python"),
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            "server",
            "--reload",
            "--host",
            "127.0.0.1",
            "--port",
            str(backend_port),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        start_new_session=True,
    )
    frontend = subprocess.Popen(
        [
            "bun",
            "run",
            "--cwd",
            "client",
            "dev",
            "--",
            "--port",
            str(frontend_port),
            "--strictPort",
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        start_new_session=True,
    )
    processes = (backend, frontend)

    try:
        while all(process.poll() is None for process in processes):
            time.sleep(0.25)
    except KeyboardInterrupt:
        print("\nStopping development servers...", flush=True)
    finally:
        # Bun and the terminal can both forward Ctrl+C. Ignore additional
        # interrupts while the two child process groups are being reaped.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for process in reversed(processes):
            stop_process(process)

    failed = next(
        (
            process.returncode
            for process in processes
            if process.returncode not in (None, 0, -signal.SIGTERM)
        ),
        0,
    )
    return int(failed or 0)


if __name__ == "__main__":
    sys.exit(main())
