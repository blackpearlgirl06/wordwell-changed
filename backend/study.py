import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from . import engine, russian


def scalar(db, sql, args=()):
    row = db.execute(sql, args).fetchone()
    return row[0] if row else None


def utc_now():
    return datetime.now(timezone.utc)


def student_now(user):
    return utc_now() + timedelta(days=user["clock_days"])


def get_plan(db, student, plan_id):
    row = db.execute("SELECT * FROM reading_plans WHERE id=? AND student_id=?", (plan_id, student)).fetchone()
    if not row:
        raise HTTPException(404, "Reading plan not found.")
    return row


def words_for(db, student):
    return db.execute("SELECT * FROM student_words WHERE student_id=? ORDER BY rowid", (student,)).fetchall()


def word_for(db, student, lemma, mode):
    preferred = "teacher" if mode == "homework" else "personal"
    return db.execute("""
        SELECT * FROM student_words WHERE student_id=? AND lemma=?
        ORDER BY (source=?) DESC LIMIT 1
    """, (student, lemma, preferred)).fetchone()


def coverage(db, student, levels):
    placeholders = ",".join("?" for _ in levels)
    rows = db.execute(f"""
        SELECT l.lemma, COUNT(DISTINCT r.source_url) AS n FROM reading_lemmas l JOIN readings r ON r.id=l.reading_id
        WHERE r.cefr_level IN ({placeholders})
        AND NOT EXISTS (SELECT 1 FROM reads d JOIN readings prior ON prior.id=d.reading_id
                        WHERE d.student_id=? AND prior.source_url=r.source_url)
        GROUP BY l.lemma
    """, (*levels, student))
    return {row["lemma"]: row["n"] for row in rows}


def focus_for(db, user, mode, levels, exclude=()):
    return engine.choose_focus(words_for(db, user["id"]), coverage(db, user["id"], levels), mode, student_now(user), exclude)


def candidates(db, student, focus, levels, topic=None):
    if not focus:
        return []
    word_slots = ",".join("?" for _ in focus)
    level_slots = ",".join("?" for _ in levels)
    args = [*focus, *levels, student]
    filter_topic = ""
    if topic:
        filter_topic = "AND r.topic=?"
        args.append(topic)
    return db.execute(f"""
        SELECT r.id,r.topic,r.cefr_level,r.word_count,r.source_url, json_group_object(l.lemma,l.count) AS counts
        FROM readings r JOIN reading_lemmas l ON l.reading_id=r.id
        WHERE l.lemma IN ({word_slots}) AND r.cefr_level IN ({level_slots})
        AND NOT EXISTS (SELECT 1 FROM reads d JOIN readings prior ON prior.id=d.reading_id
                        WHERE d.student_id=? AND prior.source_url=r.source_url)
        {filter_topic}
        GROUP BY r.id
    """, args).fetchall()


def category_matches(pool):
    sources, strong = {}, {}
    for article in pool:
        category, url = article["topic"], article["source_url"]
        sources.setdefault(category, set()).add(url)
        if len(json.loads(article["counts"])) >= 2:
            strong.setdefault(category, set()).add(url)
    order = sorted(sources, key=lambda category: (-len(strong.get(category, ())), -len(sources[category]), category))
    return [{"topic": category, "count": len(sources[category])} for category in order]


def topics_for(db, user, focus, levels):
    return category_matches(candidates(db, user["id"], focus, levels))


def reading_pool(db, student, focus, preferred_levels):
    # Include other levels when a selected word would otherwise disappear or run out.
    counts = coverage(db, student, preferred_levels)
    levels = preferred_levels if all(counts.get(word, 0) >= engine.READINGS_PER_CHECK for word in focus) else engine.LEVELS
    return levels, candidates(db, student, focus, levels)


def choose_reading(db, user, focus, levels, mode, topic):
    pool = candidates(db, user["id"], focus, levels, topic)
    if not pool:
        return None
    weights = {
        lemma: engine.STATUS_WEIGHTS[word["status"]]
        for lemma in focus if (word := word_for(db, user["id"], lemma, mode))
    }
    # Stable ordering keeps recommendations predictable for the same inputs.
    return min(pool, key=lambda row: (-engine.reading_score(json.loads(row["counts"]), weights,
                    row["cefr_level"], user["level"], row["word_count"]), row["id"]))


def reading_response(db, plan, reading_id):
    article = db.execute("SELECT * FROM readings WHERE id=?", (reading_id,)).fetchone()
    if not article:
        raise HTTPException(404, "Reading not found.")
    focus = json.loads(plan["focus_words"])
    active = {
        term for term in focus
        if (word := word_for(db, plan["student_id"], term, plan["mode"])) and word["status"] != "mastered"
    }
    spans = [dict(span) for span in db.execute(
        """SELECT id,lemma,paragraph,start,end FROM reading_spans WHERE reading_id=?
        ORDER BY paragraph,start""", (reading_id,)
    ) if span["lemma"] in active]
    counts = {row["lemma"]: row["count"] for row in db.execute(
        "SELECT lemma,count FROM reading_lemmas WHERE reading_id=?", (reading_id,)
    ) if row["lemma"] in active}
    matches = ", ".join(f"{term} ×{counts[term]}" for term in focus if term in counts)
    position = db.execute("SELECT paragraph,fraction FROM reading_positions WHERE plan_id=? AND reading_id=?",
                          (plan["id"], reading_id)).fetchone()
    return {
        "id": article["id"], "title": article["title"], "topic": article["topic"], "cefr_level": article["cefr_level"],
        "paragraphs": json.loads(article["paragraphs"]), "spans": spans, "focus_words": focus,
        "part": article["part"], "parts": article["parts"], "attribution": article["attribution"],
        "source_url": article["source_url"], "license": article["license"],
        "reason": f"{matches} · {article['cefr_level']}" if matches else article["cefr_level"],
        "article_number": min(plan["cycle_size"], plan["in_cycle"] + 1), "position": dict(position) if position else None,
    }


def plan_response(db, plan):
    quiz = db.execute("SELECT * FROM quizzes WHERE plan_id=? AND cycle=?", (plan["id"], plan["cycle"])).fetchone()
    return {
        **{key: plan[key] for key in ("id", "mode", "topic", "cycle", "in_cycle", "cycle_size", "state", "notice")},
        "focus_words": json.loads(plan["focus_words"]), "allowed_levels": json.loads(plan["allowed_levels"]),
        "reading": reading_response(db, plan, plan["current_reading"]) if plan["state"] == "reading" else None,
        "quiz": quiz_response(db, quiz) if quiz and plan["state"] == "quiz" else None,
        "rotation": json.loads(plan["rotation"]) if plan["rotation"] else None,
    }


def point(db, student, kind, value):
    db.execute("INSERT INTO point_events(student_id,kind,points,at) VALUES(?,?,?,?)",
               (student, kind, value, utc_now().isoformat()))


def item_result(row):
    return {
        "correct": bool(row["correct"]), "feedback": row["feedback"], "expected": row["answer"],
        "status": row["resulting_status"], "submitted": row["submitted"],
    }


def quiz_response(db, quiz):
    items = []
    for row in db.execute("SELECT * FROM quiz_items WHERE quiz_id=? ORDER BY rowid", (quiz["id"],)):
        saved = json.loads(row["options"])
        item = {key: row[key] for key in ("id", "word", "kind", "submitted")}
        item.update(saved)
        if row["submitted"] is not None:
            item["result"] = item_result(row)
        items.append(item)
    return {"id": quiz["id"], "items": items}


def build_quiz(db, plan, user):
    found = db.execute("SELECT * FROM quizzes WHERE plan_id=? AND cycle=?", (plan["id"], plan["cycle"])).fetchone()
    if found:
        return found
    quiz_id = uuid4().hex
    db.execute("INSERT INTO quizzes(id,plan_id,cycle) VALUES(?,?,?)", (quiz_id, plan["id"], plan["cycle"]))
    focus = json.loads(plan["focus_words"])
    encountered = {row[0] for row in db.execute("""
        SELECT DISTINCT l.lemma FROM reads r JOIN reading_lemmas l ON l.reading_id=r.reading_id
        WHERE r.plan_id=? AND r.cycle=?
    """, (plan["id"], plan["cycle"]))}
    source = "teacher" if plan["mode"] == "homework" else "personal"
    due = db.execute("""
        SELECT * FROM student_words WHERE student_id=? AND source=? AND status='recalled' AND next_check_at<=?
        ORDER BY next_check_at,lemma
    """, (user["id"], source, student_now(user).isoformat())).fetchall()
    selected = []
    for lemma in focus:
        word = word_for(db, user["id"], lemma, plan["mode"])
        if word and word["status"] != "mastered" and lemma in encountered:
            selected.append(word)
    due_words = [word for word in due if word["lemma"] not in focus]
    seen = set(focus)
    for word in due_words:
        if word["lemma"] not in seen:
            selected.append(word)
            seen.add(word["lemma"])
        if len(seen) >= len(focus) + 2:
            break
    cycle_reads = db.execute("SELECT reading_id FROM reads WHERE plan_id=? AND cycle=? ORDER BY finished_at",
                             (plan["id"], plan["cycle"])).fetchall()
    for word in selected:
        lemma = word["lemma"]
        is_due = word["status"] == "recalled" and word["next_check_at"] and word["next_check_at"] <= student_now(user).isoformat()
        kind = "delayed" if is_due else "recognition" if word["status"] == "learning" else "recall"
        expected = word["meaning"] or russian.meaning(lemma)
        context = None
        if not expected:
            for entry in cycle_reads:
                span = db.execute("""SELECT sentence FROM reading_spans WHERE reading_id=? AND lemma=?
                                  ORDER BY paragraph,start LIMIT 1""", (entry["reading_id"], lemma)).fetchone()
                if span:
                    import re
                    context = re.sub(rf"\b{re.escape(lemma)}\w*\b", "____", span["sentence"], flags=re.I)
                    if "____" not in context:
                        context = None
                    break
            if not context:
                # Give a genuine vocabulary prompt without providing a blank/undefined answer.
                context = "Type the English focus word shown in your vocabulary list for this question."
            expected = lemma
            options = [lemma, "result", "process", "method"] if kind == "recognition" else []
            options = list(dict.fromkeys(options))
        else:
            options = russian.options(lemma, expected) if kind == "recognition" else []
        db.execute("INSERT INTO quiz_items(id,quiz_id,word,source,kind,options,answer) VALUES(?,?,?,?,?,?,?)",
                   (uuid4().hex, quiz_id, lemma, word["source"], kind,
                    json.dumps({"options": options, "context": context}), expected))
    return db.execute("SELECT * FROM quizzes WHERE id=?", (quiz_id,)).fetchone()
