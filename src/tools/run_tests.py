import contextlib
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

from langchain.tools import tool

from src.tools.read_source import load_source

IMAGE = "sandbox-pytest"
TEST_FILE = "test_draft.py"
# Keep only the last 4000 characters of pytest output, to avoid filling up the logs with long tracebacks
PYTEST = (
    "pytest -q -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function"
    f" {TEST_FILE} 2>&1 | tail -c 4000"
)
TIMEOUT = 30    # seconds
SUMMARY = re.compile(r" in \d+\.\d+s")                  # find the summaries of the test results, e.g. " in 0.12s"
COUNT = re.compile(r"(\d+) (passed|failed|error)")      # count how many tests passed, failed, or errored

def _docker_command(workdir: str, name: str) -> list[str]:
    """Build the docker command that runs pytest on the files in the workdir"""
    return [
        "docker", "run", "--rm", "--name", name,
        "--pull", "never",                                      # not pull the image from Docker Hub, use the local one
        "--network", "none",                                    # no internet or local network access
        "--memory", "256m", "--memory-swap", "256m",            # limit memory usage to 256MB, no swap
        "--cpus", "1",                                          # limit CPU usage to 1 core
        "--pids-limit", "64",                                   # at most 64 processes/threads              
        "--read-only", "--tmpfs", "/tmp",                       # container's own filesystem is read-only, /tmp is writable
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",     # drop all capabilities, no new privileges
        "-v", f"{workdir}:/work:ro",                            # show the temporary workdir in the container at /work, read-only
        "--log-driver", "none",
        IMAGE, "bash", "-o", "pipefail", "-c", PYTEST,          # pipefail keeps pytest's exit code
    ]


def _write_tests(workdir: str, source: str, test_code: str, module: str) -> None:
    """Write the code under test and its test draft into workdir."""
    file = Path(workdir, module)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(source, encoding="utf-8")
    Path(workdir, TEST_FILE).write_text(test_code, encoding="utf-8")


def _sandbox_error(result: subprocess.CompletedProcess) -> str | None:
    """Say why pytest has no usable result, or None if it does."""
    if result.returncode == 137:
        return "The tests were killed, probably for using more than 256 MB of memory"
    # A stopped Docker daemon also exits with 1, like failing tests, but prints nothing on stdout
    if result.returncode not in (0, 1, 2, 5) or not result.stdout.strip():
        reason = (result.stderr or result.stdout).strip()[-500:] or "no pytest output"
        return f"Sandbox failed (exit {result.returncode}): {reason}"
    return None


def _parse_result(result: subprocess.CompletedProcess) -> dict:
    """Turn a finished pytest run into its exit code, counts and output."""
    output = result.stdout.strip()
    last_line = output.splitlines()[-1]
    if not SUMMARY.search(last_line):   # confirm that pytest finished
        return {"error": f"The tests stopped before pytest finished: {output[-500:]}"}
    counts = {word: int(number) for number, word in COUNT.findall(last_line)}
    return {
        "exit_code": result.returncode,
        "passed": counts.get("passed", 0),
        "failed": counts.get("failed", 0),
        "errors": counts.get("error", 0),
        "output": output,
    }


def run_sandboxed(source: str, test_code: str, module: str = "my_module.py") -> dict:
    """Run the test draft against the code under test. Returns the count and output, or {"error": ...}"""
    # Use a unique name for the container each run, so that we can kill it if it times out
    name = f"pytest-sandbox-{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory() as workdir:
        _write_tests(workdir, source, test_code, module)        # write source and test code to workdir
        try:
            result = subprocess.run(
                _docker_command(workdir=workdir, name=name),
                check=False, capture_output=True,
                encoding="utf-8", errors="replace",timeout=TIMEOUT
            )
        except FileNotFoundError:
            return {"error": "Docker is not installed"}
        except subprocess.TimeoutExpired:
            # The timeout only stops the docker CLI, so kill the container too
            with contextlib.suppress(subprocess.TimeoutExpired):
                subprocess.run(
                    ["docker", "kill", name], check=False, capture_output=True, timeout=10
                )
            return {"error": f"The tests took longer than {TIMEOUT} seconds"}
    
    error = _sandbox_error(result)
    return {"error": error} if error else _parse_result(result)


@tool
def run_tests(test_code: str, text: str | None = None, path: str | None = None) -> dict:
    """Run a pytest draft against the code under test in an isolated sandbox.
    
    A file keeps its own path, so import from its real module. Pasted code is saved as
    my_module.py, so import from my_module for pasted.
    
    Args:
        test_code (str): The complete pytest draft to run, including imports and test functions, without a Markdown fence.
        text (str | None, optional): The code under test, as exactly as given to read_input.
        path (str | None, optional): The path to the code under test, as given to read_input.
        
    Returns:
        dict: exit_code (0 all passed, 1 some failed, 2 could not be collected, 5 no tests
        found), the passed, failed and errors counts, and the pytest output. If the tests
        could not be run, an error dictionary instead.
    """
    try:
        source = load_source(text, path)
        module = "my_module.py"  # the code under test is saved as this file in the sandbox
        if text is None:
            module = str(Path(path).resolve().relative_to(Path.cwd().resolve()))
        return run_sandboxed(source=source, test_code=test_code, module=module)
    except ValueError as e:
        return {"error": str(e)}
