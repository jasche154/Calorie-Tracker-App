import importlib.util
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import evidence_scheduler as scheduler
import evidence_store
from models import RefreshRun

NOW = datetime.fromisoformat("2026-12-11T09:00:00")  # naive UTC, as the database stores it


def add_run(db, *, started_ago: timedelta, status: str, took=timedelta(minutes=2)) -> None:
    started = NOW - started_ago
    finished = None if status == evidence_store.RUN_RUNNING else started + took
    db.add(RefreshRun(started_at=started, finished_at=finished, status=status, topics={}, errors=[]))
    db.commit()


class FakeRefresh:
    """Stands in for evidence_store.refresh_library."""

    def __init__(self, status=evidence_store.RUN_OK, error=None):
        self.status, self.error = status, error
        self.calls = 0

    def __call__(self, db) -> RefreshRun:
        self.calls += 1
        if self.error:
            raise self.error
        topics = {"fibre": {"found": 3, "accepted": 2, "rejected": 1}} if self.status != evidence_store.RUN_FAILED else {}
        run = RefreshRun(started_at=NOW, finished_at=NOW, status=self.status, topics=topics, errors=[], retracted=1)
        db.add(run)
        db.commit()
        return run


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setenv(scheduler.SWITCH, "on")


def run_if_due(session_factory, refresh):
    return scheduler.run_if_due(session_factory=session_factory, refresh=refresh, now=lambda: NOW)


# --- is a refresh due? -------------------------------------------------------------------------------
@pytest.mark.parametrize("runs, due", [
    ([], True),
    ([(timedelta(days=6), "ok")], False),
    ([(timedelta(days=6), "partial")], False),
    ([(timedelta(days=8), "ok")], True),
    ([(timedelta(days=30), "ok"), (timedelta(days=8), "partial")], True),
    # No network: tried an hour ago, so wait; tried seven hours ago, so try again.
    ([(timedelta(hours=1), "failed")], False),
    ([(timedelta(hours=7), "failed")], True),
    ([(timedelta(days=8), "ok"), (timedelta(hours=1), "failed")], False),
    # Another process started one that has not finished (or died halfway).
    ([(timedelta(hours=1), "running")], False),
    ([(timedelta(hours=7), "running")], True),
])
def test_a_refresh_is_due_a_week_after_the_last_success_and_not_right_after_an_attempt(session_factory, runs, due):
    with session_factory() as db:
        for started_ago, status in runs:
            add_run(db, started_ago=started_ago, status=status)
        assert scheduler.is_due(db, NOW) is due


# --- run_if_due --------------------------------------------------------------------------------------
def test_tests_run_with_the_refresh_switched_off():
    assert not scheduler.is_enabled()


@pytest.mark.parametrize("value", ["off", "OFF", " 0 ", "false", "no"])
def test_switched_off_means_nothing_runs(session_factory, monkeypatch, value):
    monkeypatch.setenv(scheduler.SWITCH, value)
    refresh = FakeRefresh()
    assert run_if_due(session_factory, refresh) == scheduler.OFF
    assert refresh.calls == 0


def test_it_is_on_unless_switched_off(monkeypatch):
    monkeypatch.delenv(scheduler.SWITCH)
    assert scheduler.is_enabled()


def test_a_due_refresh_runs_once_with_its_own_session(session_factory, switched_on, caplog):
    refresh = FakeRefresh()
    with caplog.at_level("INFO", logger="evidence_scheduler"):
        assert run_if_due(session_factory, refresh) == scheduler.REFRESHED
    assert "2 papers added, 1 marked retracted" in caplog.text
    # The run it just recorded means the next check has nothing to do.
    assert run_if_due(session_factory, refresh) == scheduler.NOT_DUE
    assert refresh.calls == 1


def test_nothing_runs_while_another_refresh_is_running(session_factory, switched_on):
    refresh = FakeRefresh()
    with scheduler._one_at_a_time:
        assert run_if_due(session_factory, refresh) == scheduler.ALREADY_RUNNING
    assert refresh.calls == 0
    assert run_if_due(session_factory, refresh) == scheduler.REFRESHED  # the lock was given back


def test_two_callers_at_the_same_moment_start_one_refresh(session_factory, switched_on):
    outcomes = []

    def refresh_that_is_called_again_midway(db):
        outcomes.append(run_if_due(session_factory, FakeRefresh()))
        return FakeRefresh()(db)

    outcomes.append(run_if_due(session_factory, refresh_that_is_called_again_midway))
    assert outcomes == [scheduler.ALREADY_RUNNING, scheduler.REFRESHED]


def test_no_network_is_skipped_quietly_and_tried_again_later(session_factory, switched_on, caplog):
    refresh = FakeRefresh(status=evidence_store.RUN_FAILED)
    with caplog.at_level("INFO", logger="evidence_scheduler"):
        assert run_if_due(session_factory, refresh) == scheduler.UNREACHABLE
    assert [r.levelname for r in caplog.records] == ["INFO"]
    assert run_if_due(session_factory, refresh) == scheduler.NOT_DUE


def test_a_crash_in_the_refresh_is_logged_and_never_raised(session_factory, switched_on, caplog):
    refresh = FakeRefresh(error=RuntimeError("database is locked"))
    assert run_if_due(session_factory, refresh) == scheduler.ERROR
    assert "Evidence refresh failed" in caplog.text
    assert not scheduler._one_at_a_time.locked()


def test_the_app_database_is_used_when_no_session_factory_is_given(session_factory, switched_on, monkeypatch):
    monkeypatch.setattr(scheduler.database, "SessionLocal", session_factory)
    refresh = FakeRefresh()
    assert scheduler.run_if_due(refresh=refresh, now=lambda: NOW) == scheduler.REFRESHED


# --- the background thread ---------------------------------------------------------------------------
@pytest.fixture
def threads(monkeypatch):
    """Threads the scheduler started, as the arguments they were given. None really runs."""
    started = []

    class FakeThread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def start(self):
            started.append(self.kwargs)

    monkeypatch.setattr(scheduler.threading, "Thread", FakeThread)
    return started


def test_start_hands_the_checking_to_a_daemon_thread_and_returns(switched_on, threads):
    stop = scheduler.start()
    (thread,) = threads
    assert thread["target"] is scheduler._loop and thread["args"] == (stop,) and thread["daemon"] is True
    assert not stop.is_set()


def test_start_does_nothing_when_switched_off(threads):
    assert scheduler.start().is_set()
    assert threads == []


def test_the_loop_checks_at_startup_and_then_at_each_interval_until_stopped(monkeypatch):
    checks = []
    monkeypatch.setattr(scheduler, "run_if_due", lambda: checks.append("check"))

    class StopAfterTwoWaits(threading.Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            if len(self.waits) == 2:
                self.set()
            return self.is_set()

    stop = StopAfterTwoWaits()
    scheduler._loop(stop)
    assert checks == ["check", "check"]
    assert stop.waits == [scheduler.CHECK_EVERY_SECONDS] * 2


def test_the_app_starts_the_check_on_startup_and_stops_it_on_shutdown(monkeypatch):
    from main import app

    stop = threading.Event()
    monkeypatch.setattr(scheduler, "start", lambda: stop)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert not stop.is_set()
    assert stop.is_set()


# --- running it by hand ------------------------------------------------------------------------------
def load_script():
    path = Path(scheduler.__file__).parent / "scripts" / "refresh_evidence.py"
    spec = importlib.util.spec_from_file_location("refresh_evidence", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("status, exit_code", [(evidence_store.RUN_OK, 0), (evidence_store.RUN_FAILED, 1)])
def test_the_script_runs_one_refresh_and_reports_it(session_factory, monkeypatch, capsys, status, exit_code):
    script = load_script()
    upgraded = []
    monkeypatch.setattr(script.migrate, "upgrade", upgraded.append)
    monkeypatch.setattr(script.database, "SessionLocal", session_factory)

    def refresh(db):
        run = FakeRefresh(status=status)(db)
        run.errors = ["hydration: NCBI esearch.fcgi failed: timeout"]
        return run

    monkeypatch.setattr(script.evidence_store, "refresh_library", refresh)
    assert script.main() == exit_code
    printed = capsys.readouterr().out
    assert len(upgraded) == 1
    assert "FAILED hydration: NCBI esearch.fcgi failed: timeout" in printed
    assert ("fibre: 3 found, 2 accepted, 1 turned away" in printed) == (status == evidence_store.RUN_OK)
