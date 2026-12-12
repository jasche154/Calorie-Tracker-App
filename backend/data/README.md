# Evidence library data

## What this is

The evidence library keeps the numbers the app gives people (protein per kg, calorie floors, weekly sets and so on) next to the research they rest on, and finds new high-level research on the same topics.

- `guidelines.json`: one record per number, with the value the code uses, hard safety bounds (`safe_min`, `safe_max`), a short plain-language summary and its sources. It is hand-curated. A test fails if a value drifts from the matching constant in `calculator.py`.
- `guideline_sources_verified.json`: what NCBI returned for every cited PMID (title, journal, year, publication types, DOI, link) on the date in `verified_on`. A test fails if a cited title, year or tier does not match this file.
- `../evidence.py`: searches PubMed for new guidelines, meta-analyses and systematic reviews per topic, and screens them by rule.
- `../guidelines.py`: loads the records. `propose_update()` is the only gate for changing a value and refuses anything outside the safe bounds.

## What this is not

- **Not fact-checking.** `evidence.screen()` looks at a paper's type and status only: is it a guideline, meta-analysis or systematic review, in a journal, about humans, not a preprint, not retracted or under an expression of concern. It does not read or judge findings. An accepted paper can still be wrong, weak or off-topic.
- **Not automatic advice.** Nothing here changes a guideline value on its own. New papers are candidates for a person (or a later, separately reviewed step) to look at.
- **Not a copy of PubMed.** Only metadata and links are stored (PMID, title, journal, year, publication types, DOI, URL). Abstract text is never stored or returned, because abstracts can be publisher copyright.
- **Not medical advice.** The summaries are general guidance for healthy adults unless a record says otherwise. Records with `"evidence": "convention"` are rules of thumb with no cited source.

Known limits: animal studies are spotted from title words only; the search is limited to English-language records; NLM can add a publication type some days after a record appears, so a weekly job should search a wider window (for example 30 days) and de-duplicate by PMID; records with `"constant": null` (the under-18 no-deficit rule and every training number) are not used or enforced by any code yet; in particular `calculator.py` does not yet refuse a deficit for someone under 18.

## Credit

Citation data comes from PubMed through the NCBI E-utilities, courtesy of the U.S. National Library of Medicine. NLM does not endorse this app or the guidance in it. See the [NCBI usage policies](https://www.ncbi.nlm.nih.gov/home/about/policies/).

Requests are limited to 3 per second (10 with a key) and identify themselves with `tool` and `email` parameters. Set these environment variables for real use:

| Variable | Purpose | Default |
| --- | --- | --- |
| `NCBI_TOOL` | name of this app, as NCBI asks | `calorie-tracker-evidence` |
| `NCBI_EMAIL` | contact address NCBI can use before blocking a misbehaving client | `noreply@example.com` |
| `NCBI_API_KEY` | optional, raises the limit to 10 requests per second | not set |

## Re-running the scripts

Both need network access and are run from `backend/` with the project venv.

```bash
# Re-check every cited PMID against NCBI and rewrite guideline_sources_verified.json.
# Exits 1 and prints MISMATCH lines if a source is unknown, retracted, or its title, year or tier changed.
venv/Scripts/python scripts/verify_guideline_sources.py

# Dry run of the weekly refresh: search every topic and print what screening would accept. Stores nothing.
venv/Scripts/python scripts/preview_new_papers.py 30   # 30 = days to look back, default 7
```

Run the first script after editing the sources in `guidelines.json`, then commit both JSON files together.
