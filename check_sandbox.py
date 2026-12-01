import subprocess
import tempfile
from pathlib import Path

from src.tools.run_tests import _docker_command

TESTS = """
import os, socket
import pytest
from target import add

def test_add():
    assert add(1, 2) == 3
    
def test_not_root():
    assert os.getuid() == 1000
    
def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=5)
        
def test_is_work_only():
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
                    import time
                    time.sleep(5)
                    os._exit(0)
                pids.append(pid)
    finally:
        for pid in pids:
            os.kill(pid, 9)
"""

with tempfile.TemporaryDirectory() as workdir:
    Path(workdir, "target.py").write_text("def add(a, b):\n    return a + b\n")
    Path(workdir, "test_target.py").write_text(TESTS)
    subprocess.run(_docker_command(workdir, "sandbox-check"), check=False, timeout=60)
    
with tempfile.TemporaryDirectory() as workdir:
    Path(workdir, "test_target.py").write_text(
        "def test_memory():\n    bytearray(b'x' * 600 * 1024 * 1024)\n"
    )
    result = subprocess.run(_docker_command(workdir, "sandbox-check"), check=False, timeout=60)
    print("memory test exit code:", result.returncode)
