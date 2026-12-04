import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from itertools import islice
from threading import Lock
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field

from . import ai

MEANINGS = {
    "brain":"мозг","memory":"память","think":"думать","research":"исследование","study":"изучать",
    "support":"поддерживать","example":"пример","effect":"эффект","health":"здоровье","improve":"улучшать",
    "process":"процесс","learn":"учиться","understand":"понимать","create":"создавать","change":"менять",
    "include":"включать","build":"строить","form":"формировать","measure":"измерять","system":"система",
    "behavior":"поведение","maintain":"поддерживать","significant":"значительный","approach":"подход",
    "discover":"обнаруживать","curious":"любопытный","habit":"привычка","develop":"развивать",
    "establish":"устанавливать","technology":"технология","influence":"влияние","focus":"сосредоточиваться",
    "environment":"окружающая среда","people":"люди","work":"работать","help":"помогать",
    "use":"использовать","life":"жизнь","find":"находить","need":"нуждаться","young":"молодой",
    "grow":"расти","show":"показывать","result":"результат","therapy":"терапия","patient":"пациент",
    "attention":"внимание","exercise":"упражнение","provide":"предоставлять","encourage":"поощрять",
    "explain":"объяснять","consider":"рассматривать","affect":"влиять","protect":"защищать",
    "remember":"помнить","achievement":"достижение","method":"метод","information":"информация",
    "school":"школа","student":"ученик","skill":"навык","read":"читать","article":"статья",
    "team":"команда","game":"игра","science":"наука","water":"вода","space":"пространство",
    "food":"еда","child":"ребёнок","play":"играть","move":"двигаться","produce":"производить",
    "activity":"деятельность","experience":"опыт","relationship":"отношение","care":"забота",
    "resilience":"устойчивость","empathy":"эмпатия","photosynthesis":"фотосинтез","xylophone":"ксилофон",
    "biodiversity":"биоразнообразие","curiosity":"любопытство","adaptability":"адаптивность",
}
CONTEXTS = {
    "study": [(r"\b(?:a|the|this|recent|our) study\b|\bstudies (?:show|found|suggest)", "исследование")],
    "research": [(r"\b(?:to|can|could|must) research\b", "исследовать")],
    "think": [(r"\bthink (?:that|it is)\b", "считать")],
    "support": [(r"\b(?:financial|social|public|emotional|professional) support\b", "поддержка")],
    "change": [(r"\b(?:a|the|this|significant) change\b", "изменение")],
    "form": [(r"\b(?:a|the|this|different) form\b", "форма")],
    "learn": [(r"\blearn (?:that|about)\b", "узнать")],
    "approach": [(r"\bapproach(?:es|ed|ing)? (?:the door|the coast|from)", "приближаться")],
    "maintain": [(r"\b(?:road|bridges?|machines?|equipment|facilities)\b", "обслуживать")],
}
RUSSIAN = re.compile(r"[А-Яа-яЁё]")


class Translation(BaseModel):
    russian: str = Field(min_length=1, max_length=70)


def meaning(lemma):
    return MEANINGS.get(lemma, "")


MISS_RETRY_SECONDS = 600
_found = {}
_missed = {}
_lookup_locks = tuple(Lock() for _ in range(32))


def _wiktionary(lemma):
    query = urlencode({"title": lemma, "action": "raw"})
    source = Request("https://en.wiktionary.org/w/index.php?" + query,
                     headers={"User-Agent": "Wordwell/1.0 (https://github.com/blackpearlgirl06/wordwell-app)"})
    try:
        with urlopen(source, timeout=2.5) as response:
            text = response.read(240_000).decode("utf-8").replace("\u0301", "")
    except (OSError, ValueError):
        return ""
    if "==English==" not in text:
        return ""
    english = re.split(r"^==[^=].*?==\s*$", text.split("==English==", 1)[1], 1, flags=re.M)[0]
    for line in re.findall(r"^\* Russian:.*$", english, re.M):
        for result in re.findall(r"\{\{t[+ø]?\|ru\|([а-яёА-ЯЁ -]{1,65})(?=[|}])", line):
            translated = " ".join(result.split())
            if 1 <= len(translated.split()) <= 3:
                return translated
    return ""


def reference_meaning(lemma):
    if known := meaning(lemma):
        return known
    with _lookup_locks[hash(lemma) % len(_lookup_locks)]:
        if found := _found.get(lemma):
            return found
        now = time.monotonic()
        if now - _missed.get(lemma, float("-inf")) < MISS_RETRY_SECONDS:
            return ""
        live_search = os.environ.get("WORDWELL_LIVE_SEARCH", "1") != "0"
        if not live_search and not os.environ.get("LLM_API_KEY", "").strip():
            return ""
        translated = _wiktionary(lemma) if live_search else ""
        if not translated:
            result = ai._ask(
                "Translate the English vocabulary word to Russian using its most common meaning. "
                "Use one word when natural, at most three words. Return JSON with russian.",
                {"lemma": lemma}, Translation,
            )
            if result and RUSSIAN.search(result.russian) and len(result.russian.split()) <= 3:
                translated = " ".join(result.russian.split())
        if translated:
            _found[lemma] = translated
            _missed.pop(lemma, None)
        else:
            _missed[lemma] = time.monotonic()
        return translated


def reference_meanings(lemmas, *, limit=None):
    unique = list(dict.fromkeys(lemmas))
    if limit is not None:
        now = time.monotonic()
        retryable = (lemma for lemma in sorted(unique, key=lambda word: _missed.get(word, float("-inf")))
                     if now - _missed.get(lemma, float("-inf")) >= MISS_RETRY_SECONDS)
        unique = list(islice(retryable, limit))
    if not unique:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(unique))) as pool:
        return dict(zip(unique, pool.map(reference_meaning, unique)))


@lru_cache(maxsize=1024)
def gloss(sentence, lemma, level="B1", position=None):
    result = ai._ask(
        "Translate the target English word in context to Russian. Use one word when natural, at most three words. Return JSON with russian.",
        {"sentence": sentence[:1000], "lemma": lemma, "position": position, "level": level}, Translation,
    )
    if result and RUSSIAN.search(result.russian):
        return {"russian": result.russian, "origin": "ai"}
    for pattern, translated in CONTEXTS.get(lemma, ()):
        if re.search(pattern,sentence,re.I):
            return {"russian":translated,"origin":"context_rule"}
    translated = meaning(lemma)
    if translated:
        return {"russian": translated, "origin": "dictionary"}
    translated = reference_meaning(lemma)
    return {"russian": translated, "origin": "wiktionary" if translated else "unavailable"}


def options(lemma, expected):
    distractors = [item for item in dict.fromkeys(MEANINGS.values()) if item != expected]
    # Stable options vary by word and remain in the same order after a reload.
    offset = sum(map(ord, lemma))
    chosen = [distractors[(offset + step*7) % len(distractors)] for step in range(3)]
    chosen.insert(offset % 4,expected)
    return chosen


def grade(lemma, expected, submitted):
    def normalize(value):
        return " ".join(re.findall(r"[\w-]+", value.casefold().replace("ё", "е")))
    target, answer = normalize(expected), normalize(submitted)
    equivalents = {target}
    if RUSSIAN.search(expected):
        equivalents.update(normalize(value) for _,value in CONTEXTS.get(lemma,()))
    correct = bool(answer and target and answer in equivalents)
    return {"correct":correct, "feedback":"Correct." if correct else "Review the meaning and try it again in a later check."}
