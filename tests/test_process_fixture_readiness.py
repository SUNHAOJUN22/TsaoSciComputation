from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest
import test_process_completion_containment as completion_probe

from tsao_computation.adapters.base import CommandPlan


@pytest.mark.skipif(sys.platform != "linux", reason="native orphan reaping uses Linux subreaper")
@pytest.mark.parametrize("returncode", [0, 7])
@pytest.mark.parametrize("incomplete_marker", ["", "\n"], ids=["empty", "whitespace"])
def test_native_fixture_waits_for_complete_pid_before_inspecting_procfs(
    tmp_path: Path, returncode: int, incomplete_marker: str
) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            str(tmp_path),
            str(returncode),
            incomplete_marker,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    observed = json.loads(result.stdout)
    assert observed["returncode"] == returncode
    assert observed["next_lease_admitted"] is True
    assert observed["child_reaped_before_next_lease"] is True
    assert observed["child_exit_signal"] == signal.SIGKILL


def _probe_with_incomplete_first_read(root: Path, returncode: int, marker: str) -> None:
    # Inject the transient observation before authorization, in the isolated
    # leader fixture only. The real command runner, timeout and cleanup gates
    # execute unchanged; the complete PID stays on disk for descendant reaping.
    def plan_with_marker_race(
        argv: tuple[str, ...], cwd: Path, environment: dict[str, str], description: str
    ) -> CommandPlan:
        prefix = (
            "from pathlib import Path\n"
            "_original_read_text = Path.read_text\n"
            "_incomplete_marker_pending = True\n"
            "def _read_text_during_publication(path, *args, **kwargs):\n"
            " global _incomplete_marker_pending\n"
            " if path.name == 'child.pid' and _incomplete_marker_pending:\n"
            "  _incomplete_marker_pending = False\n"
            f"  return {marker!r}\n"
            " return _original_read_text(path, *args, **kwargs)\n"
            "Path.read_text = _read_text_during_publication\n"
        )
        return CommandPlan((argv[0], argv[1], prefix + argv[2]), cwd, environment, description)

    completion_probe.CommandPlan = plan_with_marker_race  # type: ignore[assignment]
    completion_probe._native_completion_probe(root, returncode, "thread")


if __name__ == "__main__":
    _probe_with_incomplete_first_read(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
