from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend import discovery, globalvoices_live
from backend.db import ROOT, connect, initialize
from backend.main import app
from backend.seed import load_readings

TOGETHER = [
    "Farmers in the valley work hard to maintain their old stone walls. The walls have a significant impact on the land, because they stop the rain from washing the soil away.",
    "Each spring, families meet to fix the walls together. It is slow work, but it helps them maintain good fields and keep their animals safe from the river.",
    "Scientists say the walls make a significant difference. Their impact can be seen in the green fields, which stay wet longer than the fields without walls.",
    "Young people learn the old skills from their parents. They know that if nobody helps to maintain the walls, the impact on the village will be significant in a few years.",
    "Some towns now pay workers to repair the walls. Visitors come to see them, and the money from tourism has a small but real impact on local families.",
    "The village wants to keep its way of life. People hope that their children will maintain the walls and teach the next generation how to build them.",
]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """A fresh student account made through sign-up, so the test does not depend on seeded demo users."""
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "sets.sqlite3"))
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("WORDWELL_DEMO", raising=False)
    with closing(connect()) as db:
        initialize(db)
        load_readings(db, ROOT / "data" / "readings.jsonl")
    with TestClient(app) as test_client:
        account = {"email": "reader@example.com", "password": "reading-pass-1", "name": "Reader"}
        assert test_client.post("/auth/register", json=account).status_code == 201
        yield test_client


def read_set(client, focus):
    for word in focus:
        assert client.post("/me/words", json={"lemma": word, "confirm_spelling": True}).is_success
    topics = client.get("/topics?mode=personal&" + "&".join("words=" + word for word in focus)).json()
    plan = client.post("/plans", json={"mode": "personal", "topic": topics["topics"][0]["topic"], "focus_words": focus}).json()
    articles = []
    while plan["state"] == "reading":
        reading = plan["reading"]
        articles.append({span["lemma"] for span in reading["spans"]})
        plan = client.post(f"/readings/{reading['id']}/finish", json={"plan_id": plan["id"], "rating": "Good"}).json()
    return articles


def test_articles_with_all_focus_words_come_first(client):
    articles = read_set(client, ["brain", "memory", "think"])
    assert len(articles) == 3 and all(found == {"brain", "memory", "think"} for found in articles)


def test_focus_words_are_searched_together_online(client, monkeypatch):
    monkeypatch.setenv("WORDWELL_LIVE_SEARCH", "1")
    queries = []

    def feed(query):
        queries.append(query)
        if len(query.split()) < 3:
            return []
        return [dict(title=f"Stone walls {n}", link=f"https://globalvoices.org/2026/10/1{n}/stone-walls-{n}/",
                     author="Ana Lopez", html="".join(f"<p>{line}</p>" for line in TOGETHER), categories=["Environment"])
                for n in range(3)]

    monkeypatch.setattr(globalvoices_live, "search_feed", feed)
    monkeypatch.setattr(discovery, "wiki_pages", lambda language, **params: [])
    articles = read_set(client, ["maintain", "significant", "impact"])
    assert "impact maintain significant" in [" ".join(sorted(query.split())) for query in queries]
    assert all(found == {"maintain", "significant", "impact"} for found in articles)


def test_rare_word_still_gets_an_article(client, monkeypatch):
    monkeypatch.setenv("WORDWELL_LIVE_SEARCH", "1")
    farm = ("Farmers spread manure on their fields in spring. It gives the soil food, so plants grow well. "
            "Many small farms keep cows and use their manure every year. Children often help with this work. ") * 3

    def pages(language, **params):
        if language != "simple" or '"manure"' != params.get("gsrsearch", '"manure"'):
            return []
        return [dict(pageid=7, lastrevid=8, title="Manure", extract=farm, categories=[])]

    monkeypatch.setattr(discovery, "wiki_pages", pages)
    articles = read_set(client, ["manure", "measure", "include"])
    assert sum("manure" in found for found in articles) >= 1  # the new word is never skipped
    assert sum({"measure", "include"} <= found for found in articles) >= 2  # the others repeat


def test_bundle_only_prefers_two_word_articles_over_level(client):
    # The bundle has no article with all three words; two-word articles beat one-word ones, even at B2.
    articles = read_set(client, ["approach", "maintain", "significant"])
    assert len(articles[0]) >= 2


def test_online_search_is_on_by_default(client, monkeypatch):
    monkeypatch.delenv("WORDWELL_LIVE_SEARCH")
    stories = "".join(f"<p>{line}</p>" for line in TOGETHER).replace("impact", "approach")
    monkeypatch.setattr(globalvoices_live, "search_feed", lambda query: [
        dict(title=f"Stone walls {n}", link=f"https://globalvoices.org/2026/10/1{n}/stone-walls-{n}/",
             author="Ana Lopez", html=stories, categories=["Environment"]) for n in range(3)] if len(query.split()) == 3 else [])
    monkeypatch.setattr(discovery, "wiki_pages", lambda language, **params: [])
    articles = read_set(client, ["approach", "maintain", "significant"])
    assert all(found == {"approach", "maintain", "significant"} for found in articles)
