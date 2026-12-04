"""Build searchable lemma features and highlight spans for the frozen corpus."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from functools import lru_cache

from ingest.common import DATA, WORD

SOURCES = ("simplewiki", "frym", "globalvoices")
TOPICS = ("Psychology", "Health", "Technology", "Business", "Science", "Sports")
DEMO_TOPICS = {topic.casefold(): topic for topic in TOPICS}
ROUGH_STOP = set(("the a an and be with of i in to for is it this you are at he she he was were has have as that how why what when where who while all can will from not do by or had they his her its most some also which we their our out then on these those but more very up so your me there one two than into if may only many using being over each time other after would could about".split()))
ROUGH_FORMS = {
    "maintained": "maintain", "maintaining": "maintain", "maintains": "maintain",
    "approaching": "approach", "approached": "approach", "approaches": "approach",
    "established": "establish", "establishing": "establish", "establishes": "establish",
    "allocating": "allocate", "allocated": "allocate", "allocates": "allocate",
    "consequences": "consequence", "influenced": "influence", "influencing": "influence", "influences": "influence",
    "discovered": "discover", "discovering": "discover", "discovers": "discover", "habits": "habit",
}
SENTENCES = re.compile(r"[^.!?]+[.!?]*")
ANALYSIS_VERSION = "2026-12-04-v2"


def features(level_length: float, rare_share: float) -> str:
    # A reading estimate from sentence complexity and vocabulary frequency.
    score = level_length + 70 * rare_share
    if score < 18.0:
        return "A2"
    if score < 24.0:
        return "B1"
    if score < 33.0:
        return "B2"
    return "C1"


def analyze(records: list[dict], fallback: bool = False):
    if not fallback:
        import spacy
        from wordfreq import zipf_frequency

        nlp = spacy.load("en_core_web_sm", disable=["ner"])
        rarity = lru_cache(maxsize=50000)(lambda word: zipf_frequency(word, "en") < 4.0)
    else:
        nlp = None
        rarity = lambda word: len(word) >= 8

    paragraphs = [paragraph for item in records for paragraph in item["paragraphs"]]
    docs = iter(nlp.pipe(paragraphs, batch_size=48) if nlp else paragraphs)
    analyzed_by = "spacy/en_core_web_sm+wordfreq" if nlp else "bootstrap-rules"

    for record in records:
        spans: list[dict] = []
        counts: Counter[str] = Counter()
        words = rare = sentences = 0
        for paragraph_idx, paragraph in enumerate(record["paragraphs"]):
            doc = next(docs)
            if nlp:
                sentences += len(list(doc.sents))
                words += sum(token.is_alpha for token in doc)
                rare += sum(rarity(token.text.lower()) for token in doc if token.is_alpha)
                matches = (
                    (token.lemma_.casefold(), token.idx, token.idx + len(token.text), token.sent.text.strip())
                    for token in doc if token.is_alpha and not token.is_stop and token.pos_ != "PROPN"
                )
            else:
                split = list(SENTENCES.finditer(paragraph))
                tokens = list(WORD.finditer(paragraph))
                sentences += len(split)
                words += len(tokens)
                rare += sum(rarity(token[0].lower()) for token in tokens)
                matches = (
                    (ROUGH_FORMS.get(token[0].casefold(), token[0].casefold()), token.start(), token.end(),
                     next((s[0].strip() for s in split if s.start() <= token.start() < s.end()), paragraph))
                    for token in tokens if token[0].isalpha() and token[0].casefold() not in ROUGH_STOP
                )
            for lemma, start, end, sentence in matches:
                if len(lemma) < 2 or not lemma.isalpha():
                    continue
                counts[lemma] += 1
                spans.append({
                    "id": f"{paragraph_idx}:{start}:{end}",
                    "lemma": lemma,
                    "paragraph": paragraph_idx,
                    "start": start,
                    "end": end,
                    "sentence": sentence,
                })
        mean_length = words / max(1, sentences)
        uncommon = rare / max(1, words)
        yield {
            **record, "topic": DEMO_TOPICS.get(record.get("topic", "").casefold(), "Science"),
            "cefr_level": features(mean_length, uncommon),
            "word_count": words, "lemma_counts": dict(counts), "spans": spans,
            "average_sentence_length": round(mean_length, 3), "rare_word_share": round(uncommon, 4),
            "analyzed_by": analyzed_by, "analysis_version": ANALYSIS_VERSION,
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bootstrap-rules", action="store_true", help="Produce a provisional index while NLP packages install.")
    args = parser.parse_args()
    records = []
    for name in SOURCES:
        path = DATA / f"{name}.jsonl"
        if path.exists():
            records.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    assert records, "Collect source articles before building the lemma index."
    temp = DATA / "readings.tmp"
    with temp.open("w", encoding="utf-8") as output:
        for article in analyze(records, args.bootstrap_rules):
            output.write(json.dumps(article, ensure_ascii=False, separators=(",", ":")) + "\n")
    temp.replace(DATA / "readings.jsonl")
    sources = Counter(row["source"] for row in records)
    print(f"Indexed {len(records)} readings: {dict(sources)}", flush=True)


if __name__ == "__main__":
    main()
