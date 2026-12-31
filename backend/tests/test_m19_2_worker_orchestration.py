"""
RideFlow — Milestone 19.2: Background Notification Worker Orchestration & Reliability Tests
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
import yaml

import pytest

from app.modules.notifications.email_worker import (
    EmailDeliveryWorker,
    EmailWorkerReport,
    _run_email_worker_cli,
    email_worker_cli_main,
)
from app.modules.notifications.outbox_relay import (
    NotificationOutboxRelay,
    OutboxRelayReport,
    _run_relay_cli,
    relay_cli_main,
)
from app.modules.notifications.retention_worker import (
    NotificationRetentionWorker,
    RetentionPurgeReport,
    _run_retention_cli,
    retention_cli_main,
)
from app.modules.notifications.worker_runtime import (
    compute_worker_error_backoff,
    run_worker_loop,
    touch_heartbeat,
)


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_compose_orchestrates_notification_workers_and_healthchecks() -> None:
    compose_data = yaml.safe_load((REPO_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    services = compose_data["services"]

    for svc_name, module_name, needs_redis in (
        ("outbox_relay", "app.modules.notifications.outbox_relay", True),
        ("email_worker", "app.modules.notifications.email_worker", False),
        ("retention_worker", "app.modules.notifications.retention_worker", False),
        ("staging_outbox_relay", "app.modules.notifications.outbox_relay", True),
        ("staging_email_worker", "app.modules.notifications.email_worker", False),
        ("staging_retention_worker", "app.modules.notifications.retention_worker", False),
    ):
        svc = services[svc_name]
        assert svc["restart"] == "unless-stopped"
        cmd = svc["command"]
        assert module_name in cmd
        assert "--loop" in cmd
        assert svc["environment"]["WORKER_HEARTBEAT_FILE"] == "/tmp/worker_heartbeat"
        assert "healthcheck" in svc
        assert svc["depends_on"]["postgres"]["condition"] == "service_healthy"
        if needs_redis:
            assert svc["depends_on"]["redis"]["condition"] == "service_healthy"

    assert services["staging_outbox_relay"]["environment"]["APP_ENV"] == "staging"
    assert services["staging_email_worker"]["environment"]["APP_ENV"] == "staging"
    assert services["staging_retention_worker"]["environment"]["APP_ENV"] == "staging"


def test_compute_worker_error_backoff_is_bounded() -> None:
    assert compute_worker_error_backoff(1.0, 1) == 1.0
    assert compute_worker_error_backoff(1.0, 2) == 2.0
    assert compute_worker_error_backoff(1.0, 3) == 4.0
    assert compute_worker_error_backoff(1.0, 10, max_backoff=15.0) == 15.0
    assert compute_worker_error_backoff(0.1, 1) == 0.5


@pytest.mark.asyncio
async def test_run_worker_loop_recovers_from_transient_error_and_updates_heartbeat(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    heartbeat = tmp_path / "worker.hb"
    stop_event = asyncio.Event()
    calls = 0

    async def _run_once() -> SimpleNamespace:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient db error")
        stop_event.set()
        return SimpleNamespace(ok=True, iteration=calls)

    rc = await run_worker_loop(
        worker_name="TestWorker",
        run_once_fn=_run_once,
        format_report_fn=lambda r: {"ok": r.ok, "iteration": r.iteration},
        once=False,
        poll_interval=0.05,
        stop_event=stop_event,
        heartbeat_file=str(heartbeat),
    )

    assert rc == 0
    assert calls == 2
    assert heartbeat.exists()
    out = capsys.readouterr().out.strip()
    assert '"ok": true' in out
    assert '"iteration": 2' in out


@pytest.mark.asyncio
async def test_run_worker_loop_propagates_error_in_once_mode(tmp_path: Path) -> None:
    stop_event = asyncio.Event()

    async def _run_once() -> None:
        raise ValueError("fatal once error")

    with pytest.raises(ValueError, match="fatal once error"):
        await run_worker_loop(
            worker_name="TestWorkerOnce",
            run_once_fn=_run_once,
            format_report_fn=lambda r: {},
            once=True,
            poll_interval=0.05,
            stop_event=stop_event,
            heartbeat_file=str(tmp_path / "once.hb"),
        )


@pytest.mark.asyncio
async def test_run_worker_loop_wakes_immediately_on_stop_during_backoff() -> None:
    stop_event = asyncio.Event()

    async def _run_once() -> None:
        asyncio.get_running_loop().call_later(0.05, stop_event.set)
        raise RuntimeError("transient error")

    rc = await asyncio.wait_for(
        run_worker_loop(
            worker_name="BackoffStopWorker",
            run_once_fn=_run_once,
            format_report_fn=lambda r: {},
            once=False,
            poll_interval=30.0,
            stop_event=stop_event,
        ),
        timeout=1.0,
    )
    assert rc == 0


def test_touch_heartbeat_ignores_unwritable_path(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", _raise_write)
    touch_heartbeat("/tmp/nonexistent-test-heartbeat")


@pytest.mark.asyncio
async def test_outbox_relay_cli_loop_cleanup_on_init_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed = {"redis": 0, "db": 0}

    async def _fail_init_redis() -> None:
        raise ConnectionError("redis unreachable")

    async def _close_redis() -> None:
        closed["redis"] += 1

    async def _close_db() -> None:
        closed["db"] += 1

    monkeypatch.setattr("app.modules.notifications.outbox_relay.register_all_models", lambda: None)
    monkeypatch.setattr("app.modules.notifications.outbox_relay.init_redis", _fail_init_redis)
    monkeypatch.setattr("app.modules.notifications.outbox_relay.close_redis", _close_redis)
    monkeypatch.setattr("app.modules.notifications.outbox_relay.close_db_connection", _close_db)

    with pytest.raises(ConnectionError, match="redis unreachable"):
        await _run_relay_cli(once=True, batch_size=10, poll_interval=0.1, dry_run=True)

    assert closed == {"redis": 1, "db": 1}


@pytest.mark.asyncio
async def test_cli_entrypoints_accept_loop_flag_and_run_once_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def _noop_async() -> None:
        return None

    async def _relay_run_once(self, **_kwargs: object) -> OutboxRelayReport:
        return OutboxRelayReport(dry_run=True)

    async def _email_run_once(self, **_kwargs: object) -> EmailWorkerReport:
        return EmailWorkerReport(dry_run=True)

    async def _retention_run_once(self, **_kwargs: object) -> RetentionPurgeReport:
        return RetentionPurgeReport(dry_run=True)

    monkeypatch.setattr("app.modules.notifications.outbox_relay.register_all_models", lambda: None)
    monkeypatch.setattr("app.modules.notifications.outbox_relay.init_redis", _noop_async)
    monkeypatch.setattr("app.modules.notifications.outbox_relay.close_redis", _noop_async)
    monkeypatch.setattr("app.modules.notifications.outbox_relay.close_db_connection", _noop_async)
    monkeypatch.setattr(NotificationOutboxRelay, "run_once", _relay_run_once)

    monkeypatch.setattr("app.modules.notifications.email_worker.register_all_models", lambda: None)
    monkeypatch.setattr("app.modules.notifications.email_worker.close_db_connection", _noop_async)
    monkeypatch.setattr(EmailDeliveryWorker, "run_once", _email_run_once)

    monkeypatch.setattr("app.modules.notifications.retention_worker.register_all_models", lambda: None)
    monkeypatch.setattr("app.modules.notifications.retention_worker.close_db_connection", _noop_async)
    monkeypatch.setattr(NotificationRetentionWorker, "run_once", _retention_run_once)

    assert await _run_relay_cli(once=True, batch_size=5, poll_interval=0.1, dry_run=True) == 0
    assert await _run_email_worker_cli(once=True, batch_size=5, poll_interval=0.1, dry_run=True) == 0
    assert await _run_retention_cli(once=True, batch_size=5, poll_interval=0.1, dry_run=True) == 0

    output = capsys.readouterr().out
    assert '"eligible_found": 0' in output
    assert '"attempts_purged": 0' in output


def test_cli_argparsers_accept_loop_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []

    def _fake_asyncio_run(coro):
        coro.close()
        called.append("ran")
        return 0

    monkeypatch.setattr("app.modules.notifications.outbox_relay.asyncio.run", _fake_asyncio_run)
    monkeypatch.setattr("app.modules.notifications.email_worker.asyncio.run", _fake_asyncio_run)
    monkeypatch.setattr("app.modules.notifications.retention_worker.asyncio.run", _fake_asyncio_run)

    assert relay_cli_main(["--loop", "--poll-interval", "1.0"]) == 0
    assert email_worker_cli_main(["--loop", "--poll-interval", "2.0"]) == 0
    assert retention_cli_main(["--loop", "--poll-interval", "60.0"]) == 0
    assert len(called) == 3
