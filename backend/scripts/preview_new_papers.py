"""Dry run of the weekly refresh: search every topic, screen, and print what would be accepted.

Run from backend/:  venv/Scripts/python scripts/preview_new_papers.py [days]
Stores nothing. Needs network access.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import evidence


def main() -> int:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else evidence.DEFAULT_DAYS
    for topic in evidence.TOPICS:
        found = evidence.search_new_papers(topic, days=days)
        accepted = evidence.rank(found)
        print(f"\n{topic}: {len(found)} found in the last {days} days, {len(accepted)} accepted")
        for paper in accepted:
            print(f"  [{paper['tier']}] {paper['published']} {paper['title'][:100]} {paper['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
