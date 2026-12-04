# Frozen reading collection

| Source | Readings | Original articles | Text license |
| --- | --- | --- | --- |
| Simple English Wikipedia | 200 | 88 | CC BY-SA 4.0 |
| Frontiers for Young Minds | 60 | 14 | CC BY 4.0 |
| Global Voices | 40 | 15 | CC BY 3.0 |

`readings.jsonl` is the indexed collection imported by Wordwell. It includes the publisher, URL, authors or contributors, license, and attribution. It stores spaCy lemma counts and 49,858 text spans with Python Unicode code-point offsets. The application loads these saved excerpts without contacting publishers.

`coverage.csv` reports both presence and repeated use by word, topic and level. At least 30 words with offline glosses occur two or more times in six or more B1 readings spanning at least two topics. The named words in the brief were candidate words. Some, including *allocate*, do not meet the reading threshold in this collection.

The CEFR estimate uses mean sentence length and the share of words below 4 on the wordfreq Zipf scale. A model reviewed twenty excerpts and labeled their difficulty before choosing thresholds. The resulting rule agreed with 15 of those 20 judgments. This is calibration on a small sample. It does not certify the reported levels.

The collection passed a structural validation of all 300 readings and a visual text review of 10 passages spanning all three publishers. Snapshots generated during collection are cached under `data/raw/`. Reviewed source licenses are available at the respective publishers. Global Voices content marked or identified as syndicated was excluded.

To rebuild the collection after installing the dependencies and the spaCy English model:

```sh
export WORDWELL_CONTACT=your-team-email@example.org
python -m ingest.simplewiki
python -m ingest.frym
python -m ingest.globalvoices
python -m ingest.analyze
python -m ingest.coverage --candidate-words
python -m ingest.validate
```

The import uses the frozen files and does not require a rebuild or network connection. Publishing dates are recorded where provided by the source. The collection scripts preserve up to 500 words per reading at paragraph boundaries. Short complete passages contain at least 150 words.
