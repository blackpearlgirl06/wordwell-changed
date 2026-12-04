"""Online search for a word that has fewer than 3 unread articles in the bundle.

Order: Global Voices stories, then Simple English Wikipedia, then English Wikipedia.
A later source is searched only while fewer than 3 good readings have been found.
Every reading is a whole-article passage of about 350 words that passes the readability
rules in livequality; short passages are used only when nothing longer is found.
"""
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from ingest.common import clean_text, text_words
from ingest.simplewiki import POSTSCRIPT, categorize

from . import discovery, engine, globalvoices_live, livequality

SOURCES = ("globalvoices", "simple", "en")
FULL_TEXT_PAGES = 6       # whole Wikipedia articles fetched per language
MAX_PARAGRAPH_WORDS = 380
MAX_NEW_READINGS = 5


def wiki_reading(language, page, words):
    page_id, revision = page.get("pageid"), page.get("lastrevid")
    title = page.get("title", "")
    if not page_id or not revision or not title or "disambiguation" in page.get("pageprops", {}):
        return None
    text = POSTSCRIPT.split(page.get("extract", ""), maxsplit=1)[0]
    paragraphs = [clean_text(line) for line in text.splitlines()
                  if 6 <= text_words(line) <= MAX_PARAGRAPH_WORDS]
    paragraphs = livequality.best_passage(paragraphs, livequality.word_list(words))
    if not paragraphs or sum(map(text_words, paragraphs)) < 45:
        return None
    base = f"https://{language}.wikipedia.org"
    publisher = "Simple English Wikipedia" if language == "simple" else "English Wikipedia"
    source = "simplewiki" if language == "simple" else "enwiki"
    return livequality.build_reading(dict(
        id=f"live-{source}-{page_id}", source=source, source_url=base + "/wiki/" + quote(title.replace(" ", "_")),
        title=title, part=1, parts=1, author=publisher + " contributors", license="CC BY-SA 4.0",
        attribution=(f"Excerpt from {publisher} “{title}” ({base}/w/index.php?oldid={revision}), by its contributors "
                     f"({base}/w/index.php?curid={page_id}&action=history), CC BY-SA 4.0."),
        topic=categorize(page) or "General"), paragraphs, words)


def full_text(language, page):
    """The whole article; the search result's intro is kept if the request fails."""
    try:
        whole = next(iter(discovery.wiki_pages(language, pageids=page["pageid"])), None)
    except Exception:
        whole = None
    return whole if whole and whole.get("extract") else page


def wiki_readings(language, words):
    query = " ".join(f'"{word}"' for word in livequality.word_list(words))  # every word must appear
    search = {"generator": "search", "gsrsearch": query, "gsrnamespace": 0, "gsrlimit": 10}
    try:
        pages = discovery.wiki_pages(language, **search, exintro=1, exlimit=10)
    except (OSError, ValueError):
        return []
    pages = [page for page in pages if not livequality.unsuitable(page)][:FULL_TEXT_PAGES]
    if not pages:
        return []
    with ThreadPoolExecutor(max_workers=min(4, len(pages))) as pool:
        articles = list(pool.map(lambda page: full_text(language, page), pages))
    return [reading for page in articles if (reading := wiki_reading(language, page, words))]


def source_readings(source, words):
    return globalvoices_live.readings(words) if source == "globalvoices" else wiki_readings(source, words)


def fetch_readings(words, excluded):
    """Readings for one word, or for several focus words together (each reading then needs at least two)."""
    words = livequality.word_list(words)
    needed = min(2, len(words))
    ranked, seen = [], set()
    for rank, source in enumerate(SOURCES):
        for reading in source_readings(source, words):
            url = reading["source_url"]
            if url in excluded or url in seen:
                continue
            score = livequality.difficulty(reading["paragraphs"])
            found = livequality.present(reading, words)
            if score is None or found < needed:
                continue
            if any(word in reading["title"].lower() for word in words):
                score -= 3  # an article about the word itself is the most relevant reading
            seen.add(url)
            short = sum(map(text_words, reading["paragraphs"])) < livequality.MIN_WORDS
            ranked.append((-found, rank, short, score, url, reading))
        if len(ranked) >= engine.READINGS_PER_CHECK:
            break
    ranked.sort(key=lambda entry: entry[:5])  # most focus words, then source order, length and ease
    return [entry[5] for entry in ranked[:MAX_NEW_READINGS]]
