"""Shared rules for readings found online: readability, page suitability and passage length.

Limits are calibrated on the bundled readings, which run 150-500 words (median about 380)
and average 13-22 words per sentence. Dense encyclopedia intros average 30-40.
"""
import re

from ingest.analyze import analyze
from ingest.common import text_words

TARGET_WORDS = 350
MAX_WORDS = 500
MIN_WORDS = 150           # shorter passages are offered only when nothing longer is found
MAX_SENTENCE_WORDS = 26   # average words per sentence
MAX_RARE_SHARE = 0.06     # share of rare lowercase words
MAX_NOISE_SHARE = 0.15    # digits, brackets and semicolons per word

WORD = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")
SENTENCE = re.compile(r"[^.!?]+[.!?]*")
NOISE = re.compile(r"[()\[\];]|\d")
SENTENCE_START = re.compile(r"(?:^|[.!?][\"')\]”’]*)\s*$")

SKIP_TITLE = re.compile(
    r"^(?:Lists?|Index|Outline|Timeline|Glossary) of |\(disambiguation\)"
    r"|\((?:film|album|song|band|TV series|novel|video game|magazine|company|surname|given name)\)", re.I)
SKIP_CATEGORY = re.compile(
    r"Living people|\d{3,4}s? (?:births|deaths)|disambiguation|Lists? of|Surnames|Given names"
    r"|Albums|Songs|Films|Television|Video games|Populated places|Cities|Towns|Villages|Communes"
    r"|Municipalities|Railway stations|Football clubs|Companies|Bands|Musicians|Actors|Politicians", re.I)


def unsuitable(page):
    """People, places, lists, media titles and disambiguation pages make poor reading practice."""
    if SKIP_TITLE.search(page.get("title", "")):
        return True
    return any(SKIP_CATEGORY.search(category.get("title", "")) for category in page.get("categories", []))


def _rare(word):
    try:
        from wordfreq import zipf_frequency
    except ImportError:
        return False
    return not word[0].isupper() and zipf_frequency(word.lower(), "en") < 3.0


def difficulty(paragraphs):
    """Lower is easier. None means the passage is too dense to offer to a learner."""
    text = " ".join(paragraphs)
    words = WORD.findall(text)
    sentences = [sentence for sentence in SENTENCE.findall(text) if WORD.search(sentence)]
    if not words or not sentences:
        return None
    sentence_words = len(words) / len(sentences)
    rare = sum(map(_rare, words)) / len(words)
    noise = len(NOISE.findall(text)) / len(words)
    if sentence_words > MAX_SENTENCE_WORDS or rare > MAX_RARE_SHARE or noise > MAX_NOISE_SHARE:
        return None
    return sentence_words + 150 * rare + 30 * noise


def uses(paragraph, lemma):
    """True when the paragraph uses the word in its ordinary sense.

    A capitalized match counts only at the start of a sentence ("Manure is ..."), so names are skipped.
    """
    from .discovery import term_pattern
    return any(match[0][0].islower() or SENTENCE_START.search(paragraph[:match.start()])
               for match in term_pattern(lemma).finditer(paragraph))


def first_use(paragraphs, lemma):
    """Index of the first paragraph using the word in its ordinary sense, or None."""
    return next((index for index, paragraph in enumerate(paragraphs) if uses(paragraph, lemma)), None)


def best_passage(paragraphs, words):
    """The passage of about TARGET_WORDS that contains the most focus words (earliest on a tie), or None."""
    best, best_count = None, 0
    for index, paragraph in enumerate(paragraphs):
        if not any(uses(paragraph, word) for word in words):
            continue
        candidate = passage(paragraphs, index)
        count = sum(any(uses(part, word) for part in candidate) for word in words)
        if count > best_count:
            best, best_count = candidate, count
        if best_count == len(words):
            break
    return best


def passage(paragraphs, target):
    """Paragraphs around the first use of the word, about TARGET_WORDS long."""
    sizes = [text_words(paragraph) for paragraph in paragraphs]
    # Start at the top of the text when the word appears early, so the reading has its introduction.
    start = 0 if sum(sizes[:target + 1]) <= MAX_WORDS else target
    end, total = target, sum(sizes[start:target + 1])
    while total < TARGET_WORDS:
        if end + 1 < len(paragraphs) and total + sizes[end + 1] <= MAX_WORDS:
            end += 1
            total += sizes[end]
        elif start > 0 and total + sizes[start - 1] <= MAX_WORDS:
            start -= 1
            total += sizes[start]
        else:
            break
    return paragraphs[start:end + 1]


def word_list(words):
    return [words] if isinstance(words, str) else list(words)


def build_reading(fields, paragraphs, words):
    """Analyze a passage like the bundle does and make sure each focus word's occurrences are indexed."""
    from .discovery import literal_spans
    reading = next(analyze([dict(fields, paragraphs=paragraphs)], fallback=True))
    reading["topic"] = fields["topic"]
    for lemma in word_list(words):
        if reading["lemma_counts"].get(lemma):
            continue
        spans = list(literal_spans(paragraphs, lemma))
        if spans:
            reading["lemma_counts"][lemma] = len(spans)
            reading["spans"].extend(dict(id=f"{identifier}:{lemma}", lemma=word, paragraph=index,
                                         start=start, end=end, sentence=sentence)
                                    for identifier, word, index, start, end, sentence in spans)
    return reading if any(reading["lemma_counts"].get(lemma) for lemma in word_list(words)) else None


def present(reading, words):
    return sum(bool(reading["lemma_counts"].get(lemma)) for lemma in word_list(words))
