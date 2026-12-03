import subprocess
from pathlib import Path

import pytest

from src.tools import run_tests as rt
from src.tools.run_tests import run_tests

SOURCE = "def add(a, b):\n    return a + b\n"
DRAFT = "from my_module import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"


def _fake_run(monkeypatch, returncode=0, stdout="", stderr="", raises=None):
    """Replace subprocess.run with a fake that records each command and returns a fixed result."""
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[1] == "run":
            # The fake sees the sandbox folder while it still exists, as Docker would
            workdir = command[command.index("-v") + 1].split(":")[0]
            calls.append(sorted(str(p.relative_to(workdir)) for p in Path(workdir).rglob("*.py")))
            if raises:
                raise raises
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr(rt.subprocess, "run", run)
    return calls


def test_run_tests_returns_the_counts(monkeypatch):
    _fake_run(monkeypatch, returncode=1, stdout="..F\n1 failed, 2 passed in 0.01s\n")
    result = run_tests.invoke({"test_code": DRAFT, "text": SOURCE})
    assert result["exit_code"] == 1
    assert (result["passed"], result["failed"], result["errors"]) == (2, 1, 0)


def test_run_tests_counts_a_collection_error(monkeypatch):
    _fake_run(monkeypatch, returncode=2, stdout="ERROR test_draft.py\n1 error in 0.05s\n")
    result = run_tests.invoke({"test_code": DRAFT, "text": SOURCE})
    assert (result["exit_code"], result["errors"]) == (2, 1)


def test_run_tests_saves_pasted_code_as_my_module(monkeypatch):
    calls = _fake_run(monkeypatch, stdout="1 passed in 0.01s\n")
    run_tests.invoke({"test_code": DRAFT, "text": SOURCE})
    assert calls[1] == ["my_module.py", "test_draft.py"]


def test_run_tests_keeps_a_file_at_its_own_path(monkeypatch):
    calls = _fake_run(monkeypatch, stdout="1 passed in 0.01s\n")
    run_tests.invoke({"test_code": DRAFT, "path": "src/samples/sample2.py"})
    assert calls[1] == ["src/samples/sample2.py", "test_draft.py"]


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "error"),
    [
        (1, "", "failed to connect to the docker API", "Sandbox failed (exit 1)"),  # daemon stopped
        (125, "", "No such image: sandbox-pytest", "Sandbox failed (exit 125)"),
        (137, "", "", "killed"),
        (0, "hello", "", "stopped before pytest finished"),  # the draft quit early
    ],
)
def test_run_tests_reports_sandbox_failures(monkeypatch, returncode, stdout, stderr, error):
    _fake_run(monkeypatch, returncode=returncode, stdout=stdout, stderr=stderr)
    result = run_tests.invoke({"test_code": DRAFT, "text": SOURCE})
    assert error in result["error"]


def test_run_tests_reports_missing_docker(monkeypatch):
    _fake_run(monkeypatch, raises=FileNotFoundError("docker"))
    result = run_tests.invoke({"test_code": DRAFT, "text": SOURCE})
    assert result == {"error": "Docker is not installed"}


def test_run_tests_kills_the_container_on_timeout(monkeypatch):
    calls = _fake_run(monkeypatch, raises=subprocess.TimeoutExpired("docker", 30))
    result = run_tests.invoke({"test_code": DRAFT, "text": SOURCE})
    assert "longer than" in result["error"]
    assert calls[2][:2] == ["docker", "kill"]


def test_run_tests_refuses_files_outside_the_folder(monkeypatch):
    calls = _fake_run(monkeypatch)
    result = run_tests.invoke({"test_code": DRAFT, "path": ".env"})
    assert "only .py files inside the current folder" in result["error"]
    assert calls == []  # nothing ran


# The tests below start real containers. They are skipped without Docker or the image.
def _docker_ready():
    try:
        inspect = subprocess.run(
            ["docker", "image", "inspect", rt.IMAGE], check=False, capture_output=True, timeout=10
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return inspect.returncode == 0


needs_docker = pytest.mark.skipif(not _docker_ready(), reason="needs Docker and the sandbox image")

LIMITS = """\
import os
import socket
import time

import pytest

from my_module import add


def test_add():
    assert add(1, 2) == 3


def test_not_root():
    assert os.getuid() == 1000


def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=5)


def test_work_is_read_only():
    with pytest.raises(OSError):
        open("/work/x", "w")


def test_tmp_is_writable(tmp_path):
    (tmp_path / "x").write_text("ok")


def test_process_limit():
    pids = []
    try:
        with pytest.raises(BlockingIOError):
            for _ in range(200):
                pid = os.fork()
                if pid == 0:
                    time.sleep(5)
                    os._exit(0)
                pids.append(pid)
    finally:
        for pid in pids:
            os.kill(pid, 9)
"""


@needs_docker
def test_sandbox_enforces_its_limits():
    result = run_tests.invoke({"test_code": LIMITS, "text": SOURCE})
    assert (result.get("passed"), result.get("failed")) == (6, 0), result


@needs_docker
def test_sandbox_runs_a_file_with_its_real_import():
    draft = "from src.samples.sample2 import divide\n\ndef test_divide():\n    assert divide(6, 3) == 2\n"
    result = run_tests.invoke({"test_code": draft, "path": "src/samples/sample2.py"})
    assert result.get("passed") == 1, result


@needs_docker
def test_sandbox_kills_a_draft_over_the_memory_limit():
    draft = "def test_memory():\n    bytearray(b'x' * 600 * 1024 * 1024)\n"
    result = run_tests.invoke({"test_code": draft, "text": SOURCE})
    assert "killed" in result["error"]


@needs_docker
def test_sandbox_stops_a_draft_that_hangs(monkeypatch):
    monkeypatch.setattr(rt, "TIMEOUT", 3)
    result = run_tests.invoke({"test_code": "def test_hang():\n    while True:\n        pass\n", "text": SOURCE})
    assert "longer than 3 seconds" in result["error"]
    left = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "name=pytest-sandbox-"],
        check=False, capture_output=True, text=True,
    )
    assert left.stdout == ""  # the container was killed
