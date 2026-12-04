"""Smoke-check the frozen reading library before importing into the demo."""
from __future__ import annotations

import json
import random
import re
from collections import Counter
from urllib.parse import urlparse

from ingest.analyze import TOPICS
from ingest.common import DATA, text_words

SOURCES = {
    "frym": ("kids.frontiersin.org", "CC BY 4.0", 60),
    "globalvoices": ("globalvoices.org", "CC BY 3.0", 40),
    "simplewiki": ("simple.wikipedia.org", "CC BY-SA 4.0", 200),
}


def main():
    rows = [json.loads(line) for line in (DATA / "readings.jsonl").read_text(encoding="utf-8").splitlines()]
    ids = {row["id"] for row in rows}
    assert len(ids) == len(rows), "Duplicate reading ids"
    totals = Counter(row["source"] for row in rows)
    for source, (_, _, minimum) in SOURCES.items():
        assert totals[source] >= minimum, f"{source}: need at least {minimum} readings"
    for row in rows:
        hostname, license, _ = SOURCES[row["source"]]
        assert urlparse(row["source_url"]).scheme == "https" and urlparse(row["source_url"]).hostname == hostname
        assert row["license"] == license and row["author"] and row["attribution"]
        assert 1 <= row["part"] <= row["parts"]
        assert row["topic"] in TOPICS and row["cefr_level"] in ("A2", "B1", "B2", "C1")
        paragraphs = row["paragraphs"]
        assert 150 <= sum(map(text_words, paragraphs)) <= 500
        assert all(not re.search(r"</?[a-z][^>]*>", p, re.I) for p in paragraphs), row["id"]
        assert len(row["spans"]) == sum(row["lemma_counts"].values())
        for span in row["spans"]:
            text = paragraphs[span["paragraph"]][span["start"]:span["end"]]
            assert text.isalpha() and (text in span["sentence"]), span
    print(f"Validated {len(rows)} readings with licensing metadata and {sum(len(row['spans']) for row in rows)} lemma spans.")
    for row in random.Random(417).sample(rows, 10):
        print(row["id"], row["title"], "—", row["paragraphs"][0][:170])


if __name__ == "__main__":
    main()
