from __future__ import annotations

import io
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from tsao_computation.adapters.base import CommandPlan
from tsao_computation.errors import ProcessContainmentError, SecurityError
from tsao_computation.execution import authorize_plan
from tsao_computation.execution import batch as batch_module
from tsao_computation.execution.resources import (
    ExecutionResourceBroker,
    ExecutionResourceCapacity,
    ExecutionResourceClaim,
)
from tsao_computation.security import process as process_module


@pytest.fixture
def containment_failure(monkeypatch: pytest.MonkeyPatch) -> ProcessContainmentError:
    # Obtain the runner's actual error category without starting or signalling
    # any process. The group remains live beyond the cleanup deadline.
    monkeypatch.setattr(process_module, "_posix_group_has_live_tasks", lambda _group: True)
    monkeypatch.setattr(process_module.os, "killpg", lambda *_args: None, raising=False)
    monkeypatch.setattr(process_module.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(process_module, "_PROCESS_CLEANUP_TIMEOUT_SECONDS", 0)
    with pytest.raises(ProcessContainmentError, match="live or unobservable") as captured:
        process_module._wait_for_posix_group_exit(91)
    return captured.value


@pytest.mark.parametrize("failed_snapshot", [1, 2])
def test_procfs_esrch_does_not_prove_process_group_disappearance(
    monkeypatch: pytest.MonkeyPatch, failed_snapshot: int
) -> None:
    probes: list[tuple[int, int]] = []
    observations = 0

    def snapshot(_group: int) -> dict[tuple[int, int, int], str]:
        nonlocal observations
        observations += 1
        if observations == failed_snapshot:
            raise ProcessLookupError("task disappeared while reading procfs")
        return {(10, 10, 100): "Z"}

    monkeypatch.setattr(process_module.sys, "platform", "linux")
    monkeypatch.setattr(
        process_module.os, "killpg", lambda *args: probes.append(args), raising=False
    )
    monkeypatch.setattr(process_module, "_linux_group_snapshot", snapshot)
    monkeypatch.setattr(process_module, "_PROCESS_CLEANUP_TIMEOUT_SECONDS", 0)
    with pytest.raises(ProcessContainmentError, match="live or unobservable") as captured:
        process_module._wait_for_posix_group_exit(91)
    assert isinstance(captured.value.__cause__, ProcessLookupError)
    assert probes == [(91, 0)]


@pytest.mark.parametrize("signal_at_exit", [0, 9])
def test_direct_killpg_esrch_can_confirm_group_disappearance(
    monkeypatch: pytest.MonkeyPatch, signal_at_exit: int
) -> None:
    probes: list[int] = []

    def killpg(_group: int, sig: int) -> None:
        probes.append(sig)
        if sig == signal_at_exit:
            raise ProcessLookupError("process group no longer exists")

    monkeypatch.setattr(process_module.sys, "platform", "darwin")
    monkeypatch.setattr(process_module.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    process_module._wait_for_posix_group_exit(91)
    assert probes == ([0] if signal_at_exit == 0 else [0, 9])


@pytest.mark.parametrize("explicit_capacity", [False, True])
def test_batch_does_not_start_queued_command_after_unconfirmed_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    containment_failure: ProcessContainmentError,
    explicit_capacity: bool,
) -> None:
    plans = [
        CommandPlan((sys.executable, "-c", "pass", str(index)), tmp_path, {}, "fixture")
        for index in range(3)
    ]
    started: list[str] = []

    def run(plan: CommandPlan, **_kwargs: Any) -> object:
        started.append(plan.argv[-1])
        if plan is plans[0]:
            raise containment_failure
        return object()

    monkeypatch.setattr(batch_module, "run_plan", run)
    with pytest.raises(ProcessContainmentError) as captured:
        batch_module.run_plan_batch(
            plans,
            authorizations=[object() for _ in plans],  # type: ignore[list-item]
            max_workers=1,
            resource_capacity=ExecutionResourceCapacity(1) if explicit_capacity else None,
            resource_claims=[ExecutionResourceClaim() for _ in plans]
            if explicit_capacity
            else None,
        )
    assert captured.value is containment_failure
    assert started == ["0"]


def test_broker_rejects_waiters_without_returning_uncertain_resources(
    monkeypatch: pytest.MonkeyPatch, containment_failure: ProcessContainmentError
) -> None:
    broker = ExecutionResourceBroker(
        ExecutionResourceCapacity(2, gpu_devices=(0,), license_tokens=(("solver", 2),))
    )
    claim = ExecutionResourceClaim(2, gpu_devices=(0,), license_tokens=(("solver", 2),))
    waiting = [threading.Event() for _ in range(3)]
    started: list[int] = []
    errors: list[Exception] = []
    original_available = broker._available

    def available(candidate: ExecutionResourceClaim) -> bool:
        name = threading.current_thread().name
        if name.startswith("containment-waiter-"):
            waiting[int(name.rsplit("-", 1)[1])].set()
        return original_available(candidate)

    def attempt(index: int) -> None:
        try:
            with broker.lease(claim):
                started.append(index)
        except Exception as error:
            errors.append(error)

    monkeypatch.setattr(broker, "_available", available)
    threads = [
        threading.Thread(
            target=attempt, args=(index,), name=f"containment-waiter-{index}", daemon=True
        )
        for index in range(3)
    ]
    with pytest.raises(ProcessContainmentError) as captured, broker.lease(claim):
        for thread in threads:
            thread.start()
        assert all(event.wait(timeout=2) for event in waiting)
        raise containment_failure
    assert captured.value is containment_failure
    for thread in threads:
        thread.join(timeout=2)
    assert not any(thread.is_alive() for thread in threads), "poisoned broker left blocked waiters"
    assert started == []
    assert len(errors) == len(threads)
    assert all(isinstance(error, ProcessContainmentError) for error in errors)
    assert all(error.__cause__ is containment_failure for error in errors)
    assert broker._available_cpu == 0
    assert broker._available_gpus == set()
    assert broker._available_licenses == {"solver": 0}
    with pytest.raises(ProcessContainmentError, match="admission stopped"), broker.lease(claim):
        pytest.fail("poisoned broker admitted a new lease")


def test_healthy_sibling_release_does_not_clear_containment_failure(
    containment_failure: ProcessContainmentError,
) -> None:
    broker = ExecutionResourceBroker(ExecutionResourceCapacity(2))
    claim = ExecutionResourceClaim()
    with broker.lease(claim), pytest.raises(ProcessContainmentError), broker.lease(claim):
        raise containment_failure
    assert broker._available_cpu == 1
    with pytest.raises(ProcessContainmentError, match="admission stopped"), broker.lease(claim):
        pytest.fail("healthy sibling cleared containment failure")


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("ordinary caller error"),
        PermissionError("launch refused before any process started"),
        SecurityError("authorization rejected before launch"),
        subprocess.TimeoutExpired(("fixture",), 1),
    ],
)
def test_ordinary_failure_and_confirmed_timeout_release_resources(error: Exception) -> None:
    broker = ExecutionResourceBroker(
        ExecutionResourceCapacity(2, gpu_devices=(0,), license_tokens=(("solver", 2),))
    )
    claim = ExecutionResourceClaim(2, gpu_devices=(0,), license_tokens=(("solver", 2),))
    with pytest.raises(type(error)) as captured, broker.lease(claim):
        raise error
    assert captured.value is error
    with broker.lease(claim):
        assert broker._available_cpu == 0
        assert broker._available_gpus == set()
        assert broker._available_licenses == {"solver": 0}
    assert broker._available_cpu == 2


@pytest.mark.parametrize("stage", ["communicate", "kill", "close", "wait"])
def test_cleanup_os_errors_are_containment_failures_not_launch_failures(stage: str) -> None:
    class FailingStream(io.BytesIO):
        def close(self) -> None:
            if stage == "close":
                raise PermissionError("cleanup close denied")
            super().close()

    class Process:
        stdout = FailingStream()
        stderr = io.BytesIO()

        def communicate(self, *, timeout: float) -> tuple[bytes, bytes]:
            if stage == "communicate":
                raise PermissionError("cleanup communicate denied")
            raise subprocess.TimeoutExpired(("fixture",), timeout)

        def kill(self) -> None:
            if stage == "kill":
                raise PermissionError("cleanup kill denied")

        def wait(self, *, timeout: float) -> int:
            if stage == "wait":
                raise PermissionError("cleanup wait denied")
            return 0

    process = Process()
    try:
        with pytest.raises(ProcessContainmentError) as captured:
            process_module._finish_terminated_process(process)  # type: ignore[arg-type]
        assert isinstance(captured.value.__cause__, PermissionError)
    finally:
        io.BytesIO.close(process.stdout)
        process.stderr.close()


def test_internal_batch_admission_does_not_assert_explicit_resource_binding(tmp_path: Path) -> None:
    plan = CommandPlan(
        (sys.executable, "-c", "print('local fixture')"),
        tmp_path,
        {"CUDA_VISIBLE_DEVICES": "3"},
        "no GPU is used; test compatibility of a batch with no explicit claims",
    )
    authorization = authorize_plan(
        plan,
        authorized_by="pytest",
        purpose="internal admission must not assert physical resource claims",
        explicit_authorization=True,
    )
    result = batch_module.run_plan_batch([plan], authorizations=[authorization], timeout=5)
    assert result.completed is True
    assert result.record_indices == (0,)
    assert result.resource_capacity_sha256 is None
    assert result.resource_claim_sha256s == ()
