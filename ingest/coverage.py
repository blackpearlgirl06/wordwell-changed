"""Produce auditable word and reading coverage from the actual corpus index."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from ingest.common import DATA, ROOT

EXAMPLE_WORDS = (
    "maintain", "establish", "significant", "allocate", "consequence", "approach", "influence",
    "observe", "develop", "support", "process", "research", "curious", "discover", "habit",
    "attention", "brain", "memory", "technology", "health", "exercise",
)


def report(data: list[dict], words: list[str], destination: Path):
    rows = Counter()
    for reading in data:
        for word in words:
            count = reading["lemma_counts"].get(word, 0)
            if count:
                rows[(word, reading["topic"], reading["cefr_level"], "occurs")] += 1
            if count >= 2:
                rows[(word, reading["topic"], reading["cefr_level"], "repeats")] += 1
    with destination.open("w", newline="", encoding="utf-8") as outfile:
        columns = ("word", "topic", "level", "readings_with_word", "readings_with_word_twice")
        writer = csv.writer(outfile)
        writer.writerow(columns)
        for word in words:
            entries = sorted((topic, level) for w, topic, level, metric in rows if w == word and metric == "occurs")
            if not entries:
                writer.writerow((word, "", "", 0, 0))
            for topic, level in entries:
                writer.writerow((word, topic, level, rows[(word, topic, level, "occurs")], rows[(word, topic, level, "repeats")]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-words", action="store_true", help="Also report all words in the gloss dictionary.")
    args = parser.parse_args()
    data = [json.loads(line) for line in (DATA / "readings.jsonl").read_text(encoding="utf-8").splitlines()]
    words = list(EXAMPLE_WORDS)
    dictionary = ROOT / "backend" / "meanings.json"
    if args.candidate_words and dictionary.exists():
        words.extend(json.loads(dictionary.read_text(encoding="utf-8")))
    report(data, list(dict.fromkeys(words)), DATA / "coverage.csv")


if __name__ == "__main__":
    main()
