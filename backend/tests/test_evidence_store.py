import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

import evidence
import evidence_scheduler
import evidence_store
from database import Base, enable_foreign_keys
from evidence import EvidenceSourceError
from evidence_store import ACCEPTED, GONE, REJECTED, RETRACTED, RefreshSkipped, refresh_library
from models import Paper, PaperTopic, RefreshRun

FIRST, SECOND, THIRD = list(evidence.TOPICS)[:3]


def record(pmid, **overrides) -> dict:
    """What evidence.search_new_papers returns for one paper; an accepted meta-analysis unless overridden."""
    base = {
        "pmid": str(pmid), "title": f"Protein and muscle: meta-analysis {pmid}.", "journal": "Sports medicine",
        "year": 2026, "published": "2026-11-20", "publication_types": ["Journal Article", "Meta-Analysis"],
        "doi": f"10.1000/{pmid}", "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "retracted": False, "expression_of_concern": False,
    }
    return {**base, **overrides}


class FakePubMed:
    """Stands in for evidence.search_new_papers and evidence.fetch_papers; records every call."""

    def __init__(self, by_topic=None, current=None):
        self.by_topic = by_topic or {}  # topic -> records, or an exception to raise
        self.current = current or {}  # pmid -> record as NCBI has it now
        self.searches: list[tuple[str, int]] = []
        self.fetches: list[list[str]] = []
        self.fetch_error = None

    def search(self, topic, *, days):
        self.searches.append((topic, days))
        found = self.by_topic.get(topic, [])
        if isinstance(found, Exception):
            raise found
        return [dict(r) for r in found]

    def fetch(self, pmids):
        self.fetches.append(list(pmids))
        if self.fetch_error:
            raise self.fetch_error
        return [dict(self.current[p]) for p in pmids if p in self.current]


@pytest.fixture
def db(session_factory):
    with session_factory() as session:
        yield session


START = datetime.fromisoformat("2026-12-01T00:00:00")  # naive UTC, as the database stores it


class Clock:
    """Each reading of the time is a minute after the last, so two runs never share a timestamp."""

    def __init__(self):
        self.now = START - timedelta(minutes=1)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(evidence_store, "utcnow", clock)
    return clock


@pytest.fixture
def two_sessions(tmp_path):
    """Two connections to one database file, like the app and the script running side by side."""
    engine = create_engine(f"sqlite:///{tmp_path / 'library.db'}", connect_args={"timeout": 0.1})
    event.listen(engine, "connect", enable_foreign_keys)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory() as first, factory() as second:
        yield first, second
    engine.dispose()


def add_run(db, *, started_ago: timedelta, status: str) -> RefreshRun:
    started = START - started_ago
    finished = None if status == evidence_store.RUN_RUNNING else started + timedelta(minutes=2)
    run = RefreshRun(started_at=started, finished_at=finished, status=status, topics={}, errors=[], capped=[])
    db.add(run)
    db.commit()
    return run


def refresh(db, pubmed) -> RefreshRun:
    return refresh_library(db, search=pubmed.search, fetch=pubmed.fetch)


def stored(db, pmid) -> Paper:
    return db.query(Paper).filter_by(pmid=str(pmid)).one()


# --- storing what the searches find ------------------------------------------------------------------
def test_new_papers_are_screened_and_stored_with_metadata_and_links_only(db):
    preprint = record(2, journal="bioRxiv", publication_types=["Preprint"], title="A preprint.")
    run = refresh(db, FakePubMed({FIRST: [record(1), preprint]}))

    accepted = stored(db, 1)
    assert (accepted.status, accepted.tier, accepted.reasons) == (ACCEPTED, "meta_analysis", [])
    assert (accepted.title, accepted.journal, accepted.year) == ("Protein and muscle: meta-analysis 1.", "Sports medicine", 2026)
    assert (accepted.published, accepted.doi) == (date(2026, 11, 20), "10.1000/1")
    assert accepted.url == "https://pubmed.ncbi.nlm.nih.gov/1/"
    assert accepted.publication_types == ["Journal Article", "Meta-Analysis"]
    assert accepted.topics == [FIRST]
    assert accepted.first_seen_at == accepted.last_checked_at == run.started_at

    rejected = stored(db, 2)
    assert (rejected.status, rejected.tier) == (REJECTED, None)
    assert evidence.REASON_PREPRINT in rejected.reasons and evidence.REASON_TYPE in rejected.reasons
    assert not any("abstract" in column.name for column in Paper.__table__.columns)


def test_every_topic_is_searched_over_a_window_wider_than_the_weekly_interval(db):
    pubmed = FakePubMed()
    refresh(db, pubmed)
    assert pubmed.searches == [(topic, 30) for topic in evidence.TOPICS]


def test_a_paper_found_under_two_topics_is_stored_once_with_both_topics(db):
    run = refresh(db, FakePubMed({FIRST: [record(1)], SECOND: [record(1), record(2)]}))
    assert db.query(Paper).count() == 2
    assert stored(db, 1).topics == sorted([FIRST, SECOND])
    assert run.topics[FIRST] == {"found": 1, "accepted": 1, "rejected": 0}
    # Paper 1 was found again, but only paper 2 is new to the library.
    assert run.topics[SECOND] == {"found": 2, "accepted": 1, "rejected": 0}


def test_a_topic_that_fails_is_recorded_and_the_others_carry_on(db):
    pubmed = FakePubMed({FIRST: [record(1)], SECOND: EvidenceSourceError("NCBI esearch.fcgi failed: timeout"), THIRD: [record(3)]})
    run = refresh(db, pubmed)
    assert {p.pmid for p in db.query(Paper)} == {"1", "3"}
    assert run.status == evidence_store.RUN_PARTIAL
    assert run.errors == [f"{SECOND}: NCBI esearch.fcgi failed: timeout"]
    assert SECOND not in run.topics and set(run.topics) == set(evidence.TOPICS) - {SECOND}
    assert len(pubmed.searches) == len(evidence.TOPICS)


def test_with_no_network_the_run_is_recorded_as_failed_and_nothing_is_stored(db):
    down = EvidenceSourceError("NCBI esearch.fcgi failed: ConnectError")
    run = refresh(db, FakePubMed(dict.fromkeys(evidence.TOPICS, down)))
    assert (run.status, run.topics, len(run.errors)) == (evidence_store.RUN_FAILED, {}, len(evidence.TOPICS))
    assert run.finished_at is not None and db.query(Paper).count() == 0


def test_the_run_row_records_what_was_done(db):
    preprint = record(2, journal="bioRxiv", publication_types=["Preprint"])
    run = refresh(db, FakePubMed({FIRST: [record(1), preprint]}))
    saved = db.query(RefreshRun).one()
    assert saved.id == run.id and saved.status == evidence_store.RUN_OK and saved.errors == []
    assert saved.started_at < saved.finished_at
    assert saved.topics[FIRST] == {"found": 2, "accepted": 1, "rejected": 1}
    assert saved.topics[SECOND] == {"found": 0, "accepted": 0, "rejected": 0}
    assert (saved.rechecked, saved.retracted, saved.not_found, saved.capped) == (0, 0, 0, [])


def test_running_twice_in_a_row_adds_nothing(db):
    pubmed = FakePubMed({FIRST: [record(1)], SECOND: [record(1), record(2, publication_types=["Review"])]})
    pubmed.current = {"1": record(1)}
    refresh(db, pubmed)
    before = [(p.pmid, p.status, p.topics, p.first_seen_at) for p in db.query(Paper).order_by(Paper.id)]
    again = refresh(db, pubmed)
    assert [(p.pmid, p.status, p.topics, p.first_seen_at) for p in db.query(Paper).order_by(Paper.id)] == before
    assert all((c["accepted"], c["rejected"]) == (0, 0) for c in again.topics.values())
    assert db.query(RefreshRun).count() == 2


def test_an_odd_publication_date_is_stored_as_unknown(db):
    refresh(db, FakePubMed({FIRST: [record(1, published="2026-00-00"), record(2, published=None)]}))
    assert stored(db, 1).published is None and stored(db, 2).published is None


# --- re-checking what was accepted earlier -----------------------------------------------------------
def test_a_paper_retracted_after_it_was_accepted_is_marked_and_leaves_the_library(db):
    pubmed = FakePubMed({FIRST: [record(1), record(2)]})
    refresh(db, pubmed)
    # A week later neither is in the search window any more, and paper 1 has been retracted.
    pubmed.by_topic = {}
    pubmed.current = {"1": record(1, retracted=True), "2": record(2)}
    run = refresh(db, pubmed)

    assert pubmed.fetches == [["1", "2"]]
    assert (stored(db, 1).status, stored(db, 1).reasons) == (RETRACTED, [evidence.REASON_RETRACTED])
    assert stored(db, 2).status == ACCEPTED
    assert stored(db, 1).last_checked_at == stored(db, 2).last_checked_at == run.started_at
    assert (run.rechecked, run.retracted) == (2, 1)
    total, papers = evidence_store.list_papers(db, topic=None, limit=10, offset=0)
    assert (total, [p.pmid for p in papers]) == (1, ["2"])


def test_an_expression_of_concern_also_takes_a_paper_out(db):
    pubmed = FakePubMed({FIRST: [record(1)]})
    refresh(db, pubmed)
    pubmed.by_topic, pubmed.current = {}, {"1": record(1, expression_of_concern=True)}
    assert refresh(db, pubmed).retracted == 1
    assert stored(db, 1).status == RETRACTED


def test_a_retraction_seen_by_the_search_itself_is_marked_without_a_second_lookup(db):
    pubmed = FakePubMed({FIRST: [record(1)]})
    refresh(db, pubmed)
    pubmed.by_topic = {FIRST: [record(1, retracted=True)], SECOND: [record(1, retracted=True)]}
    run = refresh(db, pubmed)
    assert stored(db, 1).status == RETRACTED
    assert pubmed.fetches == []  # nothing accepted was left unchecked
    assert run.retracted == 1  # counted once, though two topics found it


def test_stored_papers_are_rechecked_in_batches_and_one_failed_batch_is_only_an_error(db, monkeypatch):
    monkeypatch.setattr(evidence_store, "RECHECK_BATCH_SIZE", 2)
    pubmed = FakePubMed({FIRST: [record(n) for n in range(1, 6)]})
    refresh(db, pubmed)
    pubmed.by_topic, pubmed.current = {}, {str(n): record(n) for n in range(1, 6)}
    assert refresh(db, pubmed).rechecked == 5
    assert pubmed.fetches == [["1", "2"], ["3", "4"], ["5"]]

    pubmed.fetches, pubmed.fetch_error = [], EvidenceSourceError("NCBI esummary.fcgi failed: timeout")
    run = refresh(db, pubmed)
    assert len(pubmed.fetches) == 3 and run.rechecked == 0
    assert run.errors == ["recheck: NCBI esummary.fcgi failed: timeout"] * 3
    assert run.status == evidence_store.RUN_PARTIAL


def test_a_paper_pubmed_stops_returning_leaves_the_library_after_three_runs_without_an_answer(db):
    pubmed = FakePubMed({FIRST: [record(1), record(2)]})
    refresh(db, pubmed)
    pubmed.by_topic, pubmed.current = {}, {"2": record(2)}
    for missing_so_far in (1, 2):
        run = refresh(db, pubmed)
        assert (run.rechecked, run.not_found, run.status) == (1, 1, evidence_store.RUN_OK)
        assert (stored(db, 1).status, stored(db, 1).missing_runs) == (ACCEPTED, missing_so_far)
    assert refresh(db, pubmed).not_found == 1
    gone = stored(db, 1)
    assert (gone.status, gone.tier, gone.reasons) == (GONE, None, [evidence_store.REASON_GONE])
    assert [p.pmid for p in evidence_store.list_papers(db, topic=None, limit=10, offset=0)[1]] == ["2"]
    # It is not asked for again, week after week.
    pubmed.fetches = []
    assert refresh(db, pubmed).not_found == 0
    assert pubmed.fetches == [["2"]]
    # Unless a search finds it again: then it is a paper like any other.
    pubmed.by_topic = {FIRST: [record(1)]}
    refresh(db, pubmed)
    assert (stored(db, 1).status, stored(db, 1).missing_runs) == (ACCEPTED, 0)


def test_a_paper_that_left_and_comes_back_retracted_is_recorded_as_retracted(db):
    pubmed = FakePubMed({FIRST: [record(1)]})
    refresh(db, pubmed)
    pubmed.by_topic = {}
    for _ in range(evidence_store.MISSING_RUNS_BEFORE_GONE):
        refresh(db, pubmed)
    assert stored(db, 1).status == GONE
    pubmed.by_topic = {FIRST: [record(1, retracted=True)]}
    refresh(db, pubmed)
    assert (stored(db, 1).status, stored(db, 1).reasons) == (RETRACTED, [evidence.REASON_RETRACTED])


def test_one_answer_starts_the_count_of_missing_runs_again(db):
    pubmed = FakePubMed({FIRST: [record(1)]})
    refresh(db, pubmed)
    pubmed.by_topic = {}
    refresh(db, pubmed)
    refresh(db, pubmed)
    pubmed.current = {"1": record(1)}
    refresh(db, pubmed)
    pubmed.current = {}
    refresh(db, pubmed)
    assert (stored(db, 1).status, stored(db, 1).missing_runs) == (ACCEPTED, 1)


def test_a_failed_lookup_is_not_a_missing_paper(db):
    pubmed = FakePubMed({FIRST: [record(1)]})
    refresh(db, pubmed)
    pubmed.by_topic, pubmed.fetch_error = {}, EvidenceSourceError("timeout")
    for _ in range(4):
        assert refresh(db, pubmed).not_found == 0
    assert (stored(db, 1).status, stored(db, 1).missing_runs) == (ACCEPTED, 0)


def test_a_paper_pubmed_cannot_answer_for_is_neither_gone_nor_an_error_and_goes_to_the_back(db):
    pubmed = FakePubMed({FIRST: [record(1), record(2)]})
    refresh(db, pubmed)

    def fetch(pmids):
        found = evidence.LookedUp([record(2)])
        found.unanswered = frozenset({"1"})
        return found

    run = refresh_library(db, search=lambda topic, *, days: [], fetch=fetch)
    assert (run.status, run.errors, run.rechecked, run.not_found) == (evidence_store.RUN_OK, [], 1, 0)
    assert (stored(db, 1).status, stored(db, 1).missing_runs) == (ACCEPTED, 0)
    assert stored(db, 1).last_checked_at == stored(db, 2).last_checked_at == run.started_at


def test_only_so_many_papers_are_rechecked_per_run_longest_unchecked_first(db, monkeypatch):
    monkeypatch.setattr(evidence_store, "RECHECK_LIMIT_PER_RUN", 2)
    pubmed = FakePubMed({FIRST: [record(n) for n in (1, 2, 3)]})
    refresh(db, pubmed)
    pubmed.by_topic, pubmed.current = {}, {str(n): record(n) for n in (1, 2, 3)}
    assert refresh(db, pubmed).rechecked == 2
    assert refresh(db, pubmed).rechecked == 2
    # Run two took 1 and 2; run three starts with 3, the one waiting longest, then goes round again.
    assert pubmed.fetches == [["1", "2"], ["3", "1"]]


def test_rejected_papers_are_not_rechecked_and_never_count_as_retracted(db):
    pubmed = FakePubMed({FIRST: [record(1, retracted=True)]})
    refresh(db, pubmed)
    assert stored(db, 1).status == REJECTED
    pubmed.current = {"1": record(1, retracted=True)}
    refresh(db, pubmed)
    assert pubmed.fetches == [] and stored(db, 1).status == REJECTED


def test_a_paper_is_screened_again_when_a_search_finds_it_with_new_details(db):
    pubmed = FakePubMed({FIRST: [record(1, journal=None)]})
    refresh(db, pubmed)
    assert stored(db, 1).status == REJECTED
    pubmed.by_topic = {FIRST: [record(1)]}
    run = refresh(db, pubmed)
    assert (stored(db, 1).status, stored(db, 1).tier) == (ACCEPTED, "meta_analysis")
    assert run.topics[FIRST]["accepted"] == 0  # counted when first seen, not again
    # Accepted, then no longer the right kind of paper: turned away, but that is not a retraction.
    pubmed.by_topic = {FIRST: [record(1, publication_types=["Journal Article"])]}
    refresh(db, pubmed)
    assert stored(db, 1).status == REJECTED


# --- reading -----------------------------------------------------------------------------------------
def test_papers_are_listed_newest_first_by_topic_and_in_pages(db):
    refresh(db, FakePubMed({
        FIRST: [record(1, published="2026-11-01"), record(2, published="2026-11-20"), record(3, published=None)],
        SECOND: [record(4, published="2026-11-10"), record(5, publication_types=["Review"])],
    }))
    listing = evidence_store.list_papers
    assert [p.pmid for p in listing(db, topic=None, limit=10, offset=0)[1]] == ["2", "4", "1", "3"]
    assert listing(db, topic=SECOND, limit=10, offset=0)[0] == 1
    total, page = listing(db, topic=None, limit=2, offset=2)
    assert (total, [p.pmid for p in page]) == (4, ["1", "3"])


def test_status_counts_papers_by_topic_and_the_reasons_others_were_turned_away(db):
    assert evidence_store.library_status(db)["last_refreshed_at"] is None
    run = refresh(db, FakePubMed({
        FIRST: [record(1), record(2, publication_types=["Review"]), record(3, publication_types=["Preprint"])],
        SECOND: [record(1)],
    }))
    status = evidence_store.library_status(db)
    assert status["last_refreshed_at"] == run.finished_at
    assert (status["accepted"], status["turned_away"]) == (1, 2)
    assert status["by_topic"] == {**dict.fromkeys(evidence.TOPICS, 0), FIRST: 1, SECOND: 1}
    assert status["reasons"] == [(evidence.REASON_TYPE, 2), (evidence.REASON_PREPRINT, 1)]


def test_a_failed_run_does_not_count_as_a_refresh(db):
    refresh(db, FakePubMed(dict.fromkeys(evidence.TOPICS, EvidenceSourceError("down"))))
    assert evidence_store.library_status(db)["last_refreshed_at"] is None


# --- a run always ends, whatever goes wrong ----------------------------------------------------------
def test_any_kind_of_failure_in_one_topic_is_that_topics_error_and_the_others_carry_on(db):
    pubmed = FakePubMed({
        FIRST: [record(1)],
        SECOND: RuntimeError("something nobody expected"),
        THIRD: [record(3), record("12ab")],  # one malformed id: nothing from this topic is stored
    })
    run = refresh(db, pubmed)
    assert {p.pmid for p in db.query(Paper)} == {"1"}
    assert (run.status, run.finished_at is not None) == (evidence_store.RUN_PARTIAL, True)
    assert run.errors == [
        f"{SECOND}: RuntimeError: something nobody expected",
        f"{THIRD}: records with malformed PMIDs: ['12ab']",
    ]
    assert run.topics[FIRST] == {"found": 1, "accepted": 1, "rejected": 0}
    assert SECOND not in run.topics and THIRD not in run.topics
    assert len(pubmed.searches) == len(evidence.TOPICS)


def test_a_database_error_in_one_topic_is_recorded_and_the_session_stays_usable(db, monkeypatch):
    store = evidence_store._store_found

    def failing_for_second(db, topic, records, now):
        if topic == SECOND:
            raise IntegrityError("INSERT INTO papers", {}, Exception("UNIQUE constraint failed: papers.pmid " + "x" * 500))
        return store(db, topic, records, now)

    monkeypatch.setattr(evidence_store, "_store_found", failing_for_second)
    run = refresh(db, FakePubMed({FIRST: [record(1)], SECOND: [record(2)], THIRD: [record(3)]}))
    assert {p.pmid for p in db.query(Paper)} == {"1", "3"}
    (error,) = run.errors
    assert error.startswith(f"{SECOND}: IntegrityError") and len(error) <= len(SECOND) + 2 + evidence_store.MAX_ERROR_LENGTH
    assert run.status == evidence_store.RUN_PARTIAL


def test_an_unexpected_failure_of_the_whole_run_ends_it_as_failed_and_keeps_what_was_counted(db, monkeypatch):
    def broken(*args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(evidence_store, "_recheck_accepted", broken)
    run = refresh(db, FakePubMed({FIRST: [record(1)]}))
    saved = db.query(RefreshRun).one()
    assert (saved.status, saved.errors) == (evidence_store.RUN_FAILED, ["refresh: RuntimeError: database is locked"])
    assert saved.finished_at is not None and saved.id == run.id
    assert saved.topics[FIRST] == {"found": 1, "accepted": 1, "rejected": 0}
    assert stored(db, 1).status == ACCEPTED


def test_a_run_left_running_by_a_process_that_died_is_closed_when_the_next_one_starts(db, clock):
    dead = add_run(db, started_ago=timedelta(hours=3), status=evidence_store.RUN_RUNNING)
    run = refresh(db, FakePubMed())
    db.refresh(dead)
    assert (dead.status, dead.errors, dead.finished_at) == (evidence_store.RUN_FAILED, [evidence_store.DIED], run.started_at)
    assert run.status == evidence_store.RUN_OK
    assert db.query(RefreshRun).filter_by(status=evidence_store.RUN_RUNNING).count() == 0


def test_a_run_started_in_the_future_is_a_clock_change_not_a_live_run(db):
    add_run(db, started_ago=-timedelta(days=2), status=evidence_store.RUN_RUNNING)
    assert refresh(db, FakePubMed()).status == evidence_store.RUN_OK


# --- one refresh at a time, whoever starts it --------------------------------------------------------
def test_no_refresh_starts_while_another_is_live_even_when_forced(db):
    second = FakePubMed({FIRST: [record(9)]})
    reasons = []

    def search(topic, *, days):
        if topic == FIRST:  # mid-run
            with pytest.raises(RefreshSkipped) as skipped:
                refresh(db, second)  # no is_due: this is what --force does
            reasons.append(skipped.value.reason)
        return []

    assert refresh_library(db, search=search, fetch=lambda pmids: []).status == evidence_store.RUN_OK
    assert reasons == [evidence_store.IN_PROGRESS] and second.searches == []
    assert db.query(RefreshRun).count() == 1 and db.query(Paper).count() == 0


def test_a_row_left_running_minutes_ago_does_not_hold_the_next_refresh_off(db):
    # Nobody holds the refresh lock, so nobody is running, whatever the row says and however recent it is.
    left = add_run(db, started_ago=timedelta(minutes=10), status=evidence_store.RUN_RUNNING)
    run = refresh(db, FakePubMed({FIRST: [record(1)]}))
    db.refresh(left)
    assert (run.status, left.status, left.errors) == (evidence_store.RUN_OK, evidence_store.RUN_FAILED, [evidence_store.DIED])


def test_a_live_run_is_never_taken_for_dead_because_two_clocks_disagree(two_sessions, monkeypatch):
    # The other caller read the time before we did: to it, our run "started in the future".
    ours, theirs = two_sessions
    time_now = [START + timedelta(hours=1)]
    monkeypatch.setattr(evidence_store, "utcnow", lambda: time_now[0])
    seen = []

    def search(topic, *, days):
        if topic == FIRST:
            time_now[0] = START
            with pytest.raises(RefreshSkipped) as skipped:
                refresh(theirs, FakePubMed())
            seen.append((skipped.value.reason, [r.status for r in theirs.query(RefreshRun)]))
        return []

    run = refresh_library(ours, search=search, fetch=lambda pmids: [])
    assert seen == [(evidence_store.IN_PROGRESS, [evidence_store.RUN_RUNNING])]
    assert (run.status, ours.query(RefreshRun).count()) == (evidence_store.RUN_OK, 1)


HOLD_THE_LOCK = (
    "import sqlite3, sys, time; lock = sqlite3.connect(sys.argv[1], isolation_level=None); "
    "lock.execute('BEGIN EXCLUSIVE'); print('held', flush=True); time.sleep(120)"
)


def test_a_refresh_in_another_process_holds_us_off_until_that_process_ends_however_it_ends(two_sessions):
    ours, _ = two_sessions
    lock = evidence_store.lock_file(Path(ours.get_bind().url.database))
    left = add_run(ours, started_ago=timedelta(minutes=1), status=evidence_store.RUN_RUNNING)
    other = subprocess.Popen([sys.executable, "-c", HOLD_THE_LOCK, str(lock)], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "held"
        with pytest.raises(RefreshSkipped) as skipped:
            refresh(ours, FakePubMed())
        ours.refresh(left)
        assert (skipped.value.reason, left.status) == (evidence_store.IN_PROGRESS, evidence_store.RUN_RUNNING)
    finally:
        other.kill()  # no chance to tidy up: the operating system gives the lock back
        other.wait()
        other.stdout.close()
    assert refresh(ours, FakePubMed()).status == evidence_store.RUN_OK
    ours.refresh(left)
    assert left.status == evidence_store.RUN_FAILED


def test_a_broken_lock_file_is_an_error_not_a_refresh_in_progress(two_sessions, monkeypatch):
    ours, _ = two_sessions

    class Broken:
        def execute(self, sql):
            raise evidence_store.sqlite3.OperationalError("disk I/O error")

        def close(self):
            pass

    monkeypatch.setattr(evidence_store.sqlite3, "connect", lambda *args, **kwargs: Broken())
    with pytest.raises(evidence_store.sqlite3.OperationalError, match="disk I/O error"):
        refresh(ours, FakePubMed())


# --- the run's row is closed on every way out --------------------------------------------------------
def test_ctrl_c_closes_the_run_as_failed_keeps_its_counts_and_still_stops_the_program(db):
    def search(topic, *, days):
        if topic == SECOND:
            raise KeyboardInterrupt
        return [record(1)] if topic == FIRST else []

    with pytest.raises(KeyboardInterrupt):
        refresh_library(db, search=search, fetch=lambda pmids: [])
    run = db.query(RefreshRun).one()
    assert (run.status, run.errors, run.finished_at is not None) == (evidence_store.RUN_FAILED, ["refresh: KeyboardInterrupt: "], True)
    assert run.topics == {FIRST: {"found": 1, "accepted": 1, "rejected": 0}}
    # The lock went back too: the next refresh is not held off.
    assert refresh(db, FakePubMed()).status == evidence_store.RUN_OK


def test_a_failure_while_closing_the_run_still_closes_it(db, monkeypatch):
    finish, calls = evidence_store._finish, []

    def failing_once(db, run_id, tally, status):
        calls.append(status)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return finish(db, run_id, tally, status)

    monkeypatch.setattr(evidence_store, "_finish", failing_once)
    run = refresh(db, FakePubMed({FIRST: [record(1)]}))
    assert calls == [evidence_store.RUN_OK, evidence_store.RUN_FAILED]
    assert (run.status, run.errors) == (evidence_store.RUN_FAILED, ["refresh: RuntimeError: database is locked"])
    assert run.finished_at is not None and run.topics[FIRST]["accepted"] == 1


def test_a_run_that_could_not_be_closed_at_all_does_not_block_the_next(db, monkeypatch):
    def cannot_write(*args):
        raise RuntimeError("database is locked")

    with monkeypatch.context() as broken:
        broken.setattr(evidence_store, "_finish", cannot_write)
        with pytest.raises(RuntimeError):
            refresh(db, FakePubMed())
    assert db.query(RefreshRun).one().status == evidence_store.RUN_RUNNING
    assert refresh(db, FakePubMed()).status == evidence_store.RUN_OK
    assert [r.status for r in db.query(RefreshRun).order_by(RefreshRun.id)] == [evidence_store.RUN_FAILED, evidence_store.RUN_OK]


def test_a_refresh_that_is_not_due_does_not_start_but_still_closes_dead_runs(db):
    dead = add_run(db, started_ago=timedelta(hours=3), status=evidence_store.RUN_RUNNING)
    pubmed = FakePubMed()
    asked = []

    def never_due(session, now):
        asked.append(now)
        return False

    with pytest.raises(RefreshSkipped) as skipped:
        refresh_library(db, search=pubmed.search, fetch=pubmed.fetch, is_due=never_due)
    assert skipped.value.reason == evidence_store.NOT_DUE and asked == [START]
    assert pubmed.searches == [] and db.query(RefreshRun).count() == 1
    db.refresh(dead)
    assert dead.status == evidence_store.RUN_FAILED
    assert refresh_library(db, search=pubmed.search, fetch=pubmed.fetch, is_due=lambda *_: True).status == evidence_store.RUN_OK


def test_a_second_process_cannot_start_a_refresh_alongside_a_running_one(two_sessions):
    ours, theirs = two_sessions
    their_pubmed = FakePubMed({FIRST: [record(9)]})
    outcomes = []

    def search(topic, *, days):
        if topic == FIRST:  # we are mid-run: the other process tries now
            with pytest.raises(RefreshSkipped) as skipped:
                refresh(theirs, their_pubmed)
            outcomes.append(skipped.value.reason)
        return [record(1)] if topic == FIRST else []

    run = refresh_library(ours, search=search, fetch=lambda pmids: [])
    assert outcomes == [evidence_store.IN_PROGRESS] and their_pubmed.searches == []
    assert (run.status, ours.query(RefreshRun).count()) == (evidence_store.RUN_OK, 1)
    assert [p.pmid for p in ours.query(Paper)] == ["1"]
    # Once it has finished, the other process may run.
    assert refresh(theirs, their_pubmed).status == evidence_store.RUN_OK


def test_a_paper_another_writer_stored_first_is_updated_not_a_crash(two_sessions, monkeypatch):
    ours, theirs = two_sessions
    screen, calls = evidence.screen, []

    def screen_while_someone_else_stores_the_same_paper(paper):
        calls.append(paper["pmid"])
        if len(calls) == 1:  # after our lookup found nothing, before our insert
            theirs.add(Paper(
                pmid="1", title="Stored by the other writer.", publication_types=[], url="x", status=REJECTED,
                reasons=[], first_seen_at=START, last_checked_at=START, topic_links=[PaperTopic(topic=SECOND)],
            ))
            theirs.commit()
        return screen(paper)

    monkeypatch.setattr(evidence, "screen", screen_while_someone_else_stores_the_same_paper)
    run = refresh(ours, FakePubMed({FIRST: [record(1)]}))
    assert (run.status, run.errors) == (evidence_store.RUN_OK, [])
    paper = ours.query(Paper).one()
    assert (paper.status, paper.title, paper.topics) == (ACCEPTED, "Protein and muscle: meta-analysis 1.", sorted([FIRST, SECOND]))
    assert run.topics[FIRST] == {"found": 1, "accepted": 0, "rejected": 0}  # not new: the other writer had it


# --- how far back to search --------------------------------------------------------------------------
@pytest.mark.parametrize("runs, days", [
    ([], 30),
    ([(timedelta(days=7), "ok")], 30),
    ([(timedelta(days=45), "ok")], 45 + 23),  # a long gap: back to the last complete run, plus the margin
    ([(timedelta(days=45), "ok"), (timedelta(days=1), "partial"), (timedelta(hours=7), "failed")], 45 + 23),
    ([(timedelta(days=800), "ok")], 365),
    ([(-timedelta(days=3), "ok")], 30),  # the clock was set back
])
def test_the_search_reaches_back_to_the_last_complete_run(db, runs, days):
    for started_ago, status in runs:
        add_run(db, started_ago=started_ago, status=status)
    pubmed = FakePubMed()
    refresh(db, pubmed)
    assert {searched for _, searched in pubmed.searches} == {days}


def test_a_search_cut_short_by_the_result_cap_is_recorded_in_the_run(db):
    cut_short = evidence.SearchResults([record(1)])
    cut_short.truncated = True
    run = refresh_library(db, search=lambda topic, *, days: cut_short if topic == SECOND else [], fetch=lambda pmids: [])
    # Reported, but a finished run: trying again would only read the same first results again.
    assert (run.capped, run.status, run.errors) == ([SECOND], evidence_store.RUN_OK, [])
    status = evidence_store.library_status(db)
    assert (status["capped_topics"], status["failing_topics"]) == ([SECOND], [])
    assert status["last_refreshed_at"] == run.finished_at
    assert stored(db, 1).status == ACCEPTED  # what was read is kept


def test_a_topic_that_is_always_cut_short_neither_widens_the_search_nor_brings_the_next_run_forward(db, clock):
    cut_short = evidence.SearchResults([record(1)])
    cut_short.truncated = True
    windows = []

    def search(topic, *, days):
        windows.append(days)
        return cut_short if topic == SECOND else []

    for _ in range(3):
        run = refresh_library(db, search=search, fetch=lambda pmids: [record(1)])
        assert (run.status, run.capped) == (evidence_store.RUN_OK, [SECOND])
        clock.now += timedelta(days=7)
    assert set(windows) == {30}
    assert not evidence_scheduler.is_due(db, run.started_at + timedelta(hours=7))


# --- what is stored is ours, not whatever the source sent --------------------------------------------
def test_long_values_are_cut_to_size_and_the_link_is_built_from_the_pmid(db):
    refresh(db, FakePubMed({FIRST: [record(
        1, title="T" * 5000, journal="J" * 5000, doi="10.1/" + "9" * 5000, url="https://evil.example/phish",
        publication_types=["Meta-Analysis", "P" * 500, *[f"Type {n}" for n in range(100)]],
    )]}))
    paper = stored(db, 1)
    assert (len(paper.title), len(paper.journal), len(paper.doi)) == (1000, 300, 200)
    assert len(paper.publication_types) == 20 and max(len(t) for t in paper.publication_types) == 100
    assert paper.url == "https://pubmed.ncbi.nlm.nih.gov/1/"
    assert paper.status == ACCEPTED


def test_status_counts_everything_no_longer_accepted_and_only_the_commonest_reasons(db):
    pubmed = FakePubMed({FIRST: [
        record(1), record(2, journal=None), record(3, publication_types=["Preprint"]), record(4, publication_types=["Review"]),
    ]})
    refresh(db, pubmed)
    pubmed.by_topic, pubmed.current = {}, {"1": record(1, retracted=True)}
    refresh(db, pubmed)
    status = evidence_store.library_status(db, max_reasons=2)
    assert (status["accepted"], status["turned_away"]) == (0, 4)
    assert status["reasons"] == [(evidence.REASON_TYPE, 2), (evidence.REASON_NO_JOURNAL, 1)]
    assert dict(evidence_store.library_status(db)["reasons"])[evidence.REASON_RETRACTED] == 1


def test_status_reports_the_last_attempt_next_to_the_last_complete_refresh(db, clock):
    assert evidence_store.library_status(db)["last_attempt_at"] is None
    complete = refresh(db, FakePubMed({FIRST: [record(1)]}))
    pubmed = FakePubMed({SECOND: EvidenceSourceError("timeout"), THIRD: RuntimeError("odd")})
    partial = refresh(db, pubmed)
    status = evidence_store.library_status(db)
    assert status["last_refreshed_at"] == complete.finished_at  # the partial run is not "last updated"
    assert (status["last_attempt_at"], status["last_attempt_status"]) == (partial.started_at, evidence_store.RUN_PARTIAL)
    assert status["failing_topics"] == [SECOND, THIRD]
    # A retry that is still running says nothing yet: what the last finished run found stays up.
    add_run(db, started_ago=START - clock.now - timedelta(seconds=30), status=evidence_store.RUN_RUNNING)
    during_retry = evidence_store.library_status(db)
    assert (during_retry["last_attempt_status"], during_retry["failing_topics"]) == (evidence_store.RUN_PARTIAL, [SECOND, THIRD])
    assert during_retry["last_attempt_at"] == partial.started_at
    refresh(db, FakePubMed())
    assert evidence_store.library_status(db)["failing_topics"] == []
