import argparse
import json
from contextlib import closing
from pathlib import Path

from .db import ROOT, connect, initialize, transaction


def load_readings(db, filename):
    with filename.open(encoding="utf-8") as handle, transaction(db):
        for line in handle:
            if line.strip():
                store_reading(db, json.loads(line))


def store_reading(db, row):
    names = ("id","source","source_url","title","part","parts","author","published","license","attribution","topic","cefr_level","word_count")
    db.execute("""INSERT INTO readings VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET source=excluded.source,source_url=excluded.source_url,
               title=excluded.title,part=excluded.part,parts=excluded.parts,author=excluded.author,
               published=excluded.published,license=excluded.license,attribution=excluded.attribution,
               topic=excluded.topic,cefr_level=excluded.cefr_level,word_count=excluded.word_count,paragraphs=excluded.paragraphs""",
               (*[row.get(name) for name in names],json.dumps(row["paragraphs"],ensure_ascii=False)))
    db.execute("DELETE FROM reading_lemmas WHERE reading_id=?", (row["id"],))
    db.execute("DELETE FROM reading_spans WHERE reading_id=?", (row["id"],))
    db.executemany("INSERT INTO reading_lemmas VALUES(?,?,?)",
                 [(row["id"],word,count) for word,count in row["lemma_counts"].items()])
    db.executemany("INSERT INTO reading_spans VALUES(?,?,?,?,?,?,?)",
                 [(row["id"],str(span["id"]),span["lemma"],span["paragraph"],span["start"],span["end"],span["sentence"])
                  for span in row["spans"]])


def main():
    parser = argparse.ArgumentParser(description="Import the verified reading catalog.")
    parser.add_argument("--readings", type=Path, default=ROOT / "data" / "readings.jsonl")
    args = parser.parse_args()
    with closing(connect()) as db:
        initialize(db)
        load_readings(db, args.readings)
        print(json.dumps({"readings": db.execute("SELECT COUNT(*) FROM readings").fetchone()[0]}))


if __name__ == "__main__":
    main()
