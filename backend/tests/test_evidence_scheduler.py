import functools
import importlib.util
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import evidence
import evidence_scheduler as scheduler
import evidence_store
from evidence import EvidenceSourceError
from models import Paper, RefreshRun

NOW = datetime.fromisoformat("2026-12-11T09:00:00")  # naive UTC, as the database stores it
FIRST, SECOND = list(evidence.TOPICS)[:2]
REAL_REFRESH = evidence_store.refresh_library  # the script test replaces the module's own


def add_run(db, *, started_ago: timedelta, status: str, took=timedelta(minutes=2)) -> None:
    started = NOW - started_ago
    finished = None if status == evidence_store.RUN_RUNNING else started + took
    db.add(RefreshRun(started_at=started, finished_at=finished, status=status, topics={}, errors=[], capped=[]))
    db.commit()


def record(pmid) -> dict:
    return {
        "pmid": str(pmid), "title": f"Meta-analysis {pmid}.", "journal": "Sports medicine", "year": 2026,
        "published": "2026-11-20", "publication_types": ["Meta-Analysis"], "doi": None,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "retracted": False, "expression_of_concern": False,
    }


class FakePubMed:
    """Stands in for PubMed under the real refresh: `by_topic` maps a topic to records or an exception."""

    def __init__(self, by_topic=None):
        self.by_topic = by_topic or {FIRST: [record(1), record(2)]}
        self.searches: list[str] = []

    def search(self, topic, *, days):
        self.searches.append(topic)
        found = self.by_topic.get(topic, [])
        if isinstance(found, Exception):
            raise found
        return found

    @property
    def refresh(self):
        return functools.partial(REAL_REFRESH, search=self.search, fetch=lambda pmids: [])


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(evidence_store, "utcnow", clock)
    return clock


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setenv(scheduler.SWITCH, "on")


def run_if_due(session_factory, pubmed):
    return scheduler.run_if_due(session_factory=session_factory, refresh=pubmed.refresh)


# --- is a refresh due? -------------------------------------------------------------------------------
@pytest.mark.parametrize("runs, due", [
    ([], True),
    ([(timedelta(days=6), "ok")], False),
    ([(timedelta(days=8), "ok")], True),
    # Only a run in which everything worked starts the week's wait. One where a topic failed is
    # tried again after the short interval, like one with no network at all.
    ([(timedelta(days=6), "partial")], True),
    ([(timedelta(hours=1), "partial")], False),
    ([(timedelta(hours=7), "partial")], True),
    ([(timedelta(hours=1), "failed")], False),
    ([(timedelta(hours=7), "failed")], True),
    ([(timedelta(days=8), "ok"), (timedelta(hours=1), "failed")], False),
    ([(timedelta(days=30), "ok"), (timedelta(days=8), "partial")], True),
    # A run someone else started and has not finished.
    ([(timedelta(hours=1), "running")], False),
    # The clock went backwards: a run "in the future" must not hold refreshes off until it is reached.
    ([(-timedelta(days=30), "ok")], True),
    ([(-timedelta(days=30), "failed")], True),
])
def test_a_refresh_is_due_a_week_after_the_last_complete_run_and_not_right_after_an_attempt(session_factory, runs, due):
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
    pubmed = FakePubMed()
    assert run_if_due(session_factory, pubmed) == scheduler.OFF
    assert pubmed.searches == []


def test_it_is_on_unless_switched_off(monkeypatch):
    monkeypatch.delenv(scheduler.SWITCH)
    assert scheduler.is_enabled()


def test_a_due_refresh_runs_once_with_its_own_session(session_factory, switched_on, caplog):
    pubmed = FakePubMed()
    with caplog.at_level("INFO", logger="evidence_scheduler"):
        assert run_if_due(session_factory, pubmed) == scheduler.REFRESHED
    assert "2 papers added, 0 marked retracted" in caplog.text
    assert [r.levelname for r in caplog.records] == ["INFO"]
    # The run it just recorded means the next check has nothing to do.
    assert run_if_due(session_factory, pubmed) == scheduler.NOT_DUE
    assert pubmed.searches == list(evidence.TOPICS)
    with session_factory() as db:
        assert db.query(Paper).count() == 2 and db.query(RefreshRun).count() == 1


def test_nothing_runs_while_a_refresh_holds_the_lock(session_factory, switched_on):
    pubmed = FakePubMed()
    with evidence_store._in_this_process:
        assert run_if_due(session_factory, pubmed) == scheduler.ALREADY_RUNNING
    assert pubmed.searches == []
    assert run_if_due(session_factory, pubmed) == scheduler.REFRESHED


def test_two_callers_at_the_same_moment_start_one_refresh(session_factory, switched_on):
    outcomes = []
    second = FakePubMed()

    def search_during_which_someone_else_asks(topic, *, days):
        if topic == FIRST:
            outcomes.append(run_if_due(session_factory, second))
        return []

    refresh = functools.partial(evidence_store.refresh_library, search=search_during_which_someone_else_asks, fetch=lambda pmids: [])
    outcomes.append(scheduler.run_if_due(session_factory=session_factory, refresh=refresh))
    assert outcomes == [scheduler.ALREADY_RUNNING, scheduler.REFRESHED] and second.searches == []


def test_no_network_is_recorded_warned_about_once_and_tried_again_later(session_factory, switched_on, caplog, clock):
    down = EvidenceSourceError("NCBI esearch.fcgi failed: ConnectError")
    pubmed = FakePubMed(dict.fromkeys(evidence.TOPICS, down))
    with caplog.at_level("INFO", logger="evidence_scheduler"):
        assert run_if_due(session_factory, pubmed) == scheduler.FAILED
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "Evidence refresh failed" in caplog.text and "ConnectError" in caplog.text
    assert run_if_due(session_factory, pubmed) == scheduler.NOT_DUE
    clock.now = NOW + timedelta(hours=7)
    assert run_if_due(session_factory, pubmed) == scheduler.FAILED


def test_a_run_where_one_topic_failed_is_warned_about_and_retried_after_hours_not_a_week(session_factory, switched_on, caplog, clock):
    pubmed = FakePubMed({FIRST: [record(1)], SECOND: EvidenceSourceError("NCBI esearch.fcgi failed: timeout")})
    with caplog.at_level("INFO", logger="evidence_scheduler"):
        assert run_if_due(session_factory, pubmed) == scheduler.INCOMPLETE
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "Evidence refresh partial" in caplog.text and f"{SECOND}: NCBI esearch.fcgi failed: timeout" in caplog.text
    clock.now = NOW + timedelta(hours=5)
    assert run_if_due(session_factory, pubmed) == scheduler.NOT_DUE
    clock.now = NOW + timedelta(hours=7)
    pubmed.by_topic = {FIRST: [record(1)]}
    assert run_if_due(session_factory, pubmed) == scheduler.REFRESHED
    # Now that everything worked, the week's wait starts.
    clock.now = NOW + timedelta(days=6)
    assert run_if_due(session_factory, pubmed) == scheduler.NOT_DUE
    clock.now = NOW + timedelta(days=8)
    assert run_if_due(session_factory, pubmed) == scheduler.REFRESHED


def test_a_search_cut_short_by_the_result_cap_is_warned_about_but_not_retried_early(session_factory, switched_on, caplog, clock):
    cut_short = evidence.SearchResults([record(1)])
    cut_short.truncated = True
    pubmed = FakePubMed({SECOND: cut_short})
    with caplog.at_level("WARNING", logger="evidence_scheduler"):
        assert run_if_due(session_factory, pubmed) == scheduler.REFRESHED
    assert "result cap" in caplog.text and SECOND in caplog.text
    # Trying again after hours would read the same first results again: it waits the week.
    clock.now = NOW + timedelta(hours=7)
    assert run_if_due(session_factory, pubmed) == scheduler.NOT_DUE


def test_a_crash_in_the_refresh_is_logged_and_never_raised(session_factory, switched_on, caplog):
    def refresh(db, *, is_due):
        raise RuntimeError("database is locked")

    assert scheduler.run_if_due(session_factory=session_factory, refresh=refresh) == scheduler.ERROR
    assert "Evidence refresh failed" in caplog.text


def test_the_app_database_is_used_when_no_session_factory_is_given(session_factory, switched_on, monkeypatch):
    monkeypatch.setattr(scheduler.database, "SessionLocal", session_factory)
    assert scheduler.run_if_due(refresh=FakePubMed().refresh) == scheduler.REFRESHED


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
@pytest.fixture
def script(session_factory, monkeypatch):
    """scripts/refresh_evidence.py wired to the test database and a fake PubMed (`script.pubmed`)."""
    path = Path(scheduler.__file__).parent / "scripts" / "refresh_evidence.py"
    spec = importlib.util.spec_from_file_location("refresh_evidence", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.upgraded = []
    module.pubmed = FakePubMed({FIRST: [record(1)], SECOND: EvidenceSourceError("NCBI esearch.fcgi failed: timeout")})
    monkeypatch.setattr(module.migrate, "upgrade", module.upgraded.append)
    monkeypatch.setattr(module.database, "SessionLocal", session_factory)
    monkeypatch.setattr(module.evidence_store, "refresh_library", lambda db, *, is_due: module.pubmed.refresh(db, is_due=is_due))
    return module


def test_the_script_runs_one_refresh_and_reports_it(script, capsys):
    assert script.main([]) == 0
    printed = capsys.readouterr().out
    assert len(script.upgraded) == 1
    assert f"{FIRST}: 1 found, 1 accepted, 0 turned away" in printed
    assert f"FAILED {SECOND}: NCBI esearch.fcgi failed: timeout" in printed
    assert "partial: 0 stored papers re-checked, 0 marked retracted, 0 not found" in printed


def test_the_script_waits_until_a_refresh_is_due_unless_forced(script, capsys):
    script.pubmed.by_topic = {FIRST: [record(1)]}
    assert script.main([]) == 0
    assert script.main([]) == 0
    assert "No refresh is due yet; use --force to run one now." in capsys.readouterr().out
    assert script.pubmed.searches == list(evidence.TOPICS)
    assert script.main(["--force"]) == 0
    assert "ok: " in capsys.readouterr().out
    assert script.pubmed.searches == list(evidence.TOPICS) * 2


def test_forcing_the_script_still_does_not_overlap_a_live_refresh(script, capsys):
    with evidence_store._in_this_process:
        assert script.main(["--force"]) == 0
    assert "A refresh is already running; nothing was started." in capsys.readouterr().out
    assert script.pubmed.searches == []


def test_the_script_fails_when_nothing_could_be_searched_and_names_capped_topics(script, capsys):
    script.pubmed.by_topic = dict.fromkeys(evidence.TOPICS, EvidenceSourceError("down"))
    assert script.main(["--force"]) == 1
    cut_short = evidence.SearchResults([record(1)])
    cut_short.truncated = True
    script.pubmed.by_topic = {FIRST: cut_short}
    assert script.main(["--force"]) == 0
    assert f"{FIRST}: 1 found, 1 accepted, 0 turned away (stopped at the result cap)" in capsys.readouterr().out


def test_the_script_does_not_promise_a_retry_will_help_when_the_lock_file_cannot_be_opened(script, monkeypatch, capsys):
    import sqlite3

    def no_folder(db, *, is_due):
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(script.evidence_store, "refresh_library", no_folder)
    assert script.main(["--force"]) == 1
    printed = capsys.readouterr()
    assert "nothing was refreshed (unable to open database file)." in printed.out
    assert "Try again" not in printed.out and "Traceback" not in printed.out + printed.err


def test_the_script_says_so_plainly_when_the_database_is_busy(script, monkeypatch, capsys):
    def busy(db, *, is_due):
        raise OperationalError("UPDATE refresh_runs", {}, Exception("database is locked"))

    monkeypatch.setattr(script.evidence_store, "refresh_library", busy)
    assert script.main(["--force"]) == 1
    printed = capsys.readouterr()
    assert "nothing was refreshed (database is locked). Try again in a moment." in printed.out
    assert "Traceback" not in printed.out + printed.err
