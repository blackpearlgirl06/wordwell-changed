"""Find licensed readings for a learner's vocabulary, borrowing the corpus index format."""
import json
import os
import re
import time
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from ingest.analyze import SENTENCES, analyze
from ingest.common import clean_text, text_words
from ingest.simplewiki import POSTSCRIPT, categorize

from . import engine, study
from .db import transaction
from .seed import store_reading

SENTENCE_START = re.compile(r"(?:^|[.!?][\"')\]”’]*)\s*$")
WIKI_AGENT = "Wordwell/1.0 (licensed reading prototype; https://github.com/blackpearlgirl06/wordwell-app)"


def live_search_enabled():
    """Online search is on unless WORDWELL_LIVE_SEARCH=0."""
    return os.environ.get("WORDWELL_LIVE_SEARCH", "1") != "0"


def term_pattern(lemma):
    return re.compile(r"(?<![\w’'-])" + re.escape(lemma).replace("'", "['’]") + r"(?![\w’'-])", re.I)


def literal_spans(paragraphs, lemma):
    pattern = term_pattern(lemma)
    for index, paragraph in enumerate(paragraphs):
        for sentence in SENTENCES.finditer(paragraph):
            for match in pattern.finditer(paragraph, sentence.start(), sentence.end()):
                yield (f"{index}:{match.start()}:{match.end()}", lemma, index,
                       match.start(), match.end(), sentence[0].strip())


def index_existing(db, lemma):
    matches = db.execute("""
        SELECT r.id,r.paragraphs FROM readings r WHERE instr(lower(r.paragraphs),?)>0
        AND NOT EXISTS (SELECT 1 FROM reading_lemmas l WHERE l.reading_id=r.id AND l.lemma=?)
    """, (lemma, lemma)).fetchall()
    entries = [(row["id"], list(literal_spans(json.loads(row["paragraphs"]), lemma))) for row in matches]
    if not any(spans for _, spans in entries):
        return
    with transaction(db):
        for reading_id, spans in entries:
            if spans:
                db.execute("INSERT OR IGNORE INTO reading_lemmas VALUES(?,?,?)", (reading_id, lemma, len(spans)))
                # A surface form can share an offset with an already indexed lemma.
                db.executemany("INSERT OR IGNORE INTO reading_spans VALUES(?,?,?,?,?,?,?)", [
                    (reading_id, f"{identifier}:{lemma}", word, index, start, end, sentence)
                    for identifier, word, index, start, end, sentence in spans
                ])


def wiki_pages(language, **params):
    query = urlencode({"action": "query", "format": "json", "formatversion": 2, "maxlag": 5,
                       "prop": "extracts|info|categories|pageprops", "explaintext": 1,
                       "exsectionformat": "plain", "cllimit": 12, **params})
    url = f"https://{language}.wikipedia.org/w/api.php?{query}"
    with urlopen(Request(url, headers={"User-Agent": WIKI_AGENT}), timeout=3.5) as response:
        data = json.loads(response.read(2_000_000))
    if data.get("error"):
        raise OSError("Wikipedia search temporarily unavailable")
    return sorted(data.get("query", {}).get("pages", []), key=lambda page: page.get("index", 0))


def make_reading(language, page, lemma):
    page_id, revision = page.get("pageid"), page.get("lastrevid")
    title = page.get("title", "")
    if not page_id or not revision or not title or "disambiguation" in page.get("pageprops", {}):
        return None
    text = POSTSCRIPT.split(page.get("extract", ""), maxsplit=1)[0]
    paragraphs = [clean_text(line) for line in text.splitlines() if text_words(line) >= 6]
    pattern = term_pattern(lemma)
    def has_common_use(paragraph):
        # Lowercase, or capitalized only because it starts a sentence ("Manure is ..."), not a name.
        return any(match[0][0].islower() or SENTENCE_START.search(paragraph[:match.start()])
                   for match in pattern.finditer(paragraph))

    target = next((index for index, paragraph in enumerate(paragraphs) if has_common_use(paragraph)), None)
    if target is None:
        return None
    # Keep the paragraph containing the word and a short window of its original context.
    paragraphs = paragraphs[max(target - 1, 0):target + 3]
    paragraphs = [paragraph for paragraph in paragraphs if text_words(paragraph) <= 380]
    if sum(map(text_words, paragraphs)) < 45 or not any(has_common_use(p) for p in paragraphs):
        return None
    base = f"https://{language}.wikipedia.org"
    link = base + "/wiki/" + quote(title.replace(" ", "_"))
    revision_url = f"{base}/w/index.php?oldid={revision}"
    history = f"{base}/w/index.php?curid={page_id}&action=history"
    publisher = "Simple English Wikipedia" if language == "simple" else "English Wikipedia"
    source = "simplewiki" if language == "simple" else "enwiki"
    topic = categorize(page) or "General"
    reading = next(analyze([dict(id=f"live-{source}-{page_id}", source=source, source_url=link,
        title=title, part=1, parts=1, author=publisher + " contributors", license="CC BY-SA 4.0",
        attribution=f"Excerpt from {publisher} “{title}” ({revision_url}), by its contributors ({history}), CC BY-SA 4.0.",
        topic=topic, paragraphs=paragraphs)], fallback=True))
    reading["topic"] = topic
    if lemma not in reading["lemma_counts"]:
        spans = list(literal_spans(paragraphs, lemma))
        reading["lemma_counts"][lemma] = len(spans)
        reading["spans"].extend(dict(id=f"{identifier}:{lemma}", lemma=word, paragraph=index,
                                     start=start, end=end, sentence=sentence)
                                for identifier, word, index, start, end, sentence in spans)
    return reading if reading["lemma_counts"].get(lemma) else None


def fetch_readings(lemma, excluded):
    common = {"generator": "search", "gsrsearch": f'"{lemma}"', "gsrnamespace": 0, "gsrlimit": 8}
    readings = {}
    for language in ("simple", "en"):
        try:
            pages = wiki_pages(language, **common, exintro=1, exlimit=8)
        except (OSError, ValueError):
            continue
        for page in pages:
            reading = make_reading(language, page, lemma)
            if reading and reading["source_url"] not in excluded:
                readings[reading["source_url"]] = reading
        if len(readings) >= engine.READINGS_PER_CHECK:
            break
    return readings.values()


def claim_search(db, key):
    """At most one online search per word (or word group) every five minutes."""
    return db.execute("""
        INSERT INTO discovery_attempts VALUES(?,?) ON CONFLICT(lemma) DO UPDATE SET tried_at=excluded.tried_at
        WHERE tried_at < excluded.tried_at - 300
    """, (key, time.time())).rowcount


def search_and_store(db, words):
    from .livesearch import fetch_readings as search_online
    excluded = {row[0] for row in db.execute("SELECT source_url FROM readings")}
    found = search_online(words, excluded)
    with transaction(db):
        for reading in found:
            if not study.scalar(db, "SELECT 1 FROM readings WHERE source_url=?", (reading["source_url"],)):
                store_reading(db, reading)


def ensure_articles(db, student, focus):
    counts = study.coverage(db, student, engine.LEVELS)
    for lemma in focus:
        if counts.get(lemma, 0) >= engine.READINGS_PER_CHECK:
            continue
        index_existing(db, lemma)
        if study.coverage(db, student, engine.LEVELS).get(lemma, 0) >= engine.READINGS_PER_CHECK:
            continue
        if live_search_enabled() and claim_search(db, lemma):
            search_and_store(db, lemma)
    # Learners should meet all focus words in each article, so look for them together online
    # when fewer than three unread articles contain all of them.
    if len(focus) >= 2 and live_search_enabled():
        together = {row["source_url"] for row in study.candidates(db, student, focus, engine.LEVELS)
                    if set(focus) <= set(json.loads(row["counts"]))}
        if len(together) < engine.READINGS_PER_CHECK and claim_search(db, "+".join(sorted(focus))):
            search_and_store(db, focus)
