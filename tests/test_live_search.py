from ingest.common import text_words

from backend import discovery, globalvoices_live, livequality, livesearch

FARM = [
    "Farmers spread manure on their fields in spring. It gives the soil food, so plants grow well. Many small farms keep cows and use their manure every year.",
    "Children who live on farms often help with this work. They carry buckets, feed the animals and clean the barn before school starts in the morning.",
    "Some families also mix it with old leaves and kitchen waste. After a few months the mix turns dark and soft, and gardeners put it around their vegetables.",
    "In the past, people dried it in the sun. Then they used it to cook food and keep warm in winter. Some people in cold places still do this today.",
    "Today many towns collect garden waste from homes. Workers take it to a large yard, where it is turned every week until it is ready to sell.",
    "Good soil holds water for a long time. Plants in good soil need less rain, and farmers can grow food even in a dry summer without extra work.",
    "Scientists study how soil changes over many years. They take small samples from fields and look at them in a lab to see what lives inside.",
    "Worms and tiny insects live in healthy soil. They break down dead plants and make the ground soft, so roots can grow deep and strong.",
]
DENSE = ("Manure management, as defined in integrated nutrient management frameworks (INM; FAO 2006), encompasses the collection, "
         "storage, treatment and utilization of animal manure, whose nitrogen and phosphorus mineralization dynamics, volatilization "
         "coefficients and anaerobic digestion yields vary substantially with temperature, moisture and bedding composition.\n"
         "Life-cycle assessments (LCAs) consequently attribute heterogeneous greenhouse-gas emissions, expressed in CO2-equivalents, "
         "to liquid manure systems, though methodological disagreements regarding allocation, system boundaries and baseline counterfactuals persist.")
COMPOST_BODY = [line.replace("manure", "waste") for line in FARM[2:]] + [FARM[0]]  # the word only appears near the end


def page(page_id, title, paragraphs, categories=()):
    extract = paragraphs if isinstance(paragraphs, str) else "\n".join(paragraphs)
    return dict(pageid=page_id, lastrevid=page_id + 1, title=title, extract=extract,
                categories=[{"title": "Category:" + name} for name in categories])


def story(number, author="Sandra Tuombouh", extra_html=""):
    html = ('<figure class="wp-caption"><img src="x.jpg"><figcaption>Photo of a farm with manure piles by a reporter.</figcaption></figure>'
            + "".join(f"<p>{line}</p>" for line in FARM[:4])
            + '<blockquote><p>A quote about manure from another website that we must not copy here.</p></blockquote>'
            + "".join(f"<p>{line}</p>" for line in FARM[4:])
            + '<p class="tagline">This story is from our series on food and farming in Africa today.</p>' + extra_html)
    return dict(title=f"School gardens {number}", link=f"https://globalvoices.org/2026/11/1{number}/school-gardens-{number}/",
                author=author, html=html, categories=["Environment", "Food"])


def words(reading):
    return sum(map(text_words, reading["paragraphs"]))


def test_readability_rules():
    assert livequality.difficulty(DENSE.splitlines()) is None
    assert livequality.difficulty(FARM) is not None
    assert livequality.unsuitable(page(1, "List of farm animals", FARM))
    assert livequality.unsuitable(page(2, "John Smith", FARM, ["Living people"]))
    assert not livequality.unsuitable(page(3, "Manure", FARM, ["Agriculture"]))


def test_passage_has_learner_length():
    paragraphs = [f"Paragraph {i} " + " ".join(["word"] * 58) + "." for i in range(12)]
    early = livequality.passage(paragraphs, 0)
    assert early[0] == paragraphs[0] and 300 <= sum(map(text_words, early)) <= 500
    late = livequality.passage(paragraphs, 10)
    assert paragraphs[10] in late and 300 <= sum(map(text_words, late)) <= 500


def test_global_voices_story_is_cleaned_and_credited():
    reading = globalvoices_live.story_reading(story(1), "manure")
    assert reading["paragraphs"] == FARM  # no photo caption, quote or tagline
    assert reading["source"] == "globalvoices" and reading["topic"] == "Science"
    assert "Sandra Tuombouh" in reading["attribution"] and "CC BY 3.0" in reading["attribution"]
    assert globalvoices_live.story_reading(story(2, author="Nepali Times"), "manure") is None
    republished = story(3, extra_html="<p>This article was originally published on Example Daily and is republished under a content-sharing agreement.</p>")
    assert globalvoices_live.story_reading(republished, "manure") is None


def test_global_voices_first_then_simple_english(monkeypatch):
    calls = []
    whole = {12: page(12, "Manure", FARM, ["Agriculture"]), 13: page(13, "Compost", COMPOST_BODY), 20: page(20, "Dung", FARM)}

    def pages(language, **params):
        calls.append(language)
        if "pageids" in params:
            return [whole[params["pageids"]]]
        if language == "simple":
            return [page(12, "Manure", FARM[:1]), page(13, "Compost", COMPOST_BODY[:1])]
        return [page(20, "Dung", FARM[:1])]

    monkeypatch.setattr(discovery, "wiki_pages", pages)
    monkeypatch.setattr(globalvoices_live, "search_feed", lambda lemma: [story(1)])
    found = livesearch.fetch_readings("manure", excluded=set())
    assert [reading["source"] for reading in found] == ["globalvoices", "simplewiki", "simplewiki"]
    assert "en" not in calls  # English Wikipedia is not needed once three readings are found

    monkeypatch.setattr(globalvoices_live, "search_feed", lambda lemma: [story(1), story(2), story(3)])
    calls.clear()
    found = livesearch.fetch_readings("manure", excluded=set())
    assert [reading["source"] for reading in found] == ["globalvoices"] * 3 and not calls  # Wikipedia not searched


def test_wikipedia_reads_whole_articles_and_skips_strange_pages(monkeypatch):
    calls = []
    whole = {11: page(11, "Manure management", DENSE), 12: page(12, "Manure", FARM, ["Agriculture"]),
             13: page(13, "Compost", COMPOST_BODY), 20: page(20, "Dung", FARM), 21: page(21, "Slurry", DENSE)}

    def pages(language, **params):
        calls.append((language, params.get("pageids")))
        if "pageids" in params:
            return [whole[params["pageids"]]]
        if language == "simple":  # search results only carry the intro
            return [page(10, "Joe Farmer", FARM[:1], ["Living people"]), page(11, "Manure management", DENSE),
                    page(12, "Manure", FARM[:1]), page(13, "Compost", COMPOST_BODY[:1])]
        return [page(20, "Dung", FARM[:1]), page(21, "Slurry", DENSE)]

    monkeypatch.setattr(discovery, "wiki_pages", pages)
    found = livesearch.fetch_readings("manure", excluded=set())
    assert [reading["title"] for reading in found] == ["Manure", "Compost", "Dung"]  # Simple English first
    assert all(words(reading) >= livequality.MIN_WORDS for reading in found)
    assert ("simple", 10) not in calls  # skipped pages are not downloaded


def test_short_excerpts_are_a_fallback(monkeypatch):
    def pages(language, **params):
        if "pageids" in params:
            raise OSError("offline")  # whole article unavailable: keep the short intro
        return [page(30, "Manure", FARM[:2])] if language == "simple" else []

    monkeypatch.setattr(discovery, "wiki_pages", pages)
    assert [reading["title"] for reading in livesearch.fetch_readings("manure", excluded=set())] == ["Manure"]
