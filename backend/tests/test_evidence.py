import contextlib
import copy

import httpx
import pytest

import evidence
from evidence import EvidenceSourceError, fetch_papers, rank, screen, search_new_papers

# --- fixtures: captured once from the live E-utilities API (2026-12-11) and trimmed ----------------
ESEARCH = {
    "header": {"type": "esearch", "version": "0.3"},
    "esearchresult": {"count": "2", "retmax": "2", "retstart": "0", "idlist": ["28698222", "9500320"]},
}
ESEARCH_EMPTY = {
    "header": {"type": "esearch", "version": "0.3"},
    "esearchresult": {
        "count": "0", "retmax": "0", "retstart": "0", "idlist": [],
        "warninglist": {"phrasesignored": [], "quotedphrasesnotfound": [], "outputmessages": ["No items found."]},
    },
}
MORTON = {
    "uid": "28698222", "pubdate": "2018 Mar", "epubdate": "2017 Jul 11", "source": "Br J Sports Med",
    "authors": [{"name": "Morton RW", "authtype": "Author", "clusterid": ""}],
    "title": "A systematic review, meta-analysis and meta-regression of the effect of protein supplementation "
    "on resistance training-induced gains in muscle mass and strength in healthy adults.",
    "lang": ["eng"], "pubtype": ["Journal Article", "Meta-Analysis", "Systematic Review"],
    "articleids": [
        {"idtype": "pubmed", "idtypen": 1, "value": "28698222"},
        {"idtype": "pmc", "idtypen": 8, "value": "PMC5867436"},
        {"idtype": "doi", "idtypen": 3, "value": "10.1136/bjsports-2017-097608"},
    ],
    "references": [{"refsource": "Br J Sports Med. 2020 Oct;54(19):e7.", "reftype": "Erratum in", "pmid": 32943392}],
    "attributes": ["Has Abstract"], "fulljournalname": "British journal of sports medicine",
    "sortpubdate": "2018/03/01 00:00",
}
RETRACTED = {
    "uid": "9500320", "pubdate": "1998 Feb 28", "epubdate": "", "source": "Lancet",
    "title": "Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children.",
    "pubtype": ["Journal Article", "Research Support, Non-U.S. Gov't", "Retracted Publication"],
    "articleids": [{"idtype": "doi", "idtypen": 3, "value": "10.1016/s0140-6736(97)11096-0"}],
    "references": [
        {"refsource": "Lancet. 1998 Feb 28;351(9103):611-2.", "reftype": "Comment in", "pmid": 9500313},
        {"refsource": "Lancet. 2010 Feb 6;375(9713):445.", "reftype": "Retraction in", "pmid": 20137807},
        {"refsource": "BMJ. 2011;343:d6283", "reftype": "Expression of concern in", "pmid": 21971344},
    ],
    "fulljournalname": "Lancet (London, England)", "sortpubdate": "1998/02/28 00:00",
}
CONCERN_RAISED = {
    "uid": "41750847", "pubdate": "2026 Feb 11", "source": "Foods", "pubtype": ["Journal Article", "Review"],
    "title": "Three-Tier Plate, Triple Win: Health, Sustainability, and Equity in the Slovenian Nutrition Guidelines.",
    "articleids": [{"idtype": "doi", "idtypen": 3, "value": "10.3390/foods15040656"}],
    "references": [{"refsource": "Foods. 2026", "reftype": "Expression of concern in", "pmid": 42279794}],
    "fulljournalname": "Foods (Basel, Switzerland)", "sortpubdate": "2026/02/11 00:00",
}
PREPRINT = {
    "uid": "43162484", "pubdate": "2026 Aug 23", "source": "bioRxiv", "pubtype": ["Journal Article", "Preprint"],
    "title": "Dietary sugar type determines the response to protein restriction in females, but not males.",
    "articleids": [{"idtype": "doi", "idtypen": 3, "value": "10.64898/2026.08.18.745207"}], "references": [],
    "fulljournalname": "bioRxiv : the preprint server for biology", "sortpubdate": "2026/08/23 00:00",
}
UNKNOWN_ID = {"uid": "99999999999", "error": "cannot get document summary"}


def esummary(*docs):
    return {
        "header": {"type": "esummary", "version": "0.3"},
        "result": {"uids": [d["uid"] for d in docs], **{d["uid"]: d for d in docs}},
    }


class FakeNcbi:
    """Stands in for httpx.stream: answers by endpoint and records every call."""

    def __init__(self, search=None, summary=None, status=200, exc=None, text=None):
        self.payloads = {"esearch.fcgi": search, "esummary.fcgi": summary}
        self.status, self.exc, self.text = status, exc, text
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, url, **kwargs):
        return contextlib.nullcontext(self.respond(url, **kwargs))

    def respond(self, url, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]
        self.calls.append((endpoint, kwargs["params"]))
        if self.exc:
            raise self.exc
        request = httpx.Request("GET", url, params=kwargs["params"])
        if self.text is not None:
            return httpx.Response(self.status, text=self.text, request=request)
        payload = self.payloads[endpoint]
        # A function answers by request, e.g. a different page of ids for each retstart.
        payload = payload(kwargs["params"]) if callable(payload) else payload
        return httpx.Response(self.status, json=payload, request=request)

    def params(self, endpoint):
        return [params for name, params in self.calls if name == endpoint]


class FakeClock:
    """Replaces the `time` module inside evidence.py: time only moves when a test or a sleep moves it."""

    def __init__(self):
        self.now = 100.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """No real waiting, no NCBI settings from the machine, and a fresh rate-limit clock for every test."""
    for name in ("NCBI_TOOL", "NCBI_EMAIL", "NCBI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(evidence, "_last_request_at", float("-inf"))
    fake = FakeClock()
    monkeypatch.setattr(evidence, "time", fake)
    return fake


def use(monkeypatch, **kwargs) -> FakeNcbi:
    fake = FakeNcbi(**kwargs)
    monkeypatch.setattr(evidence.httpx, "stream", fake)
    return fake


def paper(**overrides) -> dict:
    base = {
        "pmid": "1", "title": "Protein intake and muscle mass: a meta-analysis.", "journal": "Sports medicine",
        "year": 2024, "published": "2024-05-01", "publication_types": ["Journal Article", "Meta-Analysis"],
        "doi": None, "url": "https://pubmed.ncbi.nlm.nih.gov/1/", "retracted": False, "expression_of_concern": False,
    }
    return {**base, **overrides}


# --- search ------------------------------------------------------------------------------------------
def test_search_asks_for_the_topic_filtered_by_type_and_date_window(monkeypatch):
    fake = use(monkeypatch, search=ESEARCH, summary=esummary(MORTON, RETRACTED))
    papers = search_new_papers("protein_intake")
    (search,) = fake.params("esearch.fcgi")
    assert search["term"].startswith(f"({evidence.TOPICS['protein_intake']}) AND ")
    assert "(systematic review[pt] OR meta-analysis[pt] OR practice guideline[pt] OR guideline[pt])" in search["term"]
    assert "NOT (animals[mh] NOT humans[mh])" in search["term"]
    assert search["datetype"] == "edat" and search["reldate"] == 7
    assert search["db"] == "pubmed" and search["retmode"] == "json" and search["retmax"] == evidence.MAX_RESULTS
    assert fake.params("esummary.fcgi")[0]["id"] == "28698222,9500320"
    assert [p["pmid"] for p in papers] == ["28698222", "9500320"]


def test_search_uses_the_requested_number_of_days(monkeypatch):
    fake = use(monkeypatch, search=ESEARCH_EMPTY)
    search_new_papers("fibre", days=30)
    assert fake.params("esearch.fcgi")[0]["reldate"] == 30


def test_search_with_no_matches_returns_nothing_and_skips_the_summary_call(monkeypatch):
    fake = use(monkeypatch, search=ESEARCH_EMPTY)
    assert search_new_papers("fibre") == []
    assert fake.params("esummary.fcgi") == []


def test_every_advice_area_has_a_topic():
    assert set(evidence.TOPICS) == {
        "protein_intake", "energy_deficit", "energy_surplus", "dietary_fat", "fibre", "hydration",
        "training_volume", "training_frequency", "training_progression", "youth_training", "youth_dieting",
        "adherence",
    }


def paged_search(all_ids):
    """Answers esearch like NCBI: the page at `retstart`, plus the total count."""
    def answer(params):
        page = all_ids[params["retstart"] : params["retstart"] + params["retmax"]]
        return {"esearchresult": {"count": str(len(all_ids)), "idlist": page}}
    return answer


def summaries_for_any_id(params):
    return esummary(*({**MORTON, "uid": uid} for uid in params["id"].split(",")))


def test_search_pages_until_every_reported_match_is_read(monkeypatch, caplog):
    monkeypatch.setattr(evidence, "MAX_RESULTS", 2)
    all_ids = [str(n) for n in range(1, 6)]
    fake = use(monkeypatch, search=paged_search(all_ids), summary=summaries_for_any_id)
    with caplog.at_level("WARNING", logger="evidence"):
        papers = search_new_papers("protein_intake")
    assert [p["pmid"] for p in papers] == all_ids
    assert [s["retstart"] for s in fake.params("esearch.fcgi")] == [0, 2, 4]
    assert "result cap" not in caplog.text


def test_search_does_not_ask_for_a_page_past_the_last_one(monkeypatch):
    monkeypatch.setattr(evidence, "MAX_RESULTS", 2)
    fake = use(monkeypatch, search=paged_search(["1", "2", "3", "4"]), summary=summaries_for_any_id)
    assert len(search_new_papers("protein_intake")) == 4
    assert [s["retstart"] for s in fake.params("esearch.fcgi")] == [0, 2]


def test_a_search_that_read_everything_is_not_marked_truncated(monkeypatch):
    use(monkeypatch, search=ESEARCH, summary=esummary(MORTON, RETRACTED))
    assert search_new_papers("protein_intake").truncated is False


def test_search_stops_at_the_hard_cap_and_says_so(monkeypatch, caplog):
    monkeypatch.setattr(evidence, "MAX_RESULTS", 2)
    monkeypatch.setattr(evidence, "MAX_TOTAL_RESULTS", 4)
    fake = use(monkeypatch, search=paged_search([str(n) for n in range(1, 10)]), summary=summaries_for_any_id)
    with caplog.at_level("WARNING", logger="evidence"):
        papers = search_new_papers("protein_intake")
    assert [p["pmid"] for p in papers] == ["1", "2", "3", "4"]
    assert len(fake.params("esearch.fcgi")) == 2
    assert "result cap" in caplog.text
    assert papers.truncated is True  # the caller can record it; a log line alone is easy to miss


def test_search_stops_on_an_empty_page_and_drops_ids_repeated_across_pages(monkeypatch):
    monkeypatch.setattr(evidence, "MAX_RESULTS", 2)
    pages = {0: ["1", "2"], 2: ["2", "3"], 4: []}  # the result set shifted, then shrank

    def search(params):
        return {"esearchresult": {"count": "9", "idlist": pages[params["retstart"]]}}

    fake = use(monkeypatch, search=search, summary=summaries_for_any_id)
    assert [p["pmid"] for p in search_new_papers("protein_intake")] == ["1", "2", "3"]
    assert len(fake.params("esearch.fcgi")) == 3


@pytest.mark.parametrize("kwargs", [{"topic": "astrology"}, {"topic": "fibre", "days": 0}])
def test_search_rejects_bad_arguments_before_calling_ncbi(monkeypatch, kwargs):
    fake = use(monkeypatch, search=ESEARCH)
    with pytest.raises(ValueError):
        search_new_papers(**kwargs)
    assert fake.calls == []


# --- parsing -----------------------------------------------------------------------------------------
def test_parses_a_summary_into_metadata_and_links_only(monkeypatch):
    use(monkeypatch, summary=esummary(MORTON))
    assert fetch_papers(["28698222"]) == [{
        "pmid": "28698222",
        "title": MORTON["title"],
        "journal": "British journal of sports medicine",
        "year": 2018,
        "published": "2018-03-01",
        "publication_types": ["Journal Article", "Meta-Analysis", "Systematic Review"],
        "doi": "10.1136/bjsports-2017-097608",
        "url": "https://pubmed.ncbi.nlm.nih.gov/28698222/",
        "retracted": False,
        "expression_of_concern": False,
    }]


def test_parses_retraction_and_expression_of_concern_status(monkeypatch):
    use(monkeypatch, summary=esummary(RETRACTED, CONCERN_RAISED))
    retracted, concern = fetch_papers([9500320, 41750847])
    assert (retracted["retracted"], retracted["expression_of_concern"]) == (True, True)
    assert (concern["retracted"], concern["expression_of_concern"]) == (False, True)


def test_a_retraction_reference_alone_marks_the_paper_retracted(monkeypatch):
    doc = {**RETRACTED, "pubtype": ["Journal Article"]}
    use(monkeypatch, summary=esummary(doc))
    assert fetch_papers(["9500320"])[0]["retracted"] is True


def test_sparse_summary_still_parses(monkeypatch):
    use(monkeypatch, summary=esummary({"uid": "5", "title": "Fish &amp; chips ", "source": "J Food"}))
    assert fetch_papers(["5"]) == [{
        "pmid": "5", "title": "Fish & chips", "journal": "J Food", "year": None, "published": None,
        "publication_types": [], "doi": None, "url": "https://pubmed.ncbi.nlm.nih.gov/5/",
        "retracted": False, "expression_of_concern": False,
    }]


@pytest.mark.parametrize("field", ["pubdate", "sortpubdate"])
def test_digits_that_are_not_ascii_are_not_read_as_a_date(monkeypatch, field):
    # "²⁰²⁴".isdigit() is True but int("²⁰²⁴") raises.
    use(monkeypatch, summary=esummary({"uid": "1", field: "²⁰²⁴/01/01 00:00"}))
    (parsed,) = fetch_papers(["1"])
    assert parsed["year"] is None and parsed["published"] is None


def test_ids_ncbi_does_not_know_are_left_out_with_a_warning(monkeypatch, caplog):
    use(monkeypatch, summary=esummary(MORTON, UNKNOWN_ID))
    with caplog.at_level("WARNING", logger="evidence"):
        papers = fetch_papers(["28698222", "99999999999"])
    assert [p["pmid"] for p in papers] == ["28698222"]
    assert "99999999999" in caplog.text


@pytest.mark.parametrize("summary", [
    {"result": {"uids": []}},  # an empty answer
    # An outage that answers every id with an error:
    esummary({"uid": "28698222", "error": "Backend failed to respond"}, {"uid": "2", "error": "Backend failed to respond"}),
], ids=["empty", "every-id-an-error"])
def test_a_lookup_that_answers_for_nothing_is_a_failure_not_missing_papers(monkeypatch, summary):
    use(monkeypatch, summary=summary)
    with pytest.raises(EvidenceSourceError, match="answered for none of the 2 ids"):
        fetch_papers(["28698222", "2"])


@pytest.mark.parametrize("second", [[{"uid": "2", "error": "Backend failed\nFORGED log line"}], []], ids=["an-error", "left-out"])
def test_an_id_ncbi_returns_nothing_for_is_left_out_and_does_not_sink_the_rest(monkeypatch, caplog, second):
    use(monkeypatch, summary=esummary(MORTON, *second))
    with caplog.at_level("WARNING", logger="evidence"):
        papers = fetch_papers(["28698222", "2"])
    assert [p["pmid"] for p in papers] == ["28698222"]
    assert "['2']" in caplog.text
    assert "FORGED" not in caplog.text  # only the ids asked for are logged, not text from the answer


def test_fetch_dedupes_ids_and_splits_large_requests(monkeypatch):
    monkeypatch.setattr(evidence, "SUMMARY_BATCH_SIZE", 2)
    fake = use(monkeypatch, summary=summaries_for_any_id)
    fetch_papers(["1", 2, "1", " 3 "])
    assert [p["id"] for p in fake.params("esummary.fcgi")] == ["1,2", "3"]


def test_fetch_with_no_ids_makes_no_request(monkeypatch):
    fake = use(monkeypatch)
    assert fetch_papers([]) == []
    assert fake.calls == []


def test_fetch_rejects_non_numeric_ids(monkeypatch):
    fake = use(monkeypatch)
    with pytest.raises(ValueError):
        fetch_papers(["123", "12 OR 1=1"])
    with pytest.raises(ValueError):
        fetch_papers(["²"])  # str.isdigit() says yes; NCBI and int() say no
    assert fake.calls == []


# --- failures ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("kwargs", [
    {"status": 503, "search": {}},
    {"status": 429, "search": {"error": "API rate limit exceeded"}},
    {"exc": httpx.ConnectTimeout("timeout")},
    {"text": "<html>Service unavailable</html>"},
    {"search": ["not", "an", "object"]},
    {"search": {"error": "API rate limit exceeded"}},
    {"search": {"esearchresult": {"ERROR": "Invalid db name"}}},
    {"search": {"esearchresult": None}},
    {"search": {"esearchresult": {"count": "many", "idlist": ["1"]}}},
    {"search": {"esearchresult": {"count": "²", "idlist": ["1"]}}},
    # A malformed id is the source's failure, not a ValueError from our own id check:
    {"search": {"esearchresult": {"count": "2", "idlist": ["28698222", "12ab"]}}},
    {"search": {"esearchresult": {"count": "1", "idlist": ["1" * 17]}}},
    # 200 with a reduced id list because part of the query was not understood:
    {"search": {"esearchresult": {"idlist": [], "errorlist": {"phrasesnotfound": ["protien"], "fieldsnotfound": []}}}},
    {"search": {"esearchresult": {"idlist": ["1"], "errorlist": {"phrasesnotfound": [], "fieldsnotfound": ["ptt"]}}}},
    {"search": {"esearchresult": {"idlist": [], "errorlist": ["x"]}}},
    {"search": ESEARCH, "summary": {"result": {"uids": ["²"], "²": {"uid": "²"}}}},
    {"search": ESEARCH, "summary": {"header": {}}},
    {"search": ESEARCH, "summary": {"result": {"uids": ["1"]}}},
    {"search": ESEARCH, "summary": {"result": {"uids": ["1"], "1": {"title": "no uid"}}}},
    {"search": ESEARCH, "summary": {"result": {"uids": ["1"], "1": {"uid": "1", "references": ["bad"]}}}},
])
def test_network_and_malformed_responses_raise_evidence_source_error(monkeypatch, kwargs):
    use(monkeypatch, **kwargs)
    with pytest.raises(EvidenceSourceError):
        search_new_papers("protein_intake")


class SlowBody(httpx.SyncByteStream):
    """A body that arrives a little at a time, each piece inside the per-read timeout."""

    def __init__(self, clock, seconds_per_chunk):
        self.clock, self.seconds_per_chunk = clock, seconds_per_chunk

    def __iter__(self):
        for piece in (b'{"esearchresult": ', b'{"count": "0", ', b'"idlist": []}}'):
            self.clock.now += self.seconds_per_chunk
            yield piece


@pytest.mark.parametrize("seconds_per_chunk, gives_up", [(1, False), (evidence.REQUEST_DEADLINE_SECONDS, True)])
def test_a_response_that_trickles_in_is_given_up_on_at_the_overall_deadline(monkeypatch, clock, seconds_per_chunk, gives_up):
    def stream(method, url, **kwargs):
        request = httpx.Request("GET", url, params=kwargs["params"])
        return contextlib.nullcontext(httpx.Response(200, stream=SlowBody(clock, seconds_per_chunk), request=request))

    monkeypatch.setattr(evidence.httpx, "stream", stream)
    if gives_up:
        with pytest.raises(EvidenceSourceError, match="ReadTimeout"):
            search_new_papers("fibre")
    else:
        assert search_new_papers("fibre") == []


def test_a_response_that_was_slow_to_start_counts_against_the_same_deadline(monkeypatch, clock):
    def stream(method, url, **kwargs):
        clock.now += evidence.REQUEST_DEADLINE_SECONDS + 1  # connecting and the headers took this long
        request = httpx.Request("GET", url, params=kwargs["params"])
        return contextlib.nullcontext(httpx.Response(200, json=ESEARCH_EMPTY, request=request))

    monkeypatch.setattr(evidence.httpx, "stream", stream)
    with pytest.raises(EvidenceSourceError, match="ReadTimeout"):
        search_new_papers("fibre")


def test_a_response_larger_than_any_real_one_is_refused(monkeypatch):
    use(monkeypatch, search=ESEARCH_EMPTY)
    assert search_new_papers("fibre") == []
    monkeypatch.setattr(evidence, "MAX_RESPONSE_BYTES", 20)
    with pytest.raises(EvidenceSourceError, match="sent more than 20 bytes"):
        search_new_papers("fibre")


def test_an_empty_errorlist_is_not_an_error(monkeypatch):
    clean = {"esearchresult": {"idlist": [], "errorlist": {"phrasesnotfound": [], "fieldsnotfound": []}}}
    use(monkeypatch, search=clean)
    assert search_new_papers("protein_intake") == []


def test_ncbi_error_text_is_passed_on(monkeypatch):
    use(monkeypatch, search={"error": "API rate limit exceeded"})
    with pytest.raises(EvidenceSourceError, match="API rate limit exceeded"):
        search_new_papers("protein_intake")


def test_a_batch_of_ids_ncbi_does_not_know_is_left_out(monkeypatch, caplog):
    use(monkeypatch, summary={"esummaryresult": ["Invalid uid 1 at position=0"]})
    with caplog.at_level("WARNING", logger="evidence"):
        assert fetch_papers(["1"]) == []
    assert "no summary" in caplog.text


def test_the_api_key_is_redacted_from_httpx_request_logs_at_any_level(caplog):
    import logging

    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&api_key=s3cret-key&retmode=json"
    with caplog.at_level("DEBUG", logger="httpx"):  # as if the app had turned request logging on
        logging.getLogger("httpx").info('HTTP Request: %s %s "%s"', "GET", url, "HTTP/1.1 200 OK")
    assert "s3cret-key" not in caplog.text
    assert "api_key=REDACTED&retmode=json" in caplog.text


def test_any_other_esummary_error_is_a_failure_not_an_empty_result(monkeypatch):
    use(monkeypatch, summary={"esummaryresult": ["Invalid db name specified: pubmedx"]})
    with pytest.raises(EvidenceSourceError, match="Invalid db name"):
        fetch_papers(["1"])
    use(monkeypatch, search=ESEARCH, summary={"esummaryresult": []})
    with pytest.raises(EvidenceSourceError):
        search_new_papers("protein_intake")
    # One real error among "unknown id" messages is still an error: every message must be the benign one.
    use(monkeypatch, summary={"esummaryresult": ["Invalid uid 1 at position=0", "Database is down"]})
    with pytest.raises(EvidenceSourceError, match="Database is down"):
        fetch_papers(["1", "2"])
    use(monkeypatch, summary={"esummaryresult": 5})
    with pytest.raises(EvidenceSourceError):
        fetch_papers(["1"])


def test_a_single_string_reply_about_an_unknown_id_is_read_as_one_message(monkeypatch, caplog):
    use(monkeypatch, summary={"esummaryresult": "Invalid uid 1 at position=0"})
    with caplog.at_level("WARNING", logger="evidence"):
        assert fetch_papers(["1"]) == []


def test_a_malformed_httpx_log_call_cannot_break_a_request(caplog):
    import logging

    with caplog.at_level("DEBUG", logger="httpx"):
        logging.getLogger("httpx").info("HTTP Request: %s %s api_key=s3cret-key", "only-one-argument")
    assert "s3cret-key" not in caplog.text


def test_preview_script_keeps_going_past_a_failed_topic(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("preview", Path(evidence.__file__).parent / "scripts" / "preview_new_papers.py")
    preview = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preview)
    first = next(iter(evidence.TOPICS))

    def search(topic, *, days):
        if topic == first:
            raise EvidenceSourceError("timeout")
        return []

    monkeypatch.setattr(evidence, "search_new_papers", search)
    monkeypatch.setattr(preview.sys, "argv", ["preview_new_papers.py"])
    assert preview.main() == 1
    printed = capsys.readouterr().out
    assert f"{first}: FAILED: timeout" in printed
    assert all(topic in printed for topic in evidence.TOPICS)


def test_errors_never_carry_the_api_key(monkeypatch, caplog):
    monkeypatch.setenv("NCBI_API_KEY", "s3cret-key")
    use(monkeypatch, status=500, search={})
    with caplog.at_level("WARNING", logger="evidence"), pytest.raises(EvidenceSourceError) as raised:
        search_new_papers("protein_intake")
    assert "HTTP 500" in str(raised.value)
    assert "s3cret-key" not in str(raised.value) + caplog.text
    assert raised.value.__cause__ is None


# --- request etiquette ---------------------------------------------------------------------------------
def test_sends_default_tool_and_email_and_no_api_key(monkeypatch):
    fake = use(monkeypatch, summary=esummary(MORTON))
    fetch_papers(["28698222"])
    params = fake.calls[0][1]
    assert params["tool"] == evidence.DEFAULT_TOOL and params["email"] == evidence.DEFAULT_EMAIL
    assert "api_key" not in params


def test_tool_email_and_api_key_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("NCBI_TOOL", "my-tool")
    monkeypatch.setenv("NCBI_EMAIL", "dev@example.org")
    monkeypatch.setenv("NCBI_API_KEY", "abc123")
    fake = use(monkeypatch, search=ESEARCH, summary=summaries_for_any_id)
    search_new_papers("protein_intake")
    assert all((p["tool"], p["email"], p["api_key"]) == ("my-tool", "dev@example.org", "abc123") for _, p in fake.calls)


@pytest.mark.parametrize("api_key, max_per_second", [(None, 3), ("abc123", 10)])
def test_requests_are_spaced_to_stay_under_the_ncbi_limit(monkeypatch, clock, api_key, max_per_second):
    if api_key:
        monkeypatch.setenv("NCBI_API_KEY", api_key)
    monkeypatch.setattr(evidence, "SUMMARY_BATCH_SIZE", 1)
    use(monkeypatch, search=ESEARCH, summary=summaries_for_any_id)
    search_new_papers("protein_intake")  # three requests back to back: esearch, then one esummary per id
    assert clock.slept == [pytest.approx(1 / max_per_second)] * 2


def test_no_wait_when_the_previous_request_was_long_ago(monkeypatch, clock):
    use(monkeypatch, summary=esummary(MORTON))
    fetch_papers(["28698222"])
    clock.now += 5
    fetch_papers(["28698222"])
    assert clock.slept == []


# --- screening ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("publication_types, tier", [
    (["Journal Article", "Practice Guideline"], "guideline"),
    (["Guideline"], "guideline"),
    (["Journal Article", "Meta-Analysis"], "meta_analysis"),
    (["Network Meta-Analysis"], "meta_analysis"),
    (["Journal Article", "Systematic Review"], "systematic_review"),
    (["Systematic Review", "Meta-Analysis"], "meta_analysis"),
    (["Systematic Review", "Meta-Analysis", "Practice Guideline"], "guideline"),
])
def test_screen_accepts_the_three_tiers_and_picks_the_strongest(publication_types, tier):
    assert screen(paper(publication_types=publication_types)) == {"accepted": True, "tier": tier, "reasons": []}


@pytest.mark.parametrize("overrides, reason", [
    ({"retracted": True}, evidence.REASON_RETRACTED),
    ({"publication_types": ["Meta-Analysis", "Retracted Publication"]}, evidence.REASON_RETRACTED),
    ({"expression_of_concern": True}, evidence.REASON_CONCERN),
    ({"publication_types": ["Meta-Analysis", "Retraction of Publication"]}, evidence.REASON_NOTICE),
    ({"publication_types": ["Meta-Analysis", "Retraction Notice"]}, evidence.REASON_NOTICE),
    ({"publication_types": ["Meta-Analysis", "Expression of Concern"]}, evidence.REASON_NOTICE),
    ({"publication_types": ["Meta-Analysis", "Preprint"]}, evidence.REASON_PREPRINT),
    ({"journal": "medRxiv : the preprint server for health sciences"}, evidence.REASON_PREPRINT),
    ({"publication_types": ["Journal Article", "Review"]}, evidence.REASON_TYPE),
    ({"publication_types": ["Randomized Controlled Trial"]}, evidence.REASON_TYPE),
    ({"publication_types": []}, evidence.REASON_TYPE),
    ({"title": "Protein restriction in mice: a meta-analysis."}, evidence.REASON_ANIMAL),
    ({"title": "High-fat diet-induced obesity in RATS."}, evidence.REASON_ANIMAL),
    ({"title": "Leucine and muscle protein synthesis in vitro: a systematic review."}, evidence.REASON_ANIMAL),
    ({"title": "Creatine in animal models of sarcopenia."}, evidence.REASON_ANIMAL),
    ({"publication_types": ["Meta-Analysis", "Clinical Trial, Veterinary"]}, evidence.REASON_ANIMAL),
    ({"journal": None}, evidence.REASON_NO_JOURNAL),
    ({"journal": "   "}, evidence.REASON_NO_JOURNAL),
])
def test_screen_rejects_with_the_matching_reason(overrides, reason):
    assert screen(paper(**overrides)) == {"accepted": False, "tier": None, "reasons": [reason]}


@pytest.mark.parametrize("title", [
    "Protein intake in adults: a meta-analysis.",
    "Hydration strategies for athletes.",  # "rat" inside a word is not an animal
    "Moderate deficits and micronutrient status.",
])
def test_screen_does_not_mistake_ordinary_words_for_animals(title):
    assert screen(paper(title=title))["accepted"] is True


def test_screen_lists_every_failed_rule():
    result = screen({"title": "A study in mice", "publication_types": ["Preprint"], "retracted": True})
    assert result["accepted"] is False and result["tier"] is None
    assert result["reasons"] == [
        evidence.REASON_RETRACTED, evidence.REASON_PREPRINT, evidence.REASON_TYPE,
        evidence.REASON_ANIMAL, evidence.REASON_NO_JOURNAL,
    ]


def test_screen_handles_an_empty_record_and_real_parsed_records(monkeypatch):
    assert screen({})["accepted"] is False
    use(monkeypatch, summary=esummary(MORTON, RETRACTED, CONCERN_RAISED, PREPRINT))
    results = [screen(p) for p in fetch_papers(["28698222", "9500320", "41750847", "43162484"])]
    assert [r["accepted"] for r in results] == [True, False, False, False]
    assert results[0]["tier"] == "meta_analysis"
    assert evidence.REASON_RETRACTED in results[1]["reasons"]
    assert evidence.REASON_CONCERN in results[2]["reasons"]
    assert evidence.REASON_PREPRINT in results[3]["reasons"]


def test_screen_does_not_change_the_paper():
    original = paper(publication_types=["Preprint"])
    before = copy.deepcopy(original)
    screen(original)
    assert original == before


# --- ranking -----------------------------------------------------------------------------------------
def test_rank_orders_by_tier_then_recency_then_pmid_and_drops_rejected():
    papers = [
        paper(pmid="10", publication_types=["Systematic Review"], published="2026-01-01"),
        paper(pmid="11", publication_types=["Meta-Analysis"], published="2020-01-01"),
        paper(pmid="12", publication_types=["Meta-Analysis"], published="2025-06-30"),
        paper(pmid="13", publication_types=["Practice Guideline"], published=None, year=2009),
        paper(pmid="14", publication_types=["Meta-Analysis"], published="2025-06-30"),
        paper(pmid="15", publication_types=["Meta-Analysis"], published=None, year=2025),
        paper(pmid="16", publication_types=["Meta-Analysis"], retracted=True, published="2026-12-01"),
        paper(pmid="17", publication_types=["Review"], published="2026-12-01"),
    ]
    before = copy.deepcopy(papers)
    ranked = rank(papers)
    assert [p["pmid"] for p in ranked] == ["13", "14", "12", "15", "11", "10"]
    assert [p["tier"] for p in ranked] == ["guideline"] + ["meta_analysis"] * 4 + ["systematic_review"]
    assert rank(reversed(papers)) == ranked
    assert papers == before and "tier" not in papers[0]


def test_rank_of_nothing_is_nothing():
    assert rank([]) == []
