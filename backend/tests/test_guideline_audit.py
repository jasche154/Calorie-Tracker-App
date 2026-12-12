import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import evidence_store
import guidelines
from database import Base, enable_foreign_keys
from guideline_audit import apply_guideline_update, current_guidelines
from models import GuidelineChange

# A guideline no code holds as a constant, so the gate may change it: 2 sessions, allowed 1 to 3.
KEY, TOPIC = "training_frequency_per_muscle_per_week", "training_frequency"
SETS_TOPIC = "training_volume"
SETS = "weekly_hard_sets_per_muscle_{}".format


def record(pmid, **overrides) -> dict:
    base = {
        "pmid": str(pmid), "title": f"Meta-analysis {pmid}.", "journal": "Sports medicine", "year": 2026,
        "published": "2026-11-20", "publication_types": ["Meta-Analysis"], "doi": None,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "retracted": False, "expression_of_concern": False,
    }
    return {**base, **overrides}


def fill(db) -> None:
    """Accepted paper 1 and turned-away paper 2 on the guideline's topic, accepted paper 3 on the
    sets topic, and accepted paper 4 on an unrelated topic."""
    found = {TOPIC: [record(1), record(2, publication_types=["Review"])], SETS_TOPIC: [record(3)], "fibre": [record(4)]}
    evidence_store.refresh_library(db, search=lambda topic, *, days: found.get(topic, []), fetch=lambda pmids: [])


@pytest.fixture
def library(session_factory):
    with session_factory() as db:
        fill(db)
        yield db


@pytest.fixture
def sets_not_in_code(monkeypatch):
    """As if the planner read its weekly sets from the guidelines, so the gate may change them."""
    curated = guidelines.load_guidelines()
    unlinked = [{**g, "constant": None} if g["key"].startswith("weekly_hard_sets") else g for g in curated]
    monkeypatch.setattr(guidelines, "load_guidelines", lambda: [dict(g) for g in unlinked])


def value_of(db, key):
    return next(g["value"] for g in current_guidelines(db) if g["key"] == key)


def add_change(db, key, old_value, new_value) -> None:
    db.add(GuidelineChange(key=key, old_value=old_value, new_value=new_value, why="test", source_pmids=["1"]))
    db.commit()


# --- applying a change -------------------------------------------------------------------------------
def test_with_no_changes_the_current_guidelines_are_the_curated_ones(library):
    assert current_guidelines(library) == guidelines.load_guidelines()
    assert library.query(GuidelineChange).count() == 0


def test_an_allowed_change_is_applied_and_leaves_an_audit_row(library):
    updated = apply_guideline_update(library, KEY, 3, why=" Newer pooled trials. ", source_pmids=["1", 1, " 1 "])
    assert (updated["value"], updated["previous_value"]) == (3, 2)
    assert value_of(library, KEY) == 3
    change = library.query(GuidelineChange).one()
    assert (change.key, change.old_value, change.new_value) == (KEY, 2, 3)
    assert (change.why, change.source_pmids) == ("Newer pooled trials.", ["1"])
    assert change.changed_at is not None
    # The next change starts from the value now in force.
    apply_guideline_update(library, KEY, 1, why="Second look.", source_pmids=["1"])
    assert [c.old_value for c in library.query(GuidelineChange).order_by(GuidelineChange.id)] == [2, 3]
    assert value_of(library, KEY) == 1


@pytest.mark.parametrize("key, new_value, why, pmids, error", [
    (KEY, 4, "Too often.", ["1"], "safe range"),
    (KEY, 10**400, "Far too often.", ["1"], "finite number"),
    (KEY, 3, "   ", ["1"], "reason"),
    (KEY, 3, "No sources.", [], "accepted paper"),
    (KEY, 3, "A paper that was turned away.", ["2"], "accepted paper"),
    (KEY, 3, "A paper the library has never seen.", ["1", "999"], "accepted paper"),
    (KEY, 3, "An accepted paper, but about fibre.", ["4"], f"filed under '{TOPIC}'"),
    (KEY, 3, "One on topic and one not.", ["1", "4"], f"filed under '{TOPIC}'"),
    (KEY, 3, "A bare string would be read as one PMID per character.", "1", "not one string"),
    (KEY, 2, "Nothing would change.", ["1"], "already the value in force"),
    ("protein_g_per_kg_cut", 2.4, "The calculator would not follow.", ["1"], "constant in code"),
    ("min_age_for_calorie_deficit_years", 18, "The calculator holds it.", ["1"], "constant in code"),
    # The planner holds these itself (workouts.py), so the app would show one number and use another:
    ("rest_seconds_compound", 180, "Longer rests.", ["1"], "constant in code"),
    ("rest_seconds_isolation", 120, "Longer rests.", ["1"], "constant in code"),
    (SETS("beginner"), 10, "More sets.", ["3"], "constant in code"),
    ("hypertrophy_reps_max", 15, "More reps.", ["1"], "constant in code"),
])
def test_a_refused_change_leaves_no_trace(library, key, new_value, why, pmids, error):
    before = value_of(library, key)
    with pytest.raises(ValueError, match=error):
        apply_guideline_update(library, key, new_value, why=why, source_pmids=pmids)
    assert library.query(GuidelineChange).count() == 0
    assert value_of(library, key) == before
    # The refusal gave the write lock back: an allowed change still goes through.
    assert apply_guideline_update(library, KEY, 3, why="Allowed.", source_pmids=["1"])["value"] == 3


def test_an_unknown_guideline_cannot_be_changed(library):
    with pytest.raises(KeyError):
        apply_guideline_update(library, "does_not_exist", 1, why="x", source_pmids=["1"])


def test_every_guideline_whose_number_lives_in_code_is_refused(library):
    linked = [g for g in guidelines.load_guidelines() if g["constant"]]
    assert len(linked) == 23
    for guideline in linked:
        with pytest.raises(ValueError, match="constant in code"):
            apply_guideline_update(library, guideline["key"], guideline["value"], why="x", source_pmids=["1"])


# --- ordered groups ----------------------------------------------------------------------------------
def test_the_order_gate_sees_earlier_changes(library, sets_not_in_code):
    def change(level, value):
        return apply_guideline_update(library, SETS(level), value, why="x", source_pmids=["3"])

    with pytest.raises(ValueError, match="order"):
        change("beginner", 12)  # equal to intermediate
    change("advanced", 20)
    change("intermediate", 16)
    # 12 was the intermediate figure in the file; with intermediate now at 16 beginners may reach it...
    assert change("beginner", 12)["value"] == 12
    # ...and advanced, 16 in the file, may no longer come back down to it.
    with pytest.raises(ValueError, match="order"):
        change("advanced", 16)


def test_two_changes_at_the_same_moment_cannot_each_pass_against_the_others_old_value(tmp_path, sets_not_in_code, monkeypatch):
    # Beginner 8 -> 11 is fine while intermediate is 12; intermediate 12 -> 9 is fine while beginner is 8.
    # Together they would leave beginner above intermediate.
    engine = create_engine(f"sqlite:///{tmp_path / 'gate.db'}", connect_args={"timeout": 0.1})
    event.listen(engine, "connect", enable_foreign_keys)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    propose, second = guidelines.propose_update, []

    with factory() as ours, factory() as theirs:
        fill(ours)

        def propose_while_someone_else_changes_the_neighbour(guideline, new_value, *, others=None):
            if not second:  # we have read the current values and not yet written
                second.append("tried")
                with pytest.raises(OperationalError, match="locked"):
                    apply_guideline_update(theirs, SETS("intermediate"), 9, why="theirs", source_pmids=["3"])
            return propose(guideline, new_value, others=others)

        monkeypatch.setattr(guidelines, "propose_update", propose_while_someone_else_changes_the_neighbour)
        apply_guideline_update(ours, SETS("beginner"), 11, why="ours", source_pmids=["3"])

        assert second == ["tried"]
        assert [(c.key, c.new_value) for c in ours.query(GuidelineChange)] == [(SETS("beginner"), 11)]
        assert value_of(ours, SETS("beginner")) < value_of(ours, SETS("intermediate"))
        # Tried again after ours is in, theirs is judged against the new value and refused.
        with pytest.raises(ValueError, match="order"):
            apply_guideline_update(theirs, SETS("intermediate"), 9, why="theirs", source_pmids=["3"])
    engine.dispose()


# --- the curated file wins over the audit trail ------------------------------------------------------
def test_a_change_made_before_the_curated_value_was_edited_is_ignored(library, monkeypatch):
    add_change(library, KEY, 2, 3)
    assert value_of(library, KEY) == 3
    curated = guidelines.load_guidelines()
    edited = [{**g, "value": 1} if g["key"] == KEY else g for g in curated]
    monkeypatch.setattr(guidelines, "load_guidelines", lambda: [dict(g) for g in edited])
    assert value_of(library, KEY) == 1  # the change started from 2, which is no longer the curated value
    # A new change starts from the curated value and counts again.
    assert apply_guideline_update(library, KEY, 2, why="After the edit.", source_pmids=["1"])["previous_value"] == 1
    assert value_of(library, KEY) == 2


def test_a_change_outside_todays_safe_range_is_ignored_and_so_is_anything_built_on_it(library):
    add_change(library, KEY, 2, 5)  # the range is 1 to 3: written by hand, or the range was narrowed since
    add_change(library, KEY, 5, 3)
    assert value_of(library, KEY) == 2
    add_change(library, "no_longer_a_guideline", 1, 2)
    assert current_guidelines(library) == guidelines.load_guidelines()
