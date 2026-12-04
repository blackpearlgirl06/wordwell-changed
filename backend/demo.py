"""Ready-made demo classroom for presentations.

    python -m backend.demo            # add the demo classroom to the current database (once)
    python -m backend.demo --fresh    # delete the database first and build everything again

The demo is built through the app's own API, so its data is exactly what real use produces:
a teacher with a class and assigned words, a student halfway through her studies, a new student
for the live walkthrough, three classmates for the leaderboard, and a few words searched online
in advance so the live search part is instant. With WORDWELL_DEMO=1 the landing page shows
one-click buttons for the demo accounts (see /auth/demo-accounts).
"""
import argparse
import os
from contextlib import closing
from pathlib import Path

from .db import ROOT, connect, initialize
from .seed import load_readings

PASSWORD = "wordwell-demo"
ACCOUNTS = [
    dict(key="teacher", email="teacher@wordwell-demo.com", name="Malika Karimova", role="teacher",
         about="Class code, assigned words, each student's progress and the leaderboard."),
    dict(key="aziza", email="aziza@wordwell-demo.com", name="Aziza", role="student",
         about="Halfway through: finished checks, a set in progress and a higher reading level."),
    dict(key="javohir", email="javohir@wordwell-demo.com", name="Javohir", role="student",
         about="New student: walk through the whole flow from the first article."),
]
CLASSMATES = [("Dilnoza", "dilnoza@wordwell-demo.com", 3), ("Timur", "timur@wordwell-demo.com", 2),
              ("Sardor", "sardor@wordwell-demo.com", 1)]
HOMEWORK = ["behavior", "brain", "memory", "method", "research"]   # assigned; the app suggests the first three
FOCUS = ["behavior", "brain", "memory"]       # six bundled B1-B2 articles contain all three
PERSONAL = ["develop", "improve", "skill"]    # Aziza's own words, all three in bundled B1 articles
LIVE_WORDS = ["glacier", "recycle", "telescope"]   # searched online in advance for the live part
CLASS_NAME = "English B1 · Group 3"
CLASS_CODE = "WORDWELL"


def enabled():
    return os.environ.get("WORDWELL_DEMO") == "1"


def database_file():
    url = os.environ.get("DATABASE_URL", "sqlite:///data/wordwell.sqlite3")
    path = Path(url.removeprefix("sqlite:///"))
    return path if path.is_absolute() else ROOT / path


def build(log=print):
    from fastapi.testclient import TestClient

    from . import discovery, russian
    from .main import app

    def call(client, method, path, body=None):
        response = client.request(method, path, json=body)
        if response.status_code >= 400:
            raise RuntimeError(f"{method} {path} failed: {response.status_code} {response.text}")
        return response.json() if response.content else None

    def register(name, email, role, code=""):
        client = TestClient(app)
        call(client, "POST", "/auth/register",
             dict(name=name, email=email, password=PASSWORD, role=role, teacher_code=code))
        return client

    def add_words(client, words):
        for word in words:
            call(client, "POST", "/me/words", {"lemma": word, "confirm_spelling": True})

    def read_set(client, mode, focus, ratings, wrong=(), check=True):
        """Read up to len(ratings) articles with those ratings; answer and close the check if reached."""
        query = "&".join("words=" + word for word in focus)
        topics = call(client, "GET", f"/topics?mode={mode}&{query}")["topics"]
        plan = call(client, "POST", "/plans", {"mode": mode, "topic": topics[0]["topic"], "focus_words": focus})
        for rating in ratings:
            if plan["state"] != "reading":
                break
            plan = call(client, "POST", f"/readings/{plan['reading']['id']}/finish",
                        {"plan_id": plan["id"], "rating": rating})
        if plan["state"] == "quiz" and check:
            quiz = call(client, "POST", f"/plans/{plan['id']}/quiz")
            for item in quiz["items"]:
                expected = item["word"] if item.get("context") else (russian.meaning(item["word"]) or item["word"])
                options = item.get("options") or []
                if item["word"] in wrong:
                    answer = next((option for option in options if option != expected), "не знаю")
                else:
                    answer = expected
                call(client, "POST", f"/quiz-items/{item['id']}/answer", {"answer": answer})
            call(client, "POST", f"/quizzes/{quiz['id']}/complete")
        return plan

    teacher_info, aziza_info, javohir_info = ACCOUNTS
    teacher = register(teacher_info["name"], teacher_info["email"], "teacher")
    room = call(teacher, "GET", "/auth/me")["classroom"]
    with closing(connect()) as db:  # a clear class name and a code that is easy to type on stage
        if not db.execute("SELECT 1 FROM classes WHERE access_code=? AND id<>?", (CLASS_CODE, room["id"])).fetchone():
            db.execute("UPDATE classes SET name=?,access_code=? WHERE id=?", (CLASS_NAME, CLASS_CODE, room["id"]))
    room = call(teacher, "GET", "/auth/me")["classroom"]
    call(teacher, "POST", f"/classes/{room['id']}/words", {"words": ", ".join(HOMEWORK)})
    code = room["access_code"]
    log(f"Class '{room['name']}' with code {code}; assigned {', '.join(HOMEWORK)}")

    aziza = register(aziza_info["name"], aziza_info["email"], "student", code)
    add_words(aziza, PERSONAL + ["photosynthesis"])
    read_set(aziza, "homework", FOCUS, ["Good", "Easy", "Good"], wrong={"behavior"})
    read_set(aziza, "personal", PERSONAL, ["Easy", "Easy", "Good"])
    read_set(aziza, "personal", PERSONAL, ["Good", "Good", "Good"])   # recall round: words move to Recall
    read_set(aziza, "homework", FOCUS, ["Good"], check=False)   # second set in progress: 1 of 3 read
    log("Aziza: three finished sets and checks, one set in progress")

    javohir = register(javohir_info["name"], javohir_info["email"], "student", code)
    add_words(javohir, ["curious"])
    log("Javohir: joined the class, nothing read yet")

    for index, (name, email, articles) in enumerate(CLASSMATES):
        classmate = register(name, email, "student", code)
        read_set(classmate, "homework", FOCUS, ["Good"] * articles, check=index == 0)
    log("Classmates: " + ", ".join(name for name, _, _ in CLASSMATES))

    if discovery.live_search_enabled():
        with closing(connect()) as db:
            for word in LIVE_WORDS:
                try:
                    discovery.search_and_store(db, word)
                    found = db.execute("SELECT COUNT(DISTINCT reading_id) FROM reading_lemmas WHERE lemma=?",
                                       (word,)).fetchone()[0]
                    log(f"Online search ready for '{word}': {found} articles")
                except Exception as error:  # the demo still works; the search just runs live
                    log(f"Online search for '{word}' skipped: {error}")


def main():
    parser = argparse.ArgumentParser(description="Build the Wordwell demo classroom.")
    parser.add_argument("--fresh", action="store_true", help="delete the database first and start over")
    args = parser.parse_args()
    if args.fresh:
        target = database_file()
        for suffix in ("", "-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
    with closing(connect()) as db:
        initialize(db)
        if not db.execute("SELECT COUNT(*) FROM readings").fetchone()[0]:
            load_readings(db, ROOT / "data" / "readings.jsonl")
        if db.execute("SELECT 1 FROM accounts WHERE email=?", (ACCOUNTS[0]["email"],)).fetchone():
            print("The demo classroom already exists. Use --fresh to rebuild it.")
            return
    build()
    print(f"Demo ready. Log in with any demo email and the password '{PASSWORD}', "
          "or set WORDWELL_DEMO=1 to show one-click demo buttons.")


if __name__ == "__main__":
    main()
