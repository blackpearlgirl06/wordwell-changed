import hashlib
import json
import re
import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import timedelta, timezone
from difflib import get_close_matches
from functools import lru_cache
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import discovery, engine, russian, study
from .auth import current_user, enroll, enrollment_meanings, profile, router as auth_router
from .db import ROOT, connect, connection, initialize, transaction

Db = Annotated[sqlite3.Connection, Depends(connection)]
UserId = Annotated[str, Depends(current_user)]
Mode = Literal["homework", "personal"]
Rating = Literal["Easy", "Good", "Hard"]
TERM = re.compile(r"[a-z]+(?:[-'][a-z]+)*")


@asynccontextmanager
async def lifespan(_app):
    with closing(connect()) as db:
        initialize(db)
    yield


app = FastAPI(title="Wordwell API", version="2.0", lifespan=lifespan)
app.include_router(auth_router)


@app.middleware("http")
async def protect_sessions(request: Request, call_next):
    if request.method not in ("GET","HEAD","OPTIONS") and request.headers.get("sec-fetch-site") in ("cross-site","same-site"):
        return JSONResponse({"detail":"Open Wordwell directly to make changes."},status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-cache"
    elif not request.url.path.startswith("/downloads/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/assets", StaticFiles(directory=ROOT / "frontend"), name="assets")


class WordInput(BaseModel):
    lemma: str = Field(min_length=1, max_length=40)
    meaning: str = Field(default="", max_length=100)
    confirm_spelling: bool = False


class PlanInput(BaseModel):
    mode: Mode
    topic: str = Field(min_length=1, max_length=40)
    focus_words: list[str] = Field(min_length=1, max_length=3)


class FinishInput(BaseModel):
    plan_id: str = Field(min_length=1, max_length=40)
    rating: Rating = "Good"


class PositionInput(BaseModel):
    reading_id: str = Field(min_length=1, max_length=150)
    paragraph: int = Field(ge=0)
    fraction: float = Field(ge=0, le=1)


class LookupInput(BaseModel):
    reading_id: str = Field(min_length=1, max_length=150)
    paragraph: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(ge=1)


class AnswerInput(BaseModel):
    answer: str = Field(max_length=180)


class AssignmentInput(BaseModel):
    words: str = Field(min_length=1, max_length=600)


class VisibilityInput(BaseModel):
    visible: bool


def actor(db, user_id, role):
    user = db.execute("SELECT * FROM users WHERE id=? AND role=?", (user_id, role)).fetchone()
    if not user:
        raise HTTPException(403, "This action is available to " + role + " profiles.")
    return user


def classroom(db, teacher, class_id):
    actor(db, teacher, "teacher")
    row = db.execute("SELECT * FROM classes WHERE id=? AND teacher_id=?", (class_id, teacher)).fetchone()
    if not row:
        raise HTTPException(404, "Class not found.")
    return row


def term_value(value):
    word = value.strip().lower().replace("’", "'")
    if len(word) > 40 or not TERM.fullmatch(word):
        raise HTTPException(422, "Enter an English word using letters, an apostrophe, or a hyphen.")
    return word


@lru_cache(maxsize=1)
def common_words():
    try:
        from wordfreq import top_n_list
        return top_n_list("en", 18_000)
    except ImportError:
        return []


def spelling(word):
    if len(word) < 5 or russian.meaning(word) or word in common_words():
        return None
    try:
        from wordfreq import zipf_frequency
        if zipf_frequency(word, "en") > 0:
            return None
        choices = get_close_matches(word, common_words(), n=3, cutoff=0.86)
        return next((choice for choice in choices if choice.isalpha() and len(choice) >= 4), None)
    except ImportError:
        return None


def word_view(row, counts=None):
    data = {key: row[key] for key in ("lemma", "source", "status", "exposures", "correct_streak", "next_check_at", "last_result")}
    data["meaning"] = row["meaning"] or russian.meaning(row["lemma"])
    data["reading_count"] = (counts or {}).get(row["lemma"], 0)
    if data["source"] == "teacher":
        data["last_failed_at"] = row["last_failed_at"]
    return data


def accessible_reading(db, user_id, reading_id):
    exists = db.execute("""
        SELECT 1 FROM reading_plans WHERE student_id=? AND current_reading=?
        UNION SELECT 1 FROM reads WHERE student_id=? AND reading_id=?
    """, (user_id, reading_id, user_id, reading_id)).fetchone()
    if not exists:
        raise HTTPException(404, "Open this reading before using its vocabulary.")


@app.get("/", include_in_schema=False)
@app.get("/login", include_in_schema=False)
@app.get("/register", include_in_schema=False)
def home():
    return FileResponse(ROOT / "frontend" / "index.html")


@app.get("/health")
def health(db: Db):
    return {"status": "ok", "readings": study.scalar(db, "SELECT COUNT(*) FROM readings")}


class JoinInput(BaseModel):
    code: str = Field(min_length=1, max_length=32)


@app.post("/classes/join")
def join_class(payload: JoinInput, db: Db, user_id: UserId):
    actor(db,user_id,"student")
    meanings = enrollment_meanings(db, payload.code)
    with transaction(db):
        enroll(db, user_id, payload.code, meanings)
    return profile(db,user_id)


def check_mode(db, user_id, mode):
    if mode == "homework" and not db.execute("SELECT 1 FROM class_members WHERE student_id=?", (user_id,)).fetchone():
        raise HTTPException(403, "Enter your teacher’s code to unlock Homework.")


def selected_focus(db,user_id,mode,items):
    focus = list(dict.fromkeys(term_value(item) for item in items))
    if not 1 <= len(focus) <= 3:
        raise HTTPException(422, "Choose one to three focus words.")
    source = "teacher" if mode == "homework" else "personal"
    available = {row["lemma"] for row in study.words_for(db,user_id) if row["source"] == source}
    if not set(focus) <= available:
        raise HTTPException(422, "Choose words from the selected mode’s vocabulary.")
    return focus


def fill_missing_meanings(db, user_id, rows):
    meanings = russian.reference_meanings((row["lemma"] for row in rows if not row["meaning"]), limit=6)
    updates = [(value, user_id, word) for word, value in meanings.items() if value]
    if updates:
        with transaction(db):
            db.executemany("UPDATE student_words SET meaning=? WHERE student_id=? AND lemma=? AND meaning=''", updates)


@app.get("/me/words")
def my_words(db: Db, user_id: UserId, filter: str | None = Query(default=None, max_length=20)):
    actor(db, user_id, "student")
    fill_missing_meanings(db, user_id, study.words_for(db, user_id))
    counts = study.coverage(db, user_id, engine.LEVELS)
    return [word_view(row, counts) for row in study.words_for(db, user_id)
            if not filter or filter in ("all", row["source"], row["status"])]


@app.post("/me/words")
def add_word(payload: WordInput, db: Db, user_id: UserId):
    actor(db, user_id, "student")
    lemma = term_value(payload.lemma)
    if not payload.confirm_spelling and (suggestion := spelling(lemma)):
        return {"suggestion": suggestion}
    typed = payload.meaning.strip()
    existing = db.execute("""SELECT meaning FROM student_words
                             WHERE student_id=? AND lemma=? AND source='personal'""", (user_id, lemma)).fetchone()
    meaning = typed or (russian.reference_meaning(lemma) if not existing or not existing["meaning"] else "")
    with transaction(db):
        db.execute("""INSERT INTO student_words(student_id,lemma,source,meaning) VALUES(?,?,'personal',?)
                   ON CONFLICT(student_id,lemma,source) DO UPDATE SET meaning=excluded.meaning
                   WHERE ?<>'' OR (student_words.meaning='' AND excluded.meaning<>'')""",
                   (user_id, lemma, meaning, typed))
        row = db.execute("SELECT * FROM student_words WHERE student_id=? AND lemma=? AND source='personal'", (user_id, lemma)).fetchone()
    return word_view(row, study.coverage(db, user_id, engine.LEVELS))


@app.get("/topics")
def topics(db: Db, user_id: UserId, mode: Mode = "homework", words: list[str] = Query(default=[])):
    user = actor(db, user_id, "student")
    check_mode(db,user_id,mode)
    plan = db.execute("SELECT * FROM reading_plans WHERE student_id=? AND mode=?", (user_id, mode)).fetchone()
    levels, ceiling = study.level_plan(db, user)
    if words:
        focus = selected_focus(db,user_id,mode,words)
        discovery.ensure_articles(db, user_id, focus)
    else:
        source = "teacher" if mode == "homework" else "personal"
        vocabulary = [row for row in study.words_for(db, user_id) if row["source"] == source]
        focus = engine.choose_focus(vocabulary, study.coverage(db, user_id, levels), mode, study.student_now(user))
    _, pool = study.reading_pool(db, user_id, focus, levels, ceiling)
    matched = {word for article in pool for word in json.loads(article["counts"])}
    if words:
        source = "teacher" if mode == "homework" else "personal"
        for word in study.words_for(db, user_id):
            if word["source"] == source and word["lemma"] in matched and not word["meaning"]:
                if translated := russian.reference_meaning(word["lemma"]):
                    db.execute("""UPDATE student_words SET meaning=? WHERE student_id=? AND lemma=? AND source=? AND meaning=''""",
                               (translated, user_id, word["lemma"], source))
    unmatched = [word for word in focus if word not in matched]
    # An unmatched word with indexed articles means the learner has already read all of them.
    indexed = {row["lemma"] for row in db.execute(
        f"SELECT DISTINCT lemma FROM reading_lemmas WHERE lemma IN ({','.join('?' * len(unmatched))})", unmatched)} if unmatched else set()
    return {"focus_words": focus, "topics": study.category_matches(pool, focus),
            "cycle_size": min(engine.READINGS_PER_CHECK, len({article["source_url"] for article in pool})),
            "unmatched_words": unmatched,
            "not_found_words": [word for word in unmatched if word not in indexed],
            "read_all_words": [word for word in unmatched if word in indexed],
            "searched_online": discovery.live_search_enabled(),
            "active_plan": bool(plan and plan["state"] in ("reading", "quiz"))}


@app.post("/plans")
def start_plan(payload: PlanInput, db: Db, user_id: UserId):
    user = actor(db, user_id, "student")
    check_mode(db,user_id,payload.mode)
    with transaction(db):
        existing = db.execute("SELECT * FROM reading_plans WHERE student_id=? AND mode=?", (user_id, payload.mode)).fetchone()
        if existing and existing["state"] in ("reading", "quiz"):
            return study.plan_response(db, existing)
        levels, ceiling = study.level_plan(db, user)
        focus = selected_focus(db,user_id,payload.mode,payload.focus_words)
        selection_levels, pool = study.reading_pool(db, user_id, focus, levels, ceiling)
        size = min(engine.READINGS_PER_CHECK, len({article["source_url"] for article in pool}))
        first = study.choose_reading(db, user, focus, selection_levels, payload.mode, payload.topic, remaining=size,
                                     within_set=False)
        if not first:
            raise HTTPException(409, "Choose a category with a matching unread article.")
        plan_id = existing["id"] if existing else uuid4().hex
        if existing:
            db.execute("""UPDATE reading_plans SET topic=?,focus_words=?,current_reading=?,state='reading',in_cycle=0,
                       cycle_size=?,notice=NULL,rotation=NULL WHERE id=?""", (payload.topic, json.dumps(focus), first["id"], size, plan_id))
        else:
            db.execute("""INSERT INTO reading_plans(id,student_id,mode,topic,focus_words,allowed_levels,current_reading,cycle_size,state)
                       VALUES(?,?,?,?,?,?,?,?,'reading')""",
                       (plan_id,user_id,payload.mode,payload.topic,json.dumps(focus),json.dumps(levels),first["id"],size))
        return study.plan_response(db, study.get_plan(db, user_id, plan_id))


@app.get("/plans/current")
def current_plan(db: Db, user_id: UserId, mode: Mode = "homework"):
    actor(db, user_id, "student")
    plan = db.execute("SELECT * FROM reading_plans WHERE student_id=? AND mode=?", (user_id, mode)).fetchone()
    return study.plan_response(db, plan) if plan else None


@app.put("/plans/{plan_id}/position", status_code=204)
def save_position(plan_id: str, payload: PositionInput, db: Db, user_id: UserId):
    actor(db, user_id, "student")
    with transaction(db):
        plan = study.get_plan(db, user_id, plan_id)
        if plan["state"] == "reading" and plan["current_reading"] == payload.reading_id:
            length = study.scalar(db, "SELECT json_array_length(paragraphs) FROM readings WHERE id=?", (payload.reading_id,))
            if payload.paragraph >= length:
                raise HTTPException(422, "The reading position is outside this article.")
            db.execute("""INSERT INTO reading_positions VALUES(?,?,?,?) ON CONFLICT(plan_id,reading_id)
                       DO UPDATE SET paragraph=excluded.paragraph,fraction=excluded.fraction""",
                       (plan_id, payload.reading_id, payload.paragraph, payload.fraction))


@app.get("/me/progress")
def my_progress(db: Db, user_id: UserId):
    actor(db, user_id, "student")
    rows = db.execute("""SELECT p.mode,
                      (SELECT count(*) FROM reads r WHERE r.plan_id=p.id) AS articles,
                      (SELECT count(*) FROM quizzes q WHERE q.plan_id=p.id AND q.completed=1
                       AND NOT EXISTS (SELECT 1 FROM quiz_items i WHERE i.quiz_id=q.id AND i.submitted IS NULL)) AS checks
                      FROM reading_plans p WHERE p.student_id=?""", (user_id,))
    return {"homework": {"articles": 0, "checks": 0}, "personal": {"articles": 0, "checks": 0},
            **{row["mode"]: {"articles": row["articles"], "checks": row["checks"]} for row in rows}}


@app.get("/readings/{reading_id}")
def read_article(reading_id: str, plan: str, db: Db, user_id: UserId):
    actor(db, user_id, "student")
    row = study.get_plan(db, user_id, plan)
    if row["current_reading"] != reading_id and not db.execute(
        "SELECT 1 FROM reads WHERE plan_id=? AND reading_id=?", (plan,reading_id)).fetchone():
        raise HTTPException(404, "Reading not found in this plan.")
    return study.reading_response(db, row, reading_id)


@app.post("/readings/{reading_id}/finish")
def finish(reading_id: str, payload: FinishInput, db: Db, user_id: UserId):
    user = actor(db, user_id, "student")
    with transaction(db):
        plan = study.get_plan(db, user_id, payload.plan_id)
        if db.execute("SELECT 1 FROM reads WHERE plan_id=? AND reading_id=?", (plan["id"],reading_id)).fetchone():
            return study.plan_response(db, plan)
        if plan["state"] != "reading" or plan["current_reading"] != reading_id:
            raise HTTPException(409, "Open the current reading before marking it finished.")
        db.execute("INSERT INTO reads VALUES(?,?,?,?,?,?)",
                   (user_id,reading_id,plan["id"],plan["cycle"],study.utc_now().isoformat(),payload.rating))
        study.point(db, user_id, "reading", 1)
        focus = json.loads(plan["focus_words"])
        for lemma in focus:
            count = study.scalar(db, "SELECT count FROM reading_lemmas WHERE reading_id=? AND lemma=?", (reading_id,lemma))
            word = study.word_for(db, user_id, lemma, plan["mode"])
            if count and word:
                db.execute("UPDATE student_words SET exposures=exposures+? WHERE student_id=? AND lemma=? AND source=?",
                           (count,user_id,lemma,word["source"]))
        counter = plan["in_cycle"] + 1
        if counter >= plan["cycle_size"]:
            db.execute("UPDATE reading_plans SET in_cycle=?,state='quiz',current_reading=NULL,notice=NULL WHERE id=?",
                       (counter,plan["id"]))
        else:
            levels, ceiling = study.level_plan(db, user)  # reacts to the rating just given
            levels, _ = study.reading_pool(db, user_id, focus, levels, ceiling)
            upcoming = study.choose_reading(db,user,focus,levels,plan["mode"],plan["topic"],
                                            study.covered_words(db,plan,focus),strict_topic=False,
                                            remaining=plan["cycle_size"]-counter)
            notice = f"Continuing in {upcoming['topic']} to practice the same focus words." if upcoming and upcoming["topic"] != plan["topic"] else None
            db.execute("UPDATE reading_plans SET in_cycle=?,current_reading=?,state=?,notice=? WHERE id=?",
                       (counter, upcoming["id"] if upcoming else None, "reading" if upcoming else "quiz", notice, plan["id"]))
        return study.plan_response(db, study.get_plan(db,user_id,plan["id"]))


@app.get("/gloss")
def gloss(reading: str, span: str, db: Db, user_id: UserId):
    user = actor(db, user_id, "student")
    accessible_reading(db,user_id,reading)
    word = db.execute("SELECT * FROM reading_spans WHERE reading_id=? AND id=?", (reading,span)).fetchone()
    if not word:
        raise HTTPException(404, "Word occurrence not found.")
    return cached_gloss(db, reading, word["sentence"], word["lemma"], user["level"])


def cached_gloss(db, reading_id, sentence, lemma, level, position=None):
    key = (reading_id,hashlib.sha256(sentence.encode()).hexdigest(),lemma)
    row = db.execute("SELECT russian,origin FROM russian_gloss_cache WHERE reading_id=? AND sentence_hash=? AND lemma=?",key).fetchone()
    if row:
        return dict(row)
    result = russian.gloss(sentence,lemma,level,position)
    if result["russian"]:
        db.execute("INSERT OR IGNORE INTO russian_gloss_cache VALUES(?,?,?,?,?)",(*key,result["russian"],result["origin"]))
    return result


@app.post("/lookups")
def lookup(payload: LookupInput, db: Db, user_id: UserId):
    user = actor(db, user_id, "student")
    accessible_reading(db,user_id,payload.reading_id)
    raw = study.scalar(db, "SELECT paragraphs FROM readings WHERE id=?", (payload.reading_id,))
    paragraphs = json.loads(raw)
    if payload.paragraph >= len(paragraphs) or payload.end <= payload.start or payload.end > len(paragraphs[payload.paragraph]):
        raise HTTPException(422, "Choose a word in this reading.")
    paragraph = paragraphs[payload.paragraph]
    word = term_value(paragraph[payload.start:payload.end])
    if (payload.start > 0 and paragraph[payload.start-1].isalpha()) or (payload.end < len(paragraph) and paragraph[payload.end].isalpha()):
        raise HTTPException(422, "Select a complete word.")
    span = db.execute("SELECT lemma,sentence FROM reading_spans WHERE reading_id=? AND paragraph=? AND start=? AND end=?",
                      (payload.reading_id,payload.paragraph,payload.start,payload.end)).fetchone()
    if span:
        meaning = {"lemma":span["lemma"], **cached_gloss(db,payload.reading_id,span["sentence"],span["lemma"],user["level"])}
    else:
        starts = [m.end() for m in re.finditer(r"[.!?]\s+",paragraph[:payload.start])]
        start = starts[-1] if starts else 0
        stop_match = re.search(r"[.!?](?:\s|$)",paragraph[payload.end:])
        end = payload.end + stop_match.end() if stop_match else len(paragraph)
        meaning = {"lemma":word, **russian.gloss(paragraph[start:end],word,user["level"],payload.start-start)}
    db.execute("INSERT INTO lookups(student_id,lemma,reading_id,at) VALUES(?,?,?,?)",
               (user_id, meaning["lemma"], payload.reading_id, study.utc_now().isoformat()))
    return meaning


@app.post("/plans/{plan_id}/quiz")
def quiz(plan_id: str, db: Db, user_id: UserId):
    user = actor(db,user_id,"student")
    with transaction(db):
        plan = study.get_plan(db,user_id,plan_id)
        if plan["state"] != "quiz":
            raise HTTPException(409, "Finish this set of readings to open the check.")
        return study.quiz_response(db,study.build_quiz(db,plan,user))


@app.post("/quiz-items/{item_id}/answer")
def answer(item_id: str, payload: AnswerInput, db: Db, user_id: UserId):
    user = actor(db,user_id,"student")
    owned_item = """SELECT i.*,q.completed,p.state FROM quiz_items i JOIN quizzes q ON q.id=i.quiz_id
                    JOIN reading_plans p ON p.id=q.plan_id WHERE i.id=? AND p.student_id=?"""
    item = db.execute(owned_item, (item_id,user_id)).fetchone()
    if not item:
        raise HTTPException(404, "Question not found.")
    if item["submitted"] is not None:
        return study.item_result(item)
    if item["state"] != "quiz" or item["completed"]:
        raise HTTPException(409, "This check is already closed.")
    if item["kind"] == "recognition":
        if payload.answer not in json.loads(item["options"])["options"]:
            raise HTTPException(422, "Select one of the available answers.")
        correct = payload.answer == item["answer"]
        feedback = "Correct." if correct else "Review the meaning and try it again in a later check."
    else:
        graded = russian.grade(item["word"],item["answer"],payload.answer)
        correct, feedback = graded["correct"], graded["feedback"]
    with transaction(db):
        item = db.execute(owned_item, (item_id,user_id)).fetchone()
        if item["submitted"] is not None:
            return study.item_result(item)
        word = db.execute("SELECT * FROM student_words WHERE student_id=? AND lemma=? AND source=?",
                          (user_id,item["word"],item["source"])).fetchone()
        status, delayed, due, failed, streak = engine.advance_word(word,item["kind"],correct,study.student_now(user))
        db.execute("""UPDATE student_words SET status=?,delayed_success=?,next_check_at=?,last_failed_at=?,
                   correct_streak=?,last_result=? WHERE student_id=? AND lemma=? AND source=?""",
                   (status,delayed,due,failed,streak,int(correct),user_id,item["word"],item["source"]))
        db.execute("UPDATE quiz_items SET submitted=?,correct=?,feedback=?,resulting_status=? WHERE id=?",
                   (payload.answer,int(correct),feedback,status,item_id))
        if correct:
            study.point(db,user_id,item["kind"],{"recognition":2,"recall":5,"delayed":10}[item["kind"]])
        return study.item_result(db.execute(owned_item,(item_id,user_id)).fetchone())


@app.post("/quizzes/{quiz_id}/complete")
def complete_quiz(quiz_id: str, db: Db, user_id: UserId):
    return close_quiz(db, user_id, quiz_id, require_all=True)


@app.post("/quizzes/{quiz_id}/skip")
def skip_quiz(quiz_id: str, db: Db, user_id: UserId):
    """Close a check without answering it. Unanswered words keep their stage; the set moves on."""
    return close_quiz(db, user_id, quiz_id, require_all=False)


def close_quiz(db, user_id, quiz_id, require_all):
    user = actor(db,user_id,"student")
    with transaction(db):
        q = db.execute("""SELECT q.* FROM quizzes q JOIN reading_plans p ON p.id=q.plan_id
                       WHERE q.id=? AND p.student_id=?""", (quiz_id,user_id)).fetchone()
        if not q:
            raise HTTPException(404, "Check not found.")
        plan = study.get_plan(db,user_id,q["plan_id"])
        if q["completed"]:
            return json.loads(q["result"]) if q["result"] else study.plan_response(db,plan)
        items = db.execute("SELECT * FROM quiz_items WHERE quiz_id=?", (quiz_id,)).fetchall()
        if require_all and any(row["submitted"] is None for row in items):
            raise HTTPException(409, "Finish every question first.")
        old_focus = json.loads(plan["focus_words"])
        mastered = {row["word"] for row in items if row["resulting_status"] == "mastered"}
        recalled = {row["word"] for row in items if row["kind"] == "recall" and row["correct"]}
        levels, _ = study.level_plan(db, user)
        source = "teacher" if plan["mode"] == "homework" else "personal"
        counts = study.coverage(db,user_id,levels)
        available = [row for row in study.words_for(db,user_id) if row["source"] == source]
        replacements = engine.choose_focus(available,counts,plan["mode"],study.student_now(user),old_focus)
        focus = [word for word in old_focus if word not in mastered]
        _, rotation = engine.rotate_focus(focus,recalled,replacements)
        if rotation["added"]:
            rotation["reason"] = f"Suggested swap: {rotation['removed']} → {rotation['added']}."
        db.execute("""UPDATE reading_plans SET focus_words=?,cycle=cycle+1,in_cycle=0,allowed_levels=?,current_reading=NULL,
                   state='need_topic',rotation=?,notice=NULL WHERE id=?""",
                   (json.dumps(focus),json.dumps(levels),json.dumps(rotation),plan["id"]))
        result = study.plan_response(db,study.get_plan(db,user_id,plan["id"]))
        db.execute("UPDATE quizzes SET completed=1,result=? WHERE id=?", (json.dumps(result),quiz_id))
        return result


@app.post("/plans/{plan_id}/confirm-focus")
def confirm_focus(plan_id: str, db: Db, user_id: UserId):
    actor(db,user_id,"student")
    with transaction(db):
        plan = study.get_plan(db,user_id,plan_id)
        rotation = json.loads(plan["rotation"]) if plan["rotation"] else None
        if plan["state"] != "need_topic":
            raise HTTPException(409,"Finish the current study cycle before changing focus words.")
        if rotation and rotation.get("added"):
            focus = [rotation["added"] if word == rotation["removed"] else word
                     for word in json.loads(plan["focus_words"])]
            focus = selected_focus(db,user_id,plan["mode"],focus)
            db.execute("UPDATE reading_plans SET focus_words=?,rotation=NULL WHERE id=?",
                       (json.dumps(focus),plan_id))
        return study.plan_response(db,study.get_plan(db,user_id,plan_id))


@app.post("/classes/{class_id}/words")
def assign_words(class_id: str, payload: AssignmentInput, db: Db, user_id: UserId):
    classroom(db,user_id,class_id)
    terms = list(dict.fromkeys(term_value(value) for value in payload.words.split(",") if value.strip()))
    if not terms or len(terms) > 30:
        raise HTTPException(422, "Enter between 1 and 30 comma-separated words.")
    meanings = russian.reference_meanings(terms)
    added = assigned = 0
    with transaction(db):
        students = db.execute("SELECT student_id FROM class_members WHERE class_id=?", (class_id,)).fetchall()
        for word in terms:
            assigned += db.execute("INSERT OR IGNORE INTO class_assignments VALUES(?,?)", (class_id,word)).rowcount
            meaning = meanings[word]
            for student in students:
                cursor = db.execute("""INSERT OR IGNORE INTO student_words(student_id,lemma,source,meaning)
                                      VALUES(?,?,'teacher',?)""", (student["student_id"],word,meaning))
                added += cursor.rowcount
                if meaning and not cursor.rowcount:
                    db.execute("""UPDATE student_words SET meaning=? WHERE student_id=? AND lemma=?
                                  AND source='teacher' AND meaning=''""", (meaning, student["student_id"], word))
    return {"added":added,"assigned":assigned,"words":terms}


@app.get("/classes/{class_id}/students")
def students(class_id: str, db: Db, user_id: UserId):
    classroom(db,user_id,class_id)
    result = []
    for u in db.execute("""SELECT u.id,u.name,u.level FROM class_members m JOIN users u ON u.id=m.student_id
                        WHERE m.class_id=? ORDER BY u.name""", (class_id,)):
        stages = dict.fromkeys(engine.STAGES,0)
        for row in study.words_for(db,u["id"]):
            if row["source"] == "teacher":
                stages[row["status"]] += 1
        result.append({**dict(u),"stages":stages})
    return result


@app.get("/classes/{class_id}/students/{sid}")
def student_detail(class_id: str, sid: str, db: Db, user_id: UserId):
    classroom(db,user_id,class_id)
    student = db.execute("""SELECT u.id,u.name,u.level FROM class_members m JOIN users u ON u.id=m.student_id
                         WHERE m.class_id=? AND u.id=?""", (class_id,sid)).fetchone()
    if not student:
        raise HTTPException(404, "Student not found.")
    fill_missing_meanings(db, sid, (row for row in study.words_for(db,sid) if row["source"] == "teacher"))
    words = []
    for row in study.words_for(db,sid):
        if row["source"] != "teacher":
            continue
        word = word_view(row)
        word["failed_delayed_checks"] = study.scalar(db, """SELECT COUNT(*) FROM quiz_items i JOIN quizzes q ON q.id=i.quiz_id
             JOIN reading_plans p ON p.id=q.plan_id WHERE p.student_id=? AND i.word=? AND i.source='teacher'
             AND i.kind='delayed' AND i.correct=0""", (sid,row["lemma"]))
        words.append(word)
    recent = [dict(entry) for entry in db.execute("""
        SELECT r.title,r.topic,d.finished_at,d.rating FROM reads d JOIN readings r ON r.id=d.reading_id
        JOIN reading_plans p ON p.id=d.plan_id WHERE d.student_id=? AND p.mode='homework' AND d.finished_at>=?
        ORDER BY d.finished_at DESC LIMIT 15""", (sid,week_start()))]
    return {"student":dict(student),"words":words,"recent_activity":recent}


def week_start():
    now = study.utc_now().astimezone(ZoneInfo("Asia/Tashkent"))
    monday = (now-timedelta(days=now.weekday())).replace(hour=0,minute=0,second=0,microsecond=0)
    return monday.astimezone(timezone.utc).isoformat()


@app.get("/classes/{class_id}/leaderboard")
def leaderboard(class_id: str, db: Db, user_id: UserId, period: Literal["weekly","all"] = "weekly"):
    row = db.execute("SELECT * FROM classes WHERE id=?", (class_id,)).fetchone()
    member = db.execute("SELECT 1 FROM class_members WHERE class_id=? AND student_id=?", (class_id,user_id)).fetchone()
    if not row or (user_id != row["teacher_id"] and not member):
        raise HTTPException(403,"This class is private.")
    if not row["leaderboard_visible"] and user_id != row["teacher_id"]:
        return {"visible":False,"entries":[]}
    threshold = week_start() if period == "weekly" else ""
    entries = [dict(entry) for entry in db.execute("""
        SELECT u.id,u.name,COALESCE(SUM(p.points),0) AS points FROM class_members m
        JOIN users u ON u.id=m.student_id LEFT JOIN point_events p ON p.student_id=u.id AND p.at>=?
        WHERE m.class_id=? GROUP BY u.id,u.name ORDER BY points DESC,u.name
    """, (threshold,class_id))]
    return {"visible":bool(row["leaderboard_visible"]),"entries":entries}


@app.patch("/classes/{class_id}/leaderboard")
def set_visibility(class_id: str, payload: VisibilityInput, db: Db, user_id: UserId):
    classroom(db,user_id,class_id)
    db.execute("UPDATE classes SET leaderboard_visible=? WHERE id=?",(int(payload.visible),class_id))
    return {"visible":payload.visible}
