from datetime import date, datetime, timedelta

import pytest

import evidence
import evidence_store
from evidence import EvidenceSourceError
from evidence_store import ACCEPTED, REJECTED, RETRACTED, apply_guideline_update, current_guidelines, refresh_library
from models import GuidelineChange, Paper, RefreshRun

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


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Each reading of the time is a minute after the last, so two runs never share a timestamp."""
    start = datetime.fromisoformat("2026-12-01T00:00:00")
    ticks = iter(start + timedelta(minutes=n) for n in range(10_000))
    monkeypatch.setattr(evidence_store, "utcnow", lambda: next(ticks))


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
    assert (saved.rechecked, saved.retracted) == (0, 0)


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
    pubmed.by_topic = {FIRST: [record(1, retracted=True)]}
    refresh(db, pubmed)
    assert stored(db, 1).status == RETRACTED
    assert pubmed.fetches == []  # nothing accepted was left unchecked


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


def test_a_paper_ncbi_no_longer_returns_keeps_its_status(db):
    pubmed = FakePubMed({FIRST: [record(1)]})
    refresh(db, pubmed)
    pubmed.by_topic = {}
    assert refresh(db, pubmed).rechecked == 0
    assert stored(db, 1).status == ACCEPTED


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


# --- the numbers and their audit trail ---------------------------------------------------------------
SETS = "weekly_hard_sets_per_muscle_beginner"


def value_of(db, key):
    return next(g["value"] for g in current_guidelines(db) if g["key"] == key)


@pytest.fixture
def library(db):
    """A library holding accepted paper 1 and rejected paper 2."""
    refresh(db, FakePubMed({FIRST: [record(1), record(2, publication_types=["Review"])]}))
    return db


def test_with_no_changes_the_current_guidelines_are_the_curated_ones(db):
    import guidelines
    assert current_guidelines(db) == guidelines.load_guidelines()
    assert db.query(GuidelineChange).count() == 0


def test_an_allowed_change_is_applied_and_leaves_an_audit_row(library):
    updated = apply_guideline_update(library, SETS, 10, why=" Newer pooled trials. ", source_pmids=["1", 1])
    assert (updated["value"], updated["previous_value"]) == (10, 8)
    assert value_of(library, SETS) == 10
    change = library.query(GuidelineChange).one()
    assert (change.key, change.old_value, change.new_value) == (SETS, 8, 10)
    assert (change.why, change.source_pmids) == ("Newer pooled trials.", ["1"])
    assert change.changed_at is not None
    # The next change starts from the value now in force.
    apply_guideline_update(library, SETS, 9, why="Second look.", source_pmids=["1"])
    assert [c.old_value for c in library.query(GuidelineChange).order_by(GuidelineChange.id)] == [8, 10]
    assert value_of(library, SETS) == 9


@pytest.mark.parametrize("key, new_value, why, pmids, error", [
    (SETS, 13, "Too many.", ["1"], "safe range"),
    (SETS, 12, "Same as intermediate.", ["1"], "order"),
    (SETS, 10, "   ", ["1"], "reason"),
    (SETS, 10, "No sources.", [], "accepted papers"),
    (SETS, 10, "A paper that was turned away.", ["2"], "accepted papers"),
    (SETS, 10, "A paper the library has never seen.", ["1", "999"], "accepted papers"),
    ("protein_g_per_kg_cut", 2.4, "The calculator would not follow.", ["1"], "calculator.py"),
])
def test_a_refused_change_leaves_no_trace(library, key, new_value, why, pmids, error):
    with pytest.raises(ValueError, match=error):
        apply_guideline_update(library, key, new_value, why=why, source_pmids=pmids)
    assert library.query(GuidelineChange).count() == 0
    assert value_of(library, key) != new_value


def test_the_order_gate_sees_earlier_changes(library):
    def change(key, value):
        return apply_guideline_update(library, f"weekly_hard_sets_per_muscle_{key}", value, why="x", source_pmids=["1"])

    change("advanced", 20)
    change("intermediate", 16)
    # 12 was the intermediate figure in the file; with intermediate now at 16 beginners may reach it...
    assert change("beginner", 12)["value"] == 12
    # ...and advanced, 16 in the file, may no longer come back down to it.
    with pytest.raises(ValueError, match="order"):
        change("advanced", 16)


def test_an_unknown_guideline_cannot_be_changed(library):
    with pytest.raises(KeyError):
        apply_guideline_update(library, "does_not_exist", 1, why="x", source_pmids=["1"])
