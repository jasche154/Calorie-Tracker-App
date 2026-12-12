"""The numbers in force and the one way to change one: through the gate, with an audit row.

Nothing calls `apply_guideline_update` yet; it is the gate a later automatic step must use.
"""

from collections.abc import Iterable

from sqlalchemy import false, update
from sqlalchemy.orm import Session

import guidelines
from evidence_store import ACCEPTED
from models import GuidelineChange, Paper, PaperTopic


def current_guidelines(db: Session) -> list[dict]:
    """Every guideline with the value in force: the curated one, or the latest audited change.

    The curated file wins over the audit trail. A change counts only if it starts from the value
    in force before it and lands inside today's safe range; so once someone edits a value or a
    range in guidelines.json, older changes that no longer fit are ignored (they stay in the
    table as history).
    """
    curated = guidelines.load_guidelines()
    by_key = {g["key"]: g for g in curated}
    in_force = {g["key"]: g["value"] for g in curated}
    for change in db.query(GuidelineChange).order_by(GuidelineChange.id):
        guideline = by_key.get(change.key)
        follows_on = guideline is not None and change.old_value == in_force[change.key]
        if follows_on and guideline["safe_min"] <= change.new_value <= guideline["safe_max"]:
            in_force[change.key] = change.new_value
    return [{**g, "value": in_force[g["key"]]} for g in curated]


def _checked(db: Session, key: str, new_value: float, why: str, pmids: list[str]) -> tuple[dict, dict]:
    """The guideline as it is and as it would become, or the reason it may not change."""
    current = current_guidelines(db)
    guideline = next((g for g in current if g["key"] == key), None)
    if guideline is None:
        raise KeyError(key)
    if guideline["constant"]:
        # shortcut: the code still computes with its own constant, so a change here would make the app
        # show one number and use another; lift this once that code reads current_guidelines().
        raise ValueError(f"{key}: still a constant in code ({guideline['constant']}); change it there")
    if not why.strip():
        raise ValueError(f"{key}: a change needs a reason")
    topic = guideline["topic"]
    on_topic = (
        db.query(Paper.pmid)
        .join(PaperTopic)
        .filter(Paper.pmid.in_(pmids), Paper.status == ACCEPTED, PaperTopic.topic == topic)
    )
    if not pmids or set(pmids) - {pmid for (pmid,) in on_topic}:
        raise ValueError(f"{key}: every source must be an accepted paper filed under {topic!r}, got {pmids}")
    updated = guidelines.propose_update(guideline, new_value, others=current)
    if new_value == guideline["value"]:
        raise ValueError(f"{key}: {new_value} is already the value in force")
    return guideline, updated


def apply_guideline_update(
    db: Session, key: str, new_value: float, *, why: str, source_pmids: Iterable[str]
) -> dict:
    """The one place a guideline value changes: through the propose_update gate, with an audit row.

    Raises KeyError for an unknown key and ValueError when the gate refuses the value, it is
    already in force, no reason is given, or a source is not an accepted paper on the guideline's
    own topic. A second change arriving at the same moment waits, then fails as "database is locked".
    """
    if isinstance(source_pmids, (str, bytes)):
        raise ValueError(f"{key}: sources must be a list of PMIDs, not one string")
    pmids = list(dict.fromkeys(str(pmid).strip() for pmid in source_pmids))
    try:
        # A write that changes nothing: it takes SQLite's write lock, so the read, the check and the
        # insert below happen with no other writer in between. Two changes to neighbours in an
        # ordered group could otherwise each pass against the other's old value.
        # shortcut: relies on SQLite's single writer; another database needs a row or advisory lock.
        db.execute(update(GuidelineChange).where(false()).values(why=GuidelineChange.why))
        guideline, updated = _checked(db, key, new_value, why, pmids)
        db.add(
            GuidelineChange(
                key=key, old_value=guideline["value"], new_value=new_value, why=why.strip(), source_pmids=pmids
            )
        )
        db.commit()
    except Exception:
        db.rollback()  # which also gives the write lock back
        raise
    return updated
