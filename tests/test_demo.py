from fastapi.testclient import TestClient

from backend import demo
from backend.main import app


def build(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "demo.sqlite3"))
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setattr("sys.argv", ["demo", "--fresh"])
    demo.main()


def test_demo_buttons_are_hidden_unless_enabled(tmp_path, monkeypatch):
    build(tmp_path, monkeypatch)
    monkeypatch.delenv("WORDWELL_DEMO", raising=False)
    client = TestClient(app)
    assert client.get("/auth/demo-accounts").json() == {"enabled": False, "accounts": []}
    assert client.post("/auth/demo-login/aziza").status_code == 404


def test_demo_classroom_is_ready_to_present(tmp_path, monkeypatch):
    build(tmp_path, monkeypatch)
    monkeypatch.setenv("WORDWELL_DEMO", "1")
    client = TestClient(app)
    accounts = client.get("/auth/demo-accounts").json()["accounts"]
    assert [account["key"] for account in accounts] == ["teacher", "aziza", "javohir"]

    teacher = client.post("/auth/demo-login/teacher").json()
    assert teacher["role"] == "teacher" and teacher["classroom"]["access_code"] == demo.CLASS_CODE
    room = teacher["classroom"]["id"]
    assert len(client.get(f"/classes/{room}/students").json()) == 5
    board = client.get(f"/classes/{room}/leaderboard").json()["entries"]
    assert board[0]["name"] == "Aziza" and board[0]["points"] > 0

    client.post("/auth/demo-login/aziza")
    plan = client.get("/plans/current?mode=homework").json()
    assert plan["state"] == "reading" and plan["in_cycle"] == 1  # a set in progress to resume
    assert set(plan["reading"]["focus_words"]) == set(demo.FOCUS)
    assert client.get("/me/progress").json()["personal"]["checks"] == 2
    assert {word["status"] for word in client.get("/me/words?filter=personal").json()} >= {"recalled", "learning"}
    assert all(word["meaning"] for word in client.get("/me/words").json())

    client.post("/auth/demo-login/javohir")
    assert client.get("/me/progress").json()["homework"] == {"articles": 0, "checks": 0}
    suggested = client.get("/topics?mode=homework").json()["focus_words"]
    assert suggested == demo.FOCUS  # the app itself suggests the best three words
    topics = client.get("/topics?mode=homework&" + "&".join("words=" + w for w in demo.FOCUS)).json()["topics"]
    plan = client.post("/plans", json={"mode": "homework", "topic": topics[0]["topic"], "focus_words": demo.FOCUS}).json()
    assert {span["lemma"] for span in plan["reading"]["spans"]} == set(demo.FOCUS)


def test_rebuilding_is_safe(tmp_path, monkeypatch, capsys):
    build(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.argv", ["demo"])
    demo.main()
    assert "already exists" in capsys.readouterr().out
