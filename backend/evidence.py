"""Evidence library core: find new research on PubMed and screen it by rule.

This is rule-based SCREENING of study type and status (is it a guideline, meta-analysis or
systematic review, in a journal, about humans, not retracted). It is NOT fact-checking: nothing
here reads or judges a paper's findings, and an accepted paper can still be wrong.

Data comes from the NCBI E-utilities (courtesy of the U.S. National Library of Medicine; NLM does
not endorse this app). Records hold metadata and links only, never abstract text, because
abstracts can be publisher copyright.

Paper record (the contract for the code that stores these):
    pmid (str), title (str), journal (str | None), year (int | None), published ("YYYY-MM-DD" | None),
    publication_types (list[str]), doi (str | None), url (str), retracted (bool),
    expression_of_concern (bool)
"""

import html
import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterable

import httpx

logger = logging.getLogger(__name__)


class _RedactApiKey(logging.Filter):
    """httpx logs every request URL at INFO, and the NCBI api_key travels in the query string.
    A filter keeps working when the application reconfigures log levels; a level would not."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            # A log call whose arguments do not fit its format must not break the request it
            # reports on; drop the arguments rather than risk printing a URL unredacted.
            message = str(record.msg)
        record.msg = API_KEY_IN_URL.sub("api_key=REDACTED", message)
        record.args = None
        return True


API_KEY_IN_URL = re.compile(r"api_key=[^&\s]+")
logging.getLogger("httpx").addFilter(_RedactApiKey())

EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
TIMEOUT_SECONDS = 20  # per connect and per read
# For the whole request, body included: a server that keeps sending a few bytes inside every read
# timeout would otherwise hold the refresh for good.
# It starts before the connection is made and is checked as each piece of the body arrives, so no
# request lasts longer than this plus one read timeout.
REQUEST_DEADLINE_SECONDS = 45
MAX_RESPONSE_BYTES = 20 * 1024 * 1024  # a full summary batch is well under 1 MB
MAX_PMID_DIGITS = 16  # real PMIDs have 8; the papers.pmid column holds 16
DEFAULT_TOOL = "calorie-tracker-evidence"
DEFAULT_EMAIL = "noreply@example.com"
# NCBI allows 3 requests/second without an API key and 10 with one.
REQUESTS_PER_SECOND = 3
REQUESTS_PER_SECOND_WITH_KEY = 10
DEFAULT_DAYS = 7
MAX_RESULTS = 100  # ids per esearch page
# Hard stop for one topic search. A 30-day window is far below this; a query that matches more
# is too broad to be useful, and paging without a limit would hammer NCBI.
MAX_TOTAL_RESULTS = 1000
UNKNOWN_ID_MESSAGE = "Invalid uid"
# What esummary puts in a document's "error" when PubMed has no such record. Any other error
# there is a failure to answer, not an answer.
UNKNOWN_DOCUMENT_MESSAGE = "cannot get document summary"
SUMMARY_BATCH_SIZE = 200  # ids per esummary GET, keeps the URL well under server limits

# Topic key -> PubMed query. The main concept must be in the title (a word anywhere in the abstract
# matched unrelated papers), and nothing relies on MeSH alone: new records are not MeSH-indexed yet.
_TRAINING = '("resistance training"[tiab] OR "strength training"[tiab] OR "resistance exercise"[tiab])'
_YOUTH = "(youth[ti] OR adolescent*[ti] OR children[ti] OR pediatric[ti] OR paediatric[ti])"
TOPICS = {
    "protein_intake": 'protein[ti] AND ("muscle mass"[tiab] OR "lean mass"[tiab] OR "fat-free mass"[tiab] '
    'OR "body composition"[tiab] OR "resistance training"[tiab])',
    "energy_deficit": '("weight loss"[ti] OR "energy restriction"[ti] OR "caloric restriction"[ti] '
    'OR "calorie restriction"[ti] OR "energy deficit"[ti]) AND ("body composition"[tiab] OR "lean mass"[tiab] '
    'OR "fat-free mass"[tiab] OR "resting metabolic rate"[tiab])',
    "energy_surplus": '("energy surplus"[tiab] OR "caloric surplus"[tiab] OR overfeeding[ti] OR hypercaloric[ti]) '
    'AND (muscle[tiab] OR "lean mass"[tiab] OR "body composition"[tiab])',
    "dietary_fat": '("dietary fat"[ti] OR "fat intake"[ti] OR "low-fat"[ti] OR "saturated fat"[ti]) AND '
    '("body composition"[tiab] OR testosterone[tiab] OR "body weight"[tiab] OR mortality[tiab] OR cardiovascular[tiab])',
    "fibre": '("dietary fiber"[ti] OR "dietary fibre"[ti] OR "fiber intake"[ti] OR "fibre intake"[ti])',
    "hydration": '(hydration[ti] OR dehydration[ti] OR "water intake"[ti] OR "fluid intake"[ti]) AND '
    "(health[tiab] OR exercise[tiab] OR performance[tiab])",
    "training_volume": f"{_TRAINING} AND (volume[ti] OR sets[ti]) AND (hypertrophy[tiab] OR strength[tiab])",
    "training_frequency": f"{_TRAINING} AND frequency[ti] AND (hypertrophy[tiab] OR strength[tiab])",
    "training_progression": f'{_TRAINING} AND ("progressive overload"[tiab] OR load[ti] OR intensity[ti] '
    'OR repetition*[ti] OR "rest interval"[tiab] OR failure[ti]) AND (hypertrophy[tiab] OR strength[tiab])',
    "youth_training": f'("resistance training"[ti] OR "strength training"[ti]) AND {_YOUTH}',
    "youth_dieting": '(dieting[tiab] OR "weight loss"[tiab] OR "caloric restriction"[tiab] OR "weight management"[tiab]) '
    f'AND {_YOUTH} AND ("eating disorder*"[tiab] OR "disordered eating"[tiab])',
    "adherence": '(adherence[ti] OR compliance[ti] OR attrition[ti] OR dropout[ti]) AND '
    f'("weight loss"[tiab] OR diet[ti] OR dietary[ti] OR {_TRAINING[1:-1]})',
}
PUBLICATION_TYPE_FILTER = "(systematic review[pt] OR meta-analysis[pt] OR practice guideline[pt] OR guideline[pt])"
# Drops records indexed as animal-only without dropping records that have no MeSH terms yet.
HUMAN_FILTER = "NOT (animals[mh] NOT humans[mh])"
LANGUAGE_FILTER = "english[la]"  # the library shows titles and links; a title nobody can read is no use

# --- screening rules -------------------------------------------------------------------------
TIERS = ("guideline", "meta_analysis", "systematic_review")  # strongest first; rank() uses this order
TIER_BY_PUBLICATION_TYPE = {
    "Practice Guideline": "guideline",
    "Guideline": "guideline",
    "Meta-Analysis": "meta_analysis",
    "Network Meta-Analysis": "meta_analysis",
    "Systematic Review": "systematic_review",
}
RETRACTED_PUBLICATION_TYPE = "Retracted Publication"
NOTICE_PUBLICATION_TYPES = frozenset({"Retraction of Publication", "Retraction Notice", "Expression of Concern"})
PREPRINT_PUBLICATION_TYPE = "Preprint"
VETERINARY_MARKER = "Veterinary"  # e.g. "Clinical Trial, Veterinary"
PREPRINT_SERVERS = ("biorxiv", "medrxiv", "arxiv", "research square", "ssrn", "preprints")
RETRACTION_REFERENCE = "Retraction in"
CONCERN_REFERENCE = "Expression of concern in"
# shortcut: esummary carries no MeSH terms, so animal work is spotted from title words only;
# upgrade to efetch MeSH (Humans/Animals) if animal papers slip through.
ANIMAL_TITLE_WORDS = frozenset({
    "rat", "rats", "mouse", "mice", "murine", "rodent", "rodents", "porcine", "piglets", "bovine",
    "canine", "feline", "zebrafish", "drosophila", "broiler", "broilers",
})
ANIMAL_TITLE_PHRASES = ("in vitro", "animal model", "animal stud", "preclinical")

REASON_RETRACTED = "retracted"
REASON_CONCERN = "expression_of_concern"
REASON_NOTICE = "retraction_or_concern_notice"
REASON_PREPRINT = "preprint"
REASON_TYPE = "not_accepted_publication_type"
REASON_ANIMAL = "animal_or_non_human"
REASON_NO_JOURNAL = "no_journal"

_throttle_lock = threading.Lock()
_last_request_at = float("-inf")


class EvidenceSourceError(Exception):
    pass


def _wait_for_rate_limit(has_key: bool) -> None:
    """Space requests out so this process stays under NCBI's limit."""
    global _last_request_at
    interval = 1 / (REQUESTS_PER_SECOND_WITH_KEY if has_key else REQUESTS_PER_SECOND)
    with _throttle_lock:
        wait = _last_request_at + interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()


MAX_ERROR_TEXT = 200


def _request(endpoint: str, params: dict) -> dict:
    api_key = os.environ.get("NCBI_API_KEY")
    query = {
        "db": "pubmed",
        "retmode": "json",
        "tool": os.environ.get("NCBI_TOOL") or DEFAULT_TOOL,
        "email": os.environ.get("NCBI_EMAIL") or DEFAULT_EMAIL,
        **params,
        **({"api_key": api_key} if api_key else {}),
    }
    _wait_for_rate_limit(bool(api_key))
    deadline = time.monotonic() + REQUEST_DEADLINE_SECONDS
    try:
        with httpx.stream("GET", f"{EUTILS_URL}/{endpoint}", params=query, timeout=TIMEOUT_SECONDS) as resp:
            resp.raise_for_status()
            body = bytearray()
            for chunk in resp.iter_bytes():
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout("the response took longer than the overall deadline")
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise EvidenceSourceError(f"NCBI {endpoint} sent more than {MAX_RESPONSE_BYTES} bytes")
        payload = json.loads(body)
    except (httpx.HTTPError, ValueError) as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        detail = f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")
        logger.warning("NCBI %s failed: %s", endpoint, detail)
        # `from None` and no str(exc): httpx puts the full URL, api_key included, in its messages
        # (its own request log is redacted at the top of this module for the same reason).
        raise EvidenceSourceError(f"NCBI {endpoint} failed: {detail}") from None
    if not isinstance(payload, dict):
        raise EvidenceSourceError(f"NCBI {endpoint} returned an unexpected response")
    if "error" in payload:
        # NCBI's own message (e.g. "API rate limit exceeded"); it never contains the key.
        # %r and a length limit: it is text from outside, and it ends up in the log and the run row.
        message = str(payload["error"])[:MAX_ERROR_TEXT]
        logger.warning("NCBI %s answered with an error: %r", endpoint, message)
        raise EvidenceSourceError(f"NCBI {endpoint} answered with an error: {message!r}")
    return payload


def _iso_date(sort_date: str | None) -> str | None:
    """'2018/03/01 00:00' -> '2018-03-01'."""
    day = (sort_date or "").split(" ")[0].replace("/", "-")
    return day if len(day) == len("YYYY-MM-DD") and _is_ascii_digits(day.replace("-", "")) else None


def _is_ascii_digits(value: str) -> bool:
    # isdigit() alone also accepts characters such as "²" (which int() rejects) and Arabic-Indic digits.
    return value.isascii() and value.isdigit()


def is_pmid(value: str) -> bool:
    """True for something safe to store and to build a PubMed link from."""
    return _is_ascii_digits(value) and len(value) <= MAX_PMID_DIGITS


def _parse_summary(doc: dict) -> dict:
    pmid = str(doc["uid"])
    if not is_pmid(pmid):
        raise EvidenceSourceError(f"NCBI esummary returned a record with a malformed id: {pmid!r}")
    published = _iso_date(doc.get("sortpubdate"))
    year_text = (doc.get("pubdate") or published or "")[:4]
    publication_types = [str(t) for t in doc.get("pubtype") or []]
    reference_types = {ref.get("reftype") for ref in doc.get("references") or []}
    doi = next((a.get("value") for a in doc.get("articleids") or [] if a.get("idtype") == "doi"), None)
    return {
        "pmid": pmid,
        "title": html.unescape(doc.get("title") or "").strip(),
        "journal": (doc.get("fulljournalname") or doc.get("source") or "").strip() or None,
        "year": int(year_text) if _is_ascii_digits(year_text) else None,
        "published": published,
        "publication_types": publication_types,
        "doi": doi or None,
        "url": PUBMED_URL.format(pmid=pmid),
        "retracted": RETRACTED_PUBLICATION_TYPE in publication_types or RETRACTION_REFERENCE in reference_types,
        "expression_of_concern": CONCERN_REFERENCE in reference_types,
    }


def _clean_pmids(pmids: Iterable[str | int]) -> list[str]:
    ids = list(dict.fromkeys(str(p).strip() for p in pmids))
    bad = [p for p in ids if not _is_ascii_digits(p)]
    if bad:
        raise ValueError(f"PMIDs must be numeric, got {bad[:5]}")
    return ids


class LookedUp(list):
    """Paper records from one lookup. `unanswered` holds the ids NCBI reported a passing error for:
    those papers are neither found nor gone, and say nothing about the rest of the answer."""

    unanswered: frozenset[str] = frozenset()


def fetch_papers(pmids: Iterable[str | int]) -> LookedUp:
    """Current metadata for known PMIDs, e.g. to spot a stored paper that was later retracted.

    A PMID is left out of the result, and not listed as `unanswered`, only when NCBI says it has no
    such record: that one is known to be gone. An id NCBI gives any other error for, or skips, is
    `unanswered`; an answer with nothing in it raises. A glitch never passes for "this paper is gone".
    Raises EvidenceSourceError on network or malformed-response failures, ValueError on a non-numeric id.
    """
    ids = _clean_pmids(pmids)
    papers = LookedUp()
    unanswered: set[str] = set()
    for start in range(0, len(ids), SUMMARY_BATCH_SIZE):
        batch = ids[start : start + SUMMARY_BATCH_SIZE]
        payload = _request("esummary.fcgi", {"id": ",".join(batch)})
        if "result" not in payload and "esummaryresult" in payload:
            # NCBI's general error envelope. Only "Invalid uid ..." means the ids do not exist;
            # anything else is a real failure and must not pass for "no papers".
            reply = payload["esummaryresult"]
            messages = [str(m) for m in (reply if isinstance(reply, list) else [reply] if reply else [])]
            if not messages or not all(m.startswith(UNKNOWN_ID_MESSAGE) for m in messages):
                raise EvidenceSourceError(f"NCBI esummary answered with an error: {messages[:3]}")
            logger.warning("NCBI has no summary for PMIDs %s", batch)
            continue
        try:
            result = payload["result"]
            docs = [result[uid] for uid in result["uids"]]
            errors = {str(doc["uid"]): str(doc["error"]) for doc in docs if "error" in doc}
            found = [_parse_summary(doc) for doc in docs if "error" not in doc]
        except (KeyError, TypeError, AttributeError) as exc:
            raise EvidenceSourceError(f"NCBI esummary response had an unexpected shape: {exc!r}") from exc
        left_out = set(batch) - {paper["pmid"] for paper in found} - set(errors)
        if left_out == set(batch):
            # Nothing at all came back: that is a broken answer, not a statement about any paper.
            raise EvidenceSourceError(f"NCBI esummary left out {len(left_out)} of the {len(batch)} ids asked for")
        # One id NCBI cannot answer for (an error for it, or no entry) must not sink the rest of the batch.
        passing = left_out | {uid for uid, error in errors.items() if not error.startswith(UNKNOWN_DOCUMENT_MESSAGE)}
        # Only ids that were asked for are written to the log, never text from the answer.
        if passing:
            logger.warning("NCBI could not answer for PMIDs %s", sorted(passing & set(batch)))
        if errors.keys() - passing:
            logger.warning("NCBI has no summary for PMIDs %s", sorted((errors.keys() - passing) & set(batch)))
        unanswered |= passing
        papers.extend(found)
    papers.unanswered = frozenset(unanswered)
    return papers


def build_search_term(topic: str) -> str:
    if topic not in TOPICS:
        raise ValueError(f"Unknown topic {topic!r}; expected one of {sorted(TOPICS)}")
    return f"({TOPICS[topic]}) AND {PUBLICATION_TYPE_FILTER} AND {LANGUAGE_FILTER} {HUMAN_FILTER}"


def _search_page(topic: str, term: str, days: int, retstart: int) -> tuple[list[str], int]:
    """One page of matching PMIDs and the total number of matches NCBI reports."""
    payload = _request(
        "esearch.fcgi",
        {"term": term, "datetype": "edat", "reldate": days, "retmax": MAX_RESULTS, "retstart": retstart},
    )
    try:
        result = payload["esearchresult"]
        ids = [str(pmid) for pmid in result["idlist"]]
        not_understood = result.get("errorlist") or {}
        problems = {kind: terms for kind, terms in not_understood.items() if terms}
        count = str(result.get("count", len(ids)))
    except (KeyError, TypeError, AttributeError) as exc:
        raise EvidenceSourceError(f"NCBI esearch response had an unexpected shape: {exc!r}") from exc
    if problems:
        # NCBI still answers 200 with fewer (or no) ids when it cannot parse part of the query.
        # Treating that as "nothing new" would hide a broken topic query for good.
        raise EvidenceSourceError(f"NCBI did not understand part of the {topic!r} query: {problems}")
    if not _is_ascii_digits(count):
        raise EvidenceSourceError(f"NCBI esearch reported a malformed result count: {count!r}")
    malformed = [pmid for pmid in ids if not is_pmid(pmid)]
    if malformed:
        # Caught here so it is a failure of the source, not a ValueError out of fetch_papers.
        raise EvidenceSourceError(f"NCBI esearch returned malformed ids: {malformed[:3]}")
    return ids, int(count)


class SearchResults(list):
    """Paper records from one search. `truncated` is True when MAX_TOTAL_RESULTS cut the search short."""

    truncated = False


def search_new_papers(topic: str, *, days: int = DEFAULT_DAYS) -> SearchResults:
    """Guidelines, meta-analyses and systematic reviews on a topic that entered PubMed in the last `days` days.

    Returns unscreened paper records; pass them through screen() or rank(). NLM can add the publication
    type some days after a record appears, so a weekly job should search a wider window than its
    interval (e.g. days=30) and de-duplicate by pmid. Pages through the results until every match
    NCBI reports is read, up to MAX_TOTAL_RESULTS; past that the result says `truncated`.
    Raises EvidenceSourceError when NCBI cannot be reached or answers with something unexpected,
    ValueError on an unknown topic or days < 1.
    """
    term = build_search_term(topic)
    if days < 1:
        raise ValueError("days must be at least 1")
    ids: list[str] = []
    truncated = False
    for retstart in range(0, MAX_TOTAL_RESULTS, MAX_RESULTS):
        page, count = _search_page(topic, term, days, retstart)
        ids.extend(page)
        # An empty page ends it too: the count can shrink between requests.
        if not page or retstart + MAX_RESULTS >= count:
            break
    else:
        truncated = True
        logger.warning(
            "Search for %r matched %d papers, over the %d result cap; the rest were left out",
            topic, count, MAX_TOTAL_RESULTS,
        )
    # The same id can show up on two pages when the result set shifts between requests.
    ids = list(dict.fromkeys(ids))
    papers = SearchResults(fetch_papers(ids) if ids else [])
    papers.truncated = truncated
    return papers


def _looks_like_animal_study(title: str, publication_types: list[str]) -> bool:
    lowered = title.lower()
    words = set("".join(ch if ch.isalnum() else " " for ch in lowered).split())
    return (
        bool(words & ANIMAL_TITLE_WORDS)
        or any(phrase in lowered for phrase in ANIMAL_TITLE_PHRASES)
        or any(VETERINARY_MARKER in ptype for ptype in publication_types)
    )


def screen(paper: dict) -> dict:
    """Decide by rule whether a paper record may enter the library. Pure; does not judge findings.

    Returns {"accepted": bool, "tier": "guideline" | "meta_analysis" | "systematic_review" | None,
    "reasons": [REASON_* codes, empty when accepted]}. Every failed rule is listed, not only the first.
    """
    publication_types = list(paper.get("publication_types") or [])
    journal = (paper.get("journal") or "").strip()
    tiers = {TIER_BY_PUBLICATION_TYPE[t] for t in publication_types if t in TIER_BY_PUBLICATION_TYPE}
    checks = [
        (REASON_RETRACTED, bool(paper.get("retracted")) or RETRACTED_PUBLICATION_TYPE in publication_types),
        (REASON_CONCERN, bool(paper.get("expression_of_concern"))),
        (REASON_NOTICE, bool(NOTICE_PUBLICATION_TYPES & set(publication_types))),
        (
            REASON_PREPRINT,
            PREPRINT_PUBLICATION_TYPE in publication_types
            or any(server in journal.lower() for server in PREPRINT_SERVERS),
        ),
        (REASON_TYPE, not tiers),
        (REASON_ANIMAL, _looks_like_animal_study(paper.get("title") or "", publication_types)),
        (REASON_NO_JOURNAL, not journal),
    ]
    reasons = [reason for reason, failed in checks if failed]
    tier = None if reasons else next(t for t in TIERS if t in tiers)
    return {"accepted": not reasons, "tier": tier, "reasons": reasons}


def _rank_key(paper: dict) -> tuple[int, int, int]:
    published = paper.get("published") or f"{paper.get('year') or 0:04d}-00-00"
    pmid = str(paper.get("pmid") or "")
    return (TIERS.index(paper["tier"]), -int(published.replace("-", "")), -(int(pmid) if _is_ascii_digits(pmid) else 0))


def rank(papers: Iterable[dict]) -> list[dict]:
    """Accepted papers only, strongest tier first, then newest, then highest pmid. Adds a "tier" key."""
    screened = ((paper, screen(paper)) for paper in papers)
    accepted = [{**paper, "tier": result["tier"]} for paper, result in screened if result["accepted"]]
    return sorted(accepted, key=_rank_key)
