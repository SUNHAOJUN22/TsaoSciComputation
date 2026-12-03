from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from tsao_computation.adapters.base import CommandPlan
from tsao_computation.errors import SecurityError
from tsao_computation.execution import authorize_plan, run_plan
from tsao_computation.execution.resources import (
    ExecutionResourceBroker,
    ExecutionResourceCapacity,
    ExecutionResourceClaim,
)
from tsao_computation.security import process as process_module


@pytest.fixture(autouse=True)
def _posix_signal_constant(monkeypatch: pytest.MonkeyPatch) -> None:
    # Unit-test POSIX behavior on Windows too; native execution stays Linux-only.
    monkeypatch.setattr(process_module.signal, "SIGKILL", 9, raising=False)


@pytest.mark.parametrize("returncode", [0, 7])
def test_completed_process_group_is_terminated_before_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, returncode: int
) -> None:
    events: list[str] = []

    class CompletedProcess:
        pid = 12345

        def __init__(self) -> None:
            self.returncode = returncode

        def communicate(self, *, timeout: float) -> tuple[bytes, bytes]:
            events.append("communicate")
            return b"result", b""

    process = CompletedProcess()
    monkeypatch.setattr(process_module.subprocess, "Popen", lambda *_a, **_k: process)

    def terminate(actual: Any) -> None:
        assert actual is process
        events.append("terminate-group")

    def decode(data: bytes) -> str:
        events.append("decode")
        return data.decode("ascii")

    monkeypatch.setattr(process_module, "_terminate_posix_group", terminate)
    monkeypatch.setattr(
        process_module, "_wait_for_posix_group_exit", lambda *_a: events.append("confirm-exit")
    )
    monkeypatch.setattr(process_module, "_decode_process_output", decode)
    result = process_module._run_posix_group(("fixture",), cwd=tmp_path, timeout=1, environment={})
    assert result.returncode == returncode
    assert events == ["communicate", "terminate-group", "confirm-exit", "decode", "decode"]


@pytest.mark.parametrize("returncode", [0, 7])
def test_completed_process_cleanup_failure_blocks_execution_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, returncode: int
) -> None:
    class CompletedProcess:
        def __init__(self) -> None:
            self.returncode = returncode

        def communicate(self, *, timeout: float) -> tuple[bytes, bytes]:
            return b"result", b""

    monkeypatch.setattr(process_module.subprocess, "Popen", lambda *_a, **_k: CompletedProcess())
    monkeypatch.setattr(
        process_module,
        "_terminate_posix_group",
        lambda *_a: PermissionError("group termination denied"),
    )
    with pytest.raises(SecurityError, match="completed process group"):
        process_module._run_posix_group(("fixture",), cwd=tmp_path, timeout=1, environment={})


def test_output_decode_error_occurs_after_group_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[str] = []

    class CompletedProcess:
        returncode = 0
        pid = 12345

        def communicate(self, *, timeout: float) -> tuple[bytes, bytes]:
            return b"\xff", b""

    monkeypatch.setattr(process_module.subprocess, "Popen", lambda *_a, **_k: CompletedProcess())
    monkeypatch.setattr(
        process_module,
        "_terminate_posix_group",
        lambda *_a: events.append("terminate-group"),
    )
    monkeypatch.setattr(process_module, "_wait_for_posix_group_exit", lambda *_a: None)

    def decode(data: bytes) -> str:
        return data.decode("ascii")

    monkeypatch.setattr(process_module, "_decode_process_output", decode)
    with pytest.raises(UnicodeDecodeError):
        process_module._run_posix_group(("fixture",), cwd=tmp_path, timeout=1, environment={})
    assert events == ["terminate-group"]


@pytest.mark.skipif(sys.platform != "linux", reason="native orphan reaping uses Linux subreaper")
@pytest.mark.parametrize("returncode", [0, 7])
@pytest.mark.parametrize("child_mode", ["sleep", "thread"])
def test_exited_leader_cannot_leave_live_descendant_across_resource_leases(
    tmp_path: Path, returncode: int, child_mode: str
) -> None:
    # An isolated helper owns and reaps every descendant; pytest's process does
    # not become a subreaper or change signal handlers for unrelated tests.
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            str(tmp_path),
            str(returncode),
            child_mode,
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


@pytest.mark.skipif(sys.platform != "linux", reason="native orphan reaping uses Linux subreaper")
def test_timeout_also_confirms_descendant_exit_before_resource_release(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(tmp_path), "-1", "sleep"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    observed = json.loads(result.stdout)
    assert observed["timed_out"] is True
    assert observed["next_lease_admitted"] is True
    assert observed["child_reaped_before_next_lease"] is True
    assert observed["child_exit_signal"] == signal.SIGKILL


def _proc_entry(root: Path, pid: int, states: dict[int, str], *, group: int = 91) -> None:
    entry = root / str(pid)
    entry.mkdir()

    def stat_text(state: str, tid: int) -> str:
        fields = [state, "1", str(group), str(group), *(["0"] * 15), "12345"]
        return f"{tid} (fixture ) with\nspace) {' '.join(fields)}\n"

    (entry / "stat").write_text(stat_text(states.get(pid, "Z"), pid))
    (entry / "task").mkdir()
    for tid, state in states.items():
        task = entry / "task" / str(tid)
        task.mkdir()
        (task / "stat").write_text(stat_text(state, tid))


@pytest.mark.parametrize("state", ["R", "S", "D", "T"])
def test_zombie_leader_does_not_hide_live_or_stopped_threads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    _proc_entry(tmp_path, 10, {10: "Z", 11: state})
    _proc_entry(tmp_path, 20, {20: "S"}, group=92)
    (tmp_path / "self").mkdir()
    (tmp_path / "10/task/non-numeric").mkdir()
    monkeypatch.setattr(process_module, "_PROC_ROOT", tmp_path)
    monkeypatch.setattr(process_module.sys, "platform", "linux")
    monkeypatch.setattr(process_module.os, "killpg", lambda *_a: None, raising=False)
    snapshot = process_module._linux_group_snapshot(91)
    assert snapshot == {(10, 10, 12345): "Z", (10, 11, 12345): state}
    assert process_module._posix_group_has_live_tasks(91) is True


@pytest.mark.parametrize("state", ["Z", "X", "x"])
def test_stably_exited_tasks_do_not_require_an_external_parent_to_reap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    _proc_entry(tmp_path, 10, {10: state})
    monkeypatch.setattr(process_module, "_PROC_ROOT", tmp_path)
    monkeypatch.setattr(process_module.sys, "platform", "linux")
    monkeypatch.setattr(process_module.os, "killpg", lambda *_a: None, raising=False)
    assert process_module._posix_group_has_live_tasks(91) is False


@pytest.mark.parametrize("failure", ["missing-task", "empty-task", "changed-group", "malformed"])
def test_incomplete_task_observation_cannot_prove_termination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    _proc_entry(tmp_path, 10, {10: "Z"})
    task_stat = tmp_path / "10/task/10/stat"
    if failure in {"missing-task", "empty-task"}:
        task_stat.unlink()
        if failure == "empty-task":
            task_stat.parent.rmdir()
    elif failure == "changed-group":
        task_stat.write_text(task_stat.read_text().replace("Z 1 91 91", "Z 1 92 92"))
    else:
        task_stat.write_text("not a proc stat record")
    monkeypatch.setattr(process_module, "_PROC_ROOT", tmp_path)
    monkeypatch.setattr(process_module.sys, "platform", "linux")
    monkeypatch.setattr(process_module.os, "killpg", lambda *_a: None, raising=False)
    monkeypatch.setattr(process_module, "_PROCESS_CLEANUP_TIMEOUT_SECONDS", 0)
    with pytest.raises(SecurityError, match="live or unobservable"):
        process_module._wait_for_posix_group_exit(91)


@pytest.mark.parametrize("replacement", ["new-task", "reused-id", "new-live-task", "empty"])
def test_terminal_observation_rejects_new_or_unobserved_identities(
    monkeypatch: pytest.MonkeyPatch, replacement: str
) -> None:
    first = {(10, 10, 12): "Z"}
    second = {
        "new-task": {(10, 10, 12): "Z", (10, 11, 12): "Z"},
        "reused-id": {(10, 10, 13): "Z"},
        "new-live-task": {(10, 10, 12): "S"},
        "empty": {},
    }[replacement]
    snapshots = iter((first, second))
    monkeypatch.setattr(process_module.sys, "platform", "linux")
    monkeypatch.setattr(process_module.os, "killpg", lambda *_a: None, raising=False)
    monkeypatch.setattr(process_module, "_linux_group_snapshot", lambda *_a: next(snapshots))
    assert process_module._posix_group_has_live_tasks(91) is True


def test_still_present_group_with_empty_snapshot_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(process_module.sys, "platform", "linux")
    monkeypatch.setattr(process_module.os, "killpg", lambda *_a: None, raising=False)
    monkeypatch.setattr(process_module, "_linux_group_snapshot", lambda *_a: {})
    monkeypatch.setattr(process_module, "_PROCESS_CLEANUP_TIMEOUT_SECONDS", 0)
    with pytest.raises(SecurityError, match="live or unobservable"):
        process_module._wait_for_posix_group_exit(91)


@pytest.mark.parametrize("initial", ["live", "unreadable"])
def test_cleanup_waits_for_observed_exit_and_retries_transient_errors(
    monkeypatch: pytest.MonkeyPatch, initial: str
) -> None:
    observations = iter((True if initial == "live" else PermissionError("unreadable"), False))
    signals: list[tuple[int, int]] = []

    def observe(_group: int) -> bool:
        observation = next(observations)
        if isinstance(observation, Exception):
            raise observation
        return observation

    monkeypatch.setattr(process_module, "_posix_group_has_live_tasks", observe)
    monkeypatch.setattr(process_module.time, "sleep", lambda *_a: None)
    monkeypatch.setattr(process_module.os, "killpg", lambda *a: signals.append(a), raising=False)
    process_module._wait_for_posix_group_exit(91)
    assert signals == ([(91, signal.SIGKILL)] if initial == "live" else [])


def test_other_posix_platform_waits_for_group_disappearance_without_procfs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signals: list[int] = []

    def killpg(_group: int, sig: int) -> None:
        signals.append(sig)
        if len(signals) > 2:
            raise ProcessLookupError("group gone")

    def unexpected_scan(_group: int) -> None:
        pytest.fail("non-Linux platform must not use procfs semantics")

    monkeypatch.setattr(process_module.sys, "platform", "darwin")
    monkeypatch.setattr(process_module.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_module, "_linux_group_snapshot", unexpected_scan)
    monkeypatch.setattr(process_module.time, "sleep", lambda *_a: None)
    process_module._wait_for_posix_group_exit(91)
    assert signals == [0, signal.SIGKILL, 0]


def _native_completion_probe(root: Path, returncode: int, child_mode: str) -> None:
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "cannot enable child subreaper")
    child_pid: int | None = None
    reaped = False
    observation: dict[str, object] = {}
    child_program = (
        "from pathlib import Path; import os,signal,time; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    )
    # File creation alone is not a readiness barrier: a reader can observe the
    # empty file between open() and write(). Publish complete PID bytes at once.
    publish_pid = (
        "Path('child.pid.tmp').write_text(str(os.getpid())); "
        "Path('child.pid.tmp').replace('child.pid'); "
    )
    if child_mode == "thread":
        child_program += (
            "import ctypes,threading; "
            "threading.Thread(target=lambda: time.sleep(30),daemon=True).start(); "
            + publish_pid
            + "ctypes.CDLL(None).pthread_exit(None)"
        )
    else:
        child_program += publish_pid + "time.sleep(30)"
    leader_program = (
        "import subprocess,sys,time; from pathlib import Path; "
        f"subprocess.Popen([sys.executable,'-c',{child_program!r}], "
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
        "deadline=time.monotonic()+5\n"
        "child_pid=''\n"
        "while not child_pid.isdecimal() or int(child_pid)<=0:\n"
        " try: child_pid=Path('child.pid').read_text()\n"
        " except FileNotFoundError: child_pid=''\n"
        " if child_pid.isdecimal() and int(child_pid)>0: break\n"
        " if time.monotonic()>deadline: raise RuntimeError('child startup timed out')\n"
        " time.sleep(.001)\n"
    )
    if child_mode == "thread":
        leader_program += (
            "while Path('/proc/'+child_pid+'/stat').read_bytes().rsplit(b')',1)[1].split()[0]!=b'Z':\n"
            " if time.monotonic()>deadline: raise RuntimeError('leader did not exit')\n"
            " time.sleep(.001)\n"
        )
    leader_program += "time.sleep(30)" if returncode == -1 else f"raise SystemExit({returncode})"
    plan = CommandPlan(
        (sys.executable, "-c", leader_program), root, {}, "local process-lifetime fixture only"
    )
    authorization = authorize_plan(
        plan,
        authorized_by="local-test",
        purpose="process lifecycle regression",
        explicit_authorization=True,
    )
    broker = ExecutionResourceBroker(ExecutionResourceCapacity(cpu_cores=1))
    claim = ExecutionResourceClaim(cpu_cores=1)
    try:
        with broker.lease(claim):
            try:
                record = run_plan(plan, authorization=authorization, timeout=1)
            except subprocess.TimeoutExpired:
                if returncode != -1:
                    raise
                observation["timed_out"] = True
            else:
                observation["returncode"] = record.returncode
        child_pid = int((root / "child.pid").read_text())
        observed_pid, status = os.waitpid(child_pid, os.WNOHANG)
        reaped = observed_pid == child_pid
        observation["child_reaped_before_next_lease"] = reaped
        observation["child_exit_signal"] = os.WTERMSIG(status) if reaped else None
        with broker.lease(claim):
            observation["next_lease_admitted"] = True
    finally:
        if child_pid is None and (root / "child.pid").exists():
            child_pid = int((root / "child.pid").read_text())
        if child_pid is not None and not reaped:
            with suppress(ProcessLookupError):
                os.kill(child_pid, signal.SIGKILL)
            os.waitpid(child_pid, 0)
    print(json.dumps(observation))


if __name__ == "__main__":
    _native_completion_probe(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
