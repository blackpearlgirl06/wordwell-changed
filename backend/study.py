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


def scarcity_order(pool, focus):
    """Focus words that have articles, rarest first. New or rare words lead the selection."""
    sources = {word: {row["source_url"] for row in pool if word in json.loads(row["counts"])} for word in focus}
    return sorted((word for word in focus if sources[word]), key=lambda word: (len(sources[word]), word))


def category_matches(pool, focus=()):
    sources, strong, words = {}, {}, {}
    for article in pool:
        category, url = article["topic"], article["source_url"]
        counts = json.loads(article["counts"])
        sources.setdefault(category, set()).add(url)
        words.setdefault(category, set()).update(counts)
        if len(counts) >= 2:
            strong.setdefault(category, set()).add(url)
    rare = scarcity_order(pool, focus)
    best = {}
    for article in pool:
        counts = json.loads(article["counts"])
        key = (-sum(word in counts for word in focus), tuple(word not in counts for word in rare))
        best[article["topic"]] = min(best.get(article["topic"], key), key)
    # First the category whose best article would start the set: most focus words, then rare words.
    order = sorted(sources, key=lambda category: (best[category], -len(strong.get(category, ())),
                   -len(sources[category]), category))
    return [{"topic": category, "count": len(sources[category]),
             "words": [word for word in focus if word in words[category]]} for category in order]


def topics_for(db, user, focus, levels):
    return category_matches(candidates(db, user["id"], focus, levels), focus)


RATING_STEP = 0.35  # two consistent ratings move the reading level by one step; one rating alone does not


def reading_estimate(db, user):
    """The level the student reads comfortably now, as a position in engine.LEVELS (may be fractional).

    It starts at the account level and follows the student's latest article ratings. Each rating only
    moves it in the direction it gives evidence for: Easy on level L means the student can read L+1,
    Good means at least L, Hard means at most L-1. So Good on an easy article never lowers it and
    Hard on a very hard article never raises it.
    """
    estimate = float(engine.LEVELS.index(user["level"]))
    rows = db.execute("""SELECT r.cefr_level, d.rating FROM reads d JOIN readings r ON r.id=d.reading_id
                      WHERE d.student_id=? ORDER BY d.finished_at DESC, d.rowid DESC LIMIT 12""", (user["id"],)).fetchall()
    for row in reversed(rows):
        level = engine.LEVELS.index(row["cefr_level"])
        if row["rating"] == "Easy" and estimate < level + 1:
            estimate += RATING_STEP * (level + 1 - estimate)
        elif row["rating"] == "Good" and estimate < level:
            estimate += RATING_STEP * (level - estimate)
        elif row["rating"] == "Hard" and estimate > level - 1:
            estimate -= RATING_STEP * (estimate - (level - 1))
    return min(max(estimate, 0.0), len(engine.LEVELS) - 1.0)


def reading_target(db, user):
    """Index of the level new articles should aim for."""
    return int(reading_estimate(db, user) + 0.5)


def hard_cap(db, user):
    """After a Hard rating, the level of that article: the next one should be no harder."""
    last = db.execute("""SELECT r.cefr_level, d.rating FROM reads d JOIN readings r ON r.id=d.reading_id
                      WHERE d.student_id=? ORDER BY d.finished_at DESC, d.rowid DESC LIMIT 1""", (user["id"],)).fetchone()
    return engine.LEVELS.index(last["cefr_level"]) if last and last["rating"] == "Hard" else None


def level_plan(db, user):
    """Levels to read at now, and the highest level allowed when looking for articles with all focus words.

    A struggling student (last rating Hard) is not stretched above their level.
    """
    target = reading_target(db, user)
    levels = engine.related_levels(engine.LEVELS[target])
    ceiling = target if hard_cap(db, user) is not None else min(target + 1, len(engine.LEVELS) - 1)
    return levels, ceiling


def with_all_words(pool, focus):
    return len({row["source_url"] for row in pool if set(focus) <= set(json.loads(row["counts"]))})


def reading_pool(db, student, focus, preferred_levels, ceiling=None):
    # Include other levels when a selected word would otherwise disappear or run out.
    counts = coverage(db, student, preferred_levels)
    if not all(counts.get(word, 0) >= engine.READINGS_PER_CHECK for word in focus):
        return engine.LEVELS, candidates(db, student, focus, engine.LEVELS)
    # Articles with all focus words matter more than an exact level, so the range may grow up to the
    # ceiling (one level above the student, or none after a Hard rating) until three such articles exist.
    lowest, upper = engine.LEVELS.index(preferred_levels[0]), engine.LEVELS.index(preferred_levels[-1])
    top = upper + 1 if ceiling is None else max(upper, ceiling)
    widened = list(engine.LEVELS[lowest:min(top, len(engine.LEVELS) - 1) + 1])
    pool = candidates(db, student, focus, preferred_levels)
    if with_all_words(pool, focus) >= engine.READINGS_PER_CHECK or widened == list(preferred_levels):
        return list(preferred_levels), pool
    return widened, candidates(db, student, focus, widened)


def reading_quality(row, counts, weights, learner_level):
    """Ease and quality of an article for this student. The number of focus words is ranked separately.

    Level fit counts most: each level above the student costs 3, each level below costs 1.5 (too easy is
    dull but harmless). More uses of the words (weighted toward words still being learned) and a proper
    length only break ties between articles that fit equally well.
    """
    article, learner = engine.LEVELS.index(row["cefr_level"]), engine.LEVELS.index(learner_level)
    fit = -3 * max(0, article - learner) - 1.5 * max(0, learner - article)
    uses = 0.05 * sum(min(count, 3) * weights.get(word, 1) for word, count in counts.items())
    length = -0.02 * max(0, 200 - row["word_count"]) - 0.01 * max(0, row["word_count"] - 450)
    return fit + uses + length


def choose_reading(db, user, focus, levels, mode, topic, covered=(), strict_topic=True,
                   remaining=engine.READINGS_PER_CHECK, within_set=True):
    """Pick the next article of a set.

    Articles with all focus words come first, then those with most of them, so the learner meets
    every word several times before the check. Focus words that have not appeared in the set yet are
    forced in only when the slots left would otherwise run out (as many at once as possible, rarest
    first), so a new word is never skipped. The student's reading level (moved by their Easy/Good/Hard
    ratings) sets how hard articles may be; ease and quality decide between equal articles.
    """
    pool = candidates(db, user["id"], focus, levels, topic if strict_topic else None)
    if not pool:
        return None
    weights = {
        lemma: engine.STATUS_WEIGHTS[word["status"]]
        for lemma in focus if (word := word_for(db, user["id"], lemma, mode))
    }
    needed = [word for word in scarcity_order(pool, focus) if word not in covered]
    forced = len(needed) >= max(1, remaining)
    target, last_hard = reading_target(db, user), hard_cap(db, user)
    # Inside a set, the article after a Hard rating should be no harder. A new set starts from the
    # already lowered reading level instead, so one Hard rating is not punished twice.
    cap = last_hard if within_set else None
    # Each level beyond what the student can handle (one above their level, or none after a Hard rating)
    # counts as one focus word less, so an easier article with almost the same words wins.
    allowance = 0 if last_hard is not None else 1

    def rank(row):
        counts = json.loads(row["counts"])
        level = engine.LEVELS.index(row["cefr_level"])
        stretch = max(0, level - target - allowance)
        return (cap is not None and level > cap,  # right after a Hard rating: same level or easier first
                # Words the set still needs. On the last article the guarantee wins over the level penalty.
                -(sum(word in counts for word in needed) - (stretch if remaining > 1 else 0)) if forced else 0,
                -(sum(word in counts for word in focus) - stretch), not strict_topic and row["topic"] != topic,
                -reading_quality(row, counts, weights, engine.LEVELS[target]),
                tuple(word not in counts for word in needed) if forced else (),  # rarer missing words first
                row["id"])
    return min(pool, key=rank)


def covered_words(db, plan, focus):
    """Focus words already shown in the current cycle of a plan."""
    rows = db.execute("""SELECT DISTINCT l.lemma FROM reads d JOIN reading_lemmas l ON l.reading_id=d.reading_id
                      WHERE d.plan_id=? AND d.cycle=?""", (plan["id"], plan["cycle"])).fetchall()
    return {row["lemma"] for row in rows} & set(focus)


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
