from pathlib import Path

IMAGE = "sandbox-pytest"
# Keep only the last 4000 characters of pytest output, to avoid filling up the logs with long tracebacks
PYTEST = (
    "pytest -q -p no:cacheprovider -o asynciio_default_fixture_loop_scope=function"
    " 2>&1 | tail -c 4000"
)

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
        IMAGE, "bash", "-o", "pipefail", "-c", PYTEST,
    ]


def _write_tests(workdir: str, source: str, test_code: str) -> None:
    """Write the code under test and its test draft into workdir."""
    Path(workdir, "target.py").write_text(source, encoding="utf-8")
    Path(workdir, "test_target.py").write_text(test_code, encoding="utf-8")
