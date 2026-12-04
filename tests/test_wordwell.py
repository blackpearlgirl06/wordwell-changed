from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import discovery, engine, russian
from backend.auth import digest
from backend.db import ROOT, connect, initialize
from backend.main import app
from backend.seed import load_readings


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path_factory.mktemp("wordwell") / "test.sqlite3"))
        settings.setenv("LLM_API_KEY", "")
        with closing(connect()) as db:
            initialize(db)
            load_readings(db, ROOT / "data" / "readings.jsonl")
            db.execute("INSERT INTO users(id,name,role) VALUES('teacher','Test teacher','teacher')")
            db.execute("INSERT INTO classes(id,name,teacher_id) VALUES('intermediate','Test class','teacher')")
            words = ("brain", "memory", "think", "research", "study", "support",
                     "example", "effect", "health", "improve", "process", "learn")
            for student in FOCUS:
                db.execute("INSERT INTO users(id,name,role) VALUES(?,?,'student')", (student, student))
                db.execute("INSERT INTO class_members VALUES('intermediate',?)", (student,))
                db.executemany("""INSERT INTO student_words(student_id,lemma,source,meaning)
                                VALUES(?,?,'teacher',?)""", [(student, word, russian.meaning(word)) for word in words])
            db.execute("UPDATE student_words SET status='recognized' WHERE student_id='aziza' AND lemma='think'")
            db.execute("""UPDATE student_words SET status='recalled',delayed_success=2,next_check_at=?
                       WHERE student_id='malika' AND lemma='research'""",
                       ((datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),))
            db.execute("""INSERT INTO student_words(student_id,lemma,source,meaning)
                       VALUES('aziza','understand','personal',?)""", (russian.meaning("understand"),))
            for actor in ("teacher","aziza","javohir","malika"):
                db.execute("INSERT INTO sessions VALUES(?,?,?)",
                           (digest(actor),actor,(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()))
        with TestClient(app) as test_client:
            yield test_client


def request(client, user, method, path, body=None):
    response = client.request(method, path, headers={"Cookie": "wordwell_session="+user}, json=body)
    assert response.is_success, (path, response.text)
    return response.json()


FOCUS = {"aziza":["brain","memory","think"],"malika":["brain","memory","think"],
         "javohir":["research","study","support"]}


def available_topics(client,user):
    query = "&".join("words="+word for word in FOCUS[user])
    return request(client,user,"GET","/topics?mode=homework&"+query)


def start(client,user,topic,mode="homework"):
    return request(client,user,"POST","/plans",{"mode":mode,"topic":topic,"focus_words":FOCUS[user]})


def close_cycle(client,user,plan):
    titles = set()
    source_urls = set()
    for index in range(3):
        assert plan["state"] == "reading"
        reading = plan["reading"]
        assert reading["article_number"] == index + 1
        assert reading["id"] not in titles
        titles.add(reading["id"])
        assert reading["source_url"] not in source_urls
        source_urls.add(reading["source_url"])
        assert reading["attribution"] and reading["source_url"].startswith("https://")
        assert reading["spans"] and "×" in reading["reason"]
        assert len({span["lemma"] for span in reading["spans"]}) >= 2
        assert reading["focus_words"] == plan["focus_words"]
        resumed = request(client,user,"GET","/plans/current?mode="+plan["mode"])
        assert resumed["reading"]["id"] == reading["id"]
        plan = request(client,user,"POST",f"/readings/{reading['id']}/finish",{"plan_id":plan["id"],"rating":"Easy"})
    assert plan["state"] == "quiz"
    quiz = request(client,user,"POST",f"/plans/{plan['id']}/quiz")
    assert {item["word"] for item in quiz["items"]} >= set(plan["focus_words"])
    assert all("expected" not in item and item["submitted"] is None for item in quiz["items"])
    return plan,quiz,source_urls


def test_personalized_teacher_to_student_cycle_and_resume(client):
    assert client.get("/me/words",headers={"X-User-Id":"aziza"}).status_code == 401
    result = request(client,"teacher","POST","/classes/intermediate/words",{"words":"environment"})
    assert result["words"] == ["environment"]
    teacher_view = request(client,"teacher","GET","/classes/intermediate/students/aziza")
    assert {word["source"] for word in teacher_view["words"]} == {"teacher"}
    assert any(word["lemma"] == "environment" for word in teacher_view["words"])
    assert client.get("/classes/intermediate/students/aziza",headers={"Cookie":"wordwell_session=javohir"}).status_code == 403
    person = request(client,"aziza","GET","/me/words?filter=personal")
    assert all(word["source"] == "personal" for word in person)

    az = available_topics(client,"aziza")
    ja = available_topics(client,"javohir")
    common = {entry["topic"] for entry in az["topics"]} & {entry["topic"] for entry in ja["topics"]}
    assert common
    topic = "Psychology" if "Psychology" in common else sorted(common)[0]
    a, b = start(client,"aziza",topic), start(client,"javohir",topic)
    assert a["focus_words"] != b["focus_words"]
    assert a["reading"]["id"] != b["reading"]["id"]
    assert a["reading"]["reason"] != b["reading"]["reason"]
    article = a["reading"]
    span = article["spans"][0]
    assert article["paragraphs"][span["paragraph"]][span["start"]:span["end"]].strip()
    gloss = request(client,"aziza","GET",f"/gloss?reading={article['id']}&span={span['id']}")
    assert gloss["russian"] and gloss["origin"] in {"context_rule","dictionary"}

    plan, quiz, source_urls = close_cycle(client,"aziza",a)
    fail = next(item["word"] for item in quiz["items"] if item["kind"] == "recognition")
    retained = set(plan["focus_words"])
    recalled = set()
    for item in quiz["items"]:
        expected = russian.meaning(item["word"])
        if item["word"] == fail:
            expected = next(option for option in item["options"] if option != expected)
        result = request(client,"aziza","POST",f"/quiz-items/{item['id']}/answer",{"answer":expected.replace("‘","'")})
        assert result["correct"] == (item["word"] != fail)
        if item["kind"] == "recall" and result["correct"]:
            recalled.add(item["word"])
        resumed = request(client,"aziza","GET","/plans/current")
        assert resumed["quiz"]["id"] == quiz["id"]
        assert next(q["submitted"] for q in resumed["quiz"]["items"] if q["id"] == item["id"]) is not None
    next_plan = request(client,"aziza","POST",f"/quizzes/{quiz['id']}/complete")
    rotation = next_plan["rotation"]
    assert rotation["removed"] in recalled
    assert rotation["added"] not in retained
    assert set(next_plan["focus_words"]) == retained
    assert next_plan["state"] == "need_topic" and next_plan["reading"] is None
    next_focus = [rotation["added"] if word == rotation["removed"] else word for word in next_plan["focus_words"]]
    confirmed = request(client,"aziza","POST",f"/plans/{plan['id']}/confirm-focus")
    assert confirmed["focus_words"] == next_focus and confirmed["rotation"] is None
    assert request(client,"aziza","GET","/plans/current")["focus_words"] == next_focus
    candidates = request(client,"aziza","GET","/topics?mode=homework&"+"&".join("words="+word for word in next_focus))
    assert candidates["topics"]
    updated = request(client,"aziza","POST","/plans",{"mode":"homework",
                      "topic":candidates["topics"][0]["topic"],"focus_words":next_focus})
    assert updated["focus_words"] == next_focus
    assert updated["reading"]["source_url"] not in source_urls
    assert next_plan["cycle"] == 2 and next_plan["allowed_levels"][-1] == "B2"
    retried = request(client,"aziza","POST",f"/quizzes/{quiz['id']}/complete")
    assert retried["cycle"] == 2


def test_delayed_review_can_reach_mastered(client):
    topics = available_topics(client,"malika")
    assert topics["topics"]
    plan, quiz, _ = close_cycle(client,"malika",start(client,"malika",topics["topics"][0]["topic"]))
    delayed = [item for item in quiz["items"] if item["kind"] == "delayed"]
    assert delayed
    result = request(client,"malika","POST",f"/quiz-items/{delayed[0]['id']}/answer",{"answer":russian.meaning(delayed[0]["word"])})
    assert result["correct"] and result["status"] == "mastered"
    assert request(client,"malika","GET","/plans/current")["id"] == plan["id"]


def test_engine_limits_schedule_and_normalization():
    now = datetime.now(timezone.utc)
    word = {"status":"recognized","next_check_at":None,"delayed_success":0,"correct_streak":1}
    result = engine.advance_word(word,"recall",True,now)
    assert result[0] == "recalled" and result[2] == (now+timedelta(days=7)).isoformat()
    for count, days in [(0,14),(1,30)]:
        word.update(status="recalled",delayed_success=count)
        assert engine.advance_word(word,"delayed",True,now)[2] == (now+timedelta(days=days)).isoformat()
    word.update(status="recalled",delayed_success=2)
    assert engine.advance_word(word,"delayed",True,now)[0] == "mastered"
    assert engine.advance_word(word,"delayed",False,now)[0] == "recognized"
    assert engine.adapt_levels(["A2","B1"],["Hard","Good","Hard"]) == ["A2"]
    assert russian.grade("child","ребёнок","РЕБЕНОК")["correct"]
    assert not russian.grade("learn","учиться","вода")["correct"]
    assert not russian.grade("learn","учиться","")["correct"]


def test_real_accounts_unlock_homework_and_save_progress(client):
    creds = {"email":"teacher@example.test","password":"teacher-example-2026"}
    teacher = client.post("/auth/register",json={**creds,"name":"Teacher","role":"teacher"})
    assert teacher.status_code == 201
    room = teacher.json()["classroom"]
    assigned = client.post(f"/classes/{room['id']}/words",json={"words":"brain,memory,think"})
    assert assigned.json()["assigned"] == 3
    assert client.post("/auth/logout").status_code == 204

    creds = {"email":"learner@example.test","password":"learner-example-2026"}
    pupil = client.post("/auth/register",json={**creds,"name":"Learner"})
    assert pupil.status_code == 201
    assert pupil.json()["classroom"] is None
    assert client.get("/me/words").json() == []
    assert client.get("/topics?mode=homework").status_code == 403
    assert client.post("/classes/join",json={"code":"wrong"}).status_code == 404
    joined = client.post("/classes/join",json={"code":room["access_code"].lower()})
    assert joined.json()["classroom"]["id"] == room["id"]
    assert "access_code" not in joined.json()["classroom"]
    assert {word["lemma"] for word in client.get("/me/words?filter=teacher").json()} == {"brain","memory","think"}
    assert client.get("/topics?mode=homework&words=support").status_code == 422

    plan = client.post("/plans",json={"mode":"homework","topic":"Psychology","focus_words":["brain","memory","think"]})
    assert plan.is_success, plan.text
    plan = plan.json()
    finished = client.post("/readings/"+plan["reading"]["id"]+"/finish",json={"plan_id":plan["id"],"rating":"Good"})
    assert finished.is_success
    assert client.post("/auth/logout").status_code == 204
    assert client.get("/plans/current").status_code == 401
    assert client.post("/auth/login",json={**creds,"password":"wrong-password"}).status_code == 401
    assert client.post("/auth/login",json=creds).is_success
    assert client.get("/plans/current").json()["in_cycle"] == 1
    assert client.post("/auth/logout").status_code == 204


def test_accounts_find_new_words_and_keep_mode_progress(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "classroom.sqlite3"))
    monkeypatch.setenv("WORDWELL_LIVE_SEARCH", "1")
    with closing(connect()) as db:
        initialize(db)
        load_readings(db, ROOT / "data" / "readings.jsonl")

    searches = []

    def pages(language, **params):
        searches.append((language, params["gsrsearch"]))
        names = ["Wooden instruments", "School music ensembles", "Percussion technique"]
        return [dict(pageid=900001 + index, lastrevid=900100 + index, title=title,
                     extract="Students can play the xylophone in a group or alone. At first they practice striking the wooden bars with a pair of small mallets. A class can compare the sound as players change their speed and use different notes. This helps learners listen to one another and keep a steady beat.")
                for index, title in enumerate(names)] + [
            dict(pageid=900004, lastrevid=900104, title="Unrelated article", extract="This result does not contain the target word. " * 8)
        ]

    monkeypatch.setattr(discovery, "wiki_pages", pages)
    with TestClient(app) as classroom:
        teacher = classroom.post("/auth/register", json={"name": "Teacher", "email": "teacher@example.test",
                                 "password": "teacher-example-2026", "role": "teacher"})
        assert teacher.status_code == 201
        room = teacher.json()["classroom"]
        code = room["access_code"]
        assert classroom.post(f"/classes/{room['id']}/words", json={"words": "xylophone"}).json()["added"] == 0

        student = {"name": "Student", "email": "student@example.test", "password": "student-example-2026", "role": "student"}
        assert classroom.post("/auth/register", json={**student, "teacher_code": "invalid"}).status_code == 404
        joined = classroom.post("/auth/register", json={**student, "teacher_code": code.lower()})
        assert joined.status_code == 201
        assert joined.json()["classroom"]["id"] == room["id"]
        assert any(word["lemma"] == "xylophone" for word in classroom.get("/me/words?filter=teacher").json())
        matching = classroom.get("/topics?mode=homework&words=xylophone").json()
        assert matching["cycle_size"] == 3 and sum(topic["count"] for topic in matching["topics"]) == 3
        assert searches == [("simple", '"xylophone"')]
        plan = classroom.post("/plans", json={"mode": "homework", "topic": "General", "focus_words": ["xylophone"]}).json()
        reading = plan["reading"]
        assert reading["source_url"].startswith("https://simple.wikipedia.org/")
        assert any(span["lemma"] == "xylophone" for span in reading["spans"])
        assert classroom.get(f"/gloss?reading={reading['id']}&span={reading['spans'][0]['id']}").json()["russian"] == "ксилофон"
        saved = {"paragraph": 0, "fraction": 0.67}
        assert classroom.put(f"/plans/{plan['id']}/position", json={"reading_id": reading["id"], **saved}).status_code == 204
        assert classroom.post("/auth/logout").status_code == 204
        other = {"name": "Other student", "email": "other@example.test", "password": "other-example-2026", "role": "student"}
        assert classroom.post("/auth/register", json=other).status_code == 201
        assert classroom.get("/plans/current?mode=homework").json() is None
        assert classroom.post("/auth/login", json={key: student[key] for key in ("email", "password")}).is_success
        assert classroom.get("/plans/current?mode=homework").json()["reading"]["position"] == saved
        assert classroom.get("/plans/current?mode=personal").json() is None

        assert classroom.post("/me/words", json={"lemma": "xylophone"}).is_success
        assert classroom.get("/topics?mode=personal&words=xylophone").json()["topics"]
        assert len(searches) == 1
        sources = set()
        for _ in range(3):
            article = plan["reading"]
            sources.add(article["source_url"])
            plan = classroom.post(f"/readings/{article['id']}/finish", json={"plan_id": plan["id"]}).json()
        assert len(sources) == 3 and plan["state"] == "quiz"
        question = classroom.post(f"/plans/{plan['id']}/quiz").json()["items"][0]
        assert classroom.post(f"/quiz-items/{question['id']}/answer", json={"answer": "ксилофон"}).json()["correct"]
        assert classroom.get("/plans/current?mode=homework").json()["quiz"]["items"][0]["submitted"] == "ксилофон"
        assert classroom.get("/me/progress").json() == {
            "homework": {"articles": 3, "checks": 0}, "personal": {"articles": 0, "checks": 0},
        }


def test_vocabulary_fills_missing_russian_meanings_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "translations.sqlite3"))
    monkeypatch.setenv("WORDWELL_LIVE_SEARCH", "1")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setattr(russian, "_found", {})
    monkeypatch.setattr(russian, "_missed", {})
    definitions = {"initial": "начальный", "coherent": "связный", "persistent": "настойчивый"}
    monkeypatch.setattr(russian, "_wiktionary", lambda lemma: definitions.get(lemma, ""))
    with closing(connect()) as db:
        initialize(db)

    def register(client, name, role="student", **extra):
        email = name.lower().replace(" ", ".") + "@example.test"
        credentials = {"name": name, "email": email, "password": "test-pass-only", "role": role}
        result = client.post("/auth/register", json={**credentials, **extra})
        assert result.status_code == 201, result.text
        return result.json()

    with TestClient(app) as teacher, TestClient(app) as student, TestClient(app) as new_student:
        room = register(teacher, "Teacher", "teacher")["classroom"]
        student_profile = register(student, "Student")
        assignment = f"/classes/{room['id']}/words"
        assert teacher.post(assignment, json={"words": "initial"}).json()["assigned"] == 1
        assert student.post("/classes/join", json={"code": room["access_code"]}).is_success
        assert student.get("/me/words?filter=teacher").json()[0]["meaning"] == "начальный"
        register(new_student, "New Student", teacher_code=room["access_code"])
        assert new_student.get("/me/words?filter=teacher").json()[0]["meaning"] == "начальный"
        assert teacher.post(assignment, json={"words": "coherent"}).json()["added"] == 2
        assert {entry["meaning"] for entry in student.get("/me/words?filter=teacher").json()} == {"начальный", "связный"}

        def add_personal(lemma, meaning=""):
            added = student.post("/me/words", json={"lemma": lemma, "meaning": meaning, "confirm_spelling": True})
            assert added.is_success, added.text
            return added.json()["meaning"]

        assert add_personal("initial") == "начальный"
        assert add_personal("initial", "исходный") == "исходный"
        assert add_personal("initial") == "исходный"
        with closing(connect()) as db:
            db.execute("""INSERT INTO student_words(student_id,lemma,source,meaning)
                          VALUES(?,'persistent','personal','')""", (student_profile["id"],))
        assert {entry["lemma"]: entry["meaning"] for entry in student.get("/me/words?filter=personal").json()} == {
            "initial": "исходный", "persistent": "настойчивый",
        }
        with closing(connect()) as db:
            assert db.execute("SELECT meaning FROM student_words WHERE student_id=? AND lemma='persistent'",
                              (student_profile["id"],)).fetchone()["meaning"] == "настойчивый"


def test_vocabulary_retries_a_missed_lookup_after_ten_minutes(monkeypatch):
    monkeypatch.setenv("WORDWELL_LIVE_SEARCH", "1")
    monkeypatch.setenv("LLM_API_KEY", "test-only")
    monkeypatch.setattr(russian, "_found", {})
    monkeypatch.setattr(russian, "_missed", {})
    times = iter([0, 0, 599, 600])
    monkeypatch.setattr(russian, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(times))}))
    replies = iter(["", "начальный"])
    monkeypatch.setattr(russian, "_wiktionary", lambda _: next(replies))
    monkeypatch.setattr(russian.ai, "_ask", lambda *args: russian.Translation(russian="not Russian"))
    assert russian.reference_meaning("initial") == ""
    assert russian.reference_meaning("initial") == ""
    assert russian.reference_meaning("initial") == "начальный"
    assert russian.reference_meaning("initial") == "начальный"


def test_signed_out_session_is_rejected(client):
    details = {"name": "Sign-out test", "email": "logout@example.test", "password": "logout-example-2026"}
    assert client.post("/auth/register", json=details).status_code == 201
    token = client.cookies["wordwell_session"]
    assert client.post("/auth/logout").status_code == 204
    for endpoint in ("/auth/me", "/me/words"):
        assert client.get(endpoint).status_code == 401
        assert client.get(endpoint, headers={"Cookie": "wordwell_session=" + token}).status_code == 401
