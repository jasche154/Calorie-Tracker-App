"""Check every source cited in data/guidelines.json against NCBI and save what NCBI returned.

Run from backend/:  venv/Scripts/python scripts/verify_guideline_sources.py
Writes data/guideline_sources_verified.json and exits 1 if a PMID is unknown, retracted, or its
title, year or tier does not match what guidelines.json records. Needs network access.
"""

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import evidence
import guidelines

VERIFIED_PATH = guidelines.GUIDELINES_PATH.with_name("guideline_sources_verified.json")


def find_problems(records: list[dict], papers: dict[str, dict]) -> list[str]:
    problems = []
    for record in records:
        for source in record["sources"]:
            where = f"{record['key']} / PMID {source['pmid']}"
            paper = papers.get(source["pmid"])
            if paper is None:
                problems.append(f"{where}: NCBI has no such record")
                continue
            if paper["retracted"] or paper["expression_of_concern"]:
                problems.append(f"{where}: retracted or under an expression of concern")
            if (paper["title"], paper["year"]) != (source["title"], source["year"]):
                problems.append(f"{where}: NCBI says {paper['title']!r} ({paper['year']})")
            if not guidelines.source_tier_matches(source["tier"], paper["title"], paper["publication_types"]):
                problems.append(f"{where}: tier {source['tier']!r} not supported by {paper['publication_types']}")
    return problems


def main() -> int:
    records = guidelines.load_guidelines()
    pmids = sorted({source["pmid"] for record in records for source in record["sources"]}, key=int)
    papers = {paper["pmid"]: paper for paper in evidence.fetch_papers(pmids)}
    verified = {
        "source": "NCBI E-utilities esummary (PubMed). Courtesy of the U.S. National Library of Medicine.",
        "verified_on": date.today().isoformat(),
        "papers": papers,
    }
    VERIFIED_PATH.write_text(json.dumps(verified, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    problems = find_problems(records, papers)
    for problem in problems:
        print("MISMATCH", problem)
    print(f"{len(papers)} of {len(pmids)} sources found, {len(problems)} problems -> {VERIFIED_PATH.name}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
