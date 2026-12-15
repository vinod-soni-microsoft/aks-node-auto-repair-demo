"""Shared helpers for tests/integration and tests/security (run with backend/.venv)."""
from __future__ import annotations

import importlib.util
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
BACKEND = ROOT / "backend"
SCRATCH = TESTS_DIR / ".tmp" / "pytest"
PY = sys.executable

# Make `app` and `runner` importable (in-process tests) without installing anything.
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Never let a test pick up the developer's kubeconfig / in-cluster identity.
os.environ["KUBECONFIG"] = str(TESTS_DIR / ".tmp" / "no-such-kubeconfig")
for _var in ("KUBERNETES_SERVICE_HOST", "KUBERNETES_SERVICE_PORT"):
    os.environ.pop(_var, None)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


@pytest.fixture(scope="session")
def fakes():
    """In-memory fake Kubernetes objects from backend/tests/fakes.py (TEST DOUBLES, not a cluster)."""
    return _load("backend_test_fakes", BACKEND / "tests" / "fakes.py")


@pytest.fixture
def scratch(request) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.name)[:80]
    path = SCRATCH / f"{safe}-{os.getpid()}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(predicate, timeout: float = 20.0, interval: float = 0.25, what: str = "condition"):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {what}; last value: {last!r}")


class Proc:
    def __init__(self, args: list[str], cwd: Path, env: dict[str, str] | None = None, log: Path | None = None):
        self.args = args
        self.log_path = log
        self._log = log.open("w", encoding="utf-8") if log else subprocess.DEVNULL
        full_env = {**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})}
        self.popen = subprocess.Popen(args, cwd=cwd, env=full_env, stdout=self._log, stderr=subprocess.STDOUT)

    @property
    def alive(self) -> bool:
        return self.popen.poll() is None

    def stop(self) -> None:
        if self.alive:
            self.popen.terminate()
            try:
                self.popen.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.popen.kill()
                self.popen.wait(timeout=10)
        if self._log is not subprocess.DEVNULL:
            self._log.close()  # type: ignore[union-attr]

    def output(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace") if self.log_path and self.log_path.exists() else ""


def wait_http(url: str, timeout: float = 30.0, proc: Proc | None = None) -> None:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        if proc is not None and not proc.alive:
            raise RuntimeError(f"process exited early: {proc.args}\n{proc.output()[-2000:]}")
        try:
            if httpx.get(url, timeout=2.0).status_code < 500:
                return
        except httpx.HTTPError as exc:
            last = exc
        time.sleep(0.2)
    raise TimeoutError(f"{url} not ready: {last}")


@pytest.fixture
def procs() -> Iterator[list[Proc]]:
    started: list[Proc] = []
    yield started
    for p in reversed(started):
        p.stop()


@pytest.fixture
def spawn(procs: list[Proc], scratch: Path):
    def _spawn(name: str, args: list[str], cwd: Path, env: dict[str, str] | None = None, ready: str | None = None) -> Proc:
        proc = Proc(args, cwd, env, scratch / f"{name}.log")
        procs.append(proc)
        if ready:
            wait_http(ready, proc=proc)
        return proc

    return _spawn


def start_backend(spawn, port: int, env: dict[str, str], name: str = "backend") -> Proc:
    base = {
        "KUBECONFIG": os.environ["KUBECONFIG"],
        "EXPERIMENTS_ENABLED": "false", "RUNNER_URL": "", "RUNNER_TOKEN": "", "LOADGEN_URL": "",
    }
    return spawn(
        name, [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], BACKEND,
        {**base, **env}, ready=f"http://127.0.0.1:{port}/api/health",
    )
