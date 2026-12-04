from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.db import ROOT, connect, initialize
from backend.main import app
from backend.seed import load_readings

FOCUS = ["brain", "memory", "think"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "quiz.sqlite3"))
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("WORDWELL_DEMO", raising=False)
    with closing(connect()) as db:
        initialize(db)
        load_readings(db, ROOT / "data" / "readings.jsonl")
    with TestClient(app) as test_client:
        account = {"email": "quiz@example.com", "password": "reading-pass-1", "name": "Quiz"}
        assert test_client.post("/auth/register", json=account).status_code == 201
        for word in FOCUS:
            assert test_client.post("/me/words", json={"lemma": word, "confirm_spelling": True}).is_success
        yield test_client


def reach_check(client):
    topic = client.get("/topics?mode=personal&" + "&".join("words=" + w for w in FOCUS)).json()["topics"][0]["topic"]
    plan = client.post("/plans", json={"mode": "personal", "topic": topic, "focus_words": FOCUS}).json()
    while plan["state"] == "reading":
        plan = client.post(f"/readings/{plan['reading']['id']}/finish", json={"plan_id": plan["id"], "rating": "Good"}).json()
    assert plan["state"] == "quiz"
    return plan, client.post(f"/plans/{plan['id']}/quiz").json()


def stages(client):
    return {w["lemma"]: w["status"] for w in client.get("/me/words?filter=personal").json()}


def test_skip_without_answers_moves_on_and_keeps_progress(client):
    plan, quiz = reach_check(client)
    before = stages(client)
    skipped = client.post(f"/quizzes/{quiz['id']}/skip").json()
    assert skipped["state"] == "need_topic"
    assert stages(client) == before
    assert client.get("/me/progress").json()["personal"]["checks"] == 0
    assert client.post(f"/quizzes/{quiz['id']}/complete").is_success  # closing twice is harmless


def test_leave_keeps_the_check_for_later(client):
    plan, quiz = reach_check(client)
    current = client.get("/plans/current?mode=personal").json()
    assert current["state"] == "quiz" and current["id"] == plan["id"]
    assert client.post(f"/plans/{plan['id']}/quiz").json()["id"] == quiz["id"]


def test_answer_all_then_check(client):
    plan, quiz = reach_check(client)
    for item in quiz["items"]:
        answer = item["options"][0] if item.get("options") else "ответ"
        assert client.post(f"/quiz-items/{item['id']}/answer", json={"answer": answer}).is_success
    done = client.post(f"/quizzes/{quiz['id']}/complete").json()
    assert done["state"] == "need_topic"
    assert client.get("/me/progress").json()["personal"]["checks"] == 1


def test_complete_still_requires_every_answer(client):
    plan, quiz = reach_check(client)
    assert client.post(f"/quizzes/{quiz['id']}/complete").status_code == 409
