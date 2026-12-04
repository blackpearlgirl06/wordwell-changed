from datetime import datetime, timedelta

LEVELS = ("A2", "B1", "B2", "C1")
TOPICS = ("Psychology", "Health", "Technology", "Business", "Science", "Sports")
STATUS_WEIGHTS = {"learning": 3, "recognized": 2, "recalled": 1, "mastered": 0}
STAGES = tuple(STATUS_WEIGHTS)
READINGS_PER_CHECK = 3
REVIEW_DAYS = (7, 14, 30)


def related_levels(level):
    position = LEVELS.index(level)
    return list(LEVELS[max(0, position - 1):position + 1])


def priority(word, mode, now):
    value = STATUS_WEIGHTS[word["status"]]
    if word["next_check_at"] and word["next_check_at"] <= now.isoformat():
        value += 3
    if word["last_failed_at"]:
        value += 2
    preferred = "teacher" if mode == "homework" else "personal"
    return value * (1 if word["source"] == preferred else 0.25)


def choose_focus(words, available_counts, mode, now, exclude=()):
    eligible = [word for word in words if word["status"] != "mastered" and
                available_counts.get(word["lemma"], 0) >= READINGS_PER_CHECK and word["lemma"] not in exclude]
    eligible.sort(key=lambda word: -priority(word, mode, now))
    return list(dict.fromkeys(word["lemma"] for word in eligible))[:3]


def reading_score(counts, weights, article_level, learner_level, word_count):
    level_distance = abs(LEVELS.index(article_level) - LEVELS.index(learner_level))
    return (10 * len(counts) + sum(min(count, 3) * weights.get(word, 1) for word, count in counts.items())
            - 2 * level_distance - 0.01 * max(0, word_count - 450))


def adapt_levels(allowed, ratings):
    upper = LEVELS.index(allowed[-1])
    if ratings[-3:].count("Easy") >= 2:
        upper = min(upper + 1, len(LEVELS) - 1)
    elif ratings[-3:].count("Hard") >= 2:
        upper = max(LEVELS.index(allowed[0]), upper - 1)
    return list(LEVELS[LEVELS.index(allowed[0]):upper + 1])


def advance_word(word, kind, correct, now: datetime):
    status, delayed = word["status"], word["delayed_success"]
    due = word["next_check_at"]
    failed = None if correct else now.isoformat()
    streak = word["correct_streak"] + 1 if correct else 0
    if not correct:
        status = STAGES[max(0, STAGES.index(status) - 1)]
        delayed, due = 0, None
    elif kind == "recognition" and status == "learning":
        status = "recognized"
    elif kind == "recall" and status == "recognized":
        status, delayed = "recalled", 0
        due = (now + timedelta(days=REVIEW_DAYS[0])).isoformat()
    elif kind == "delayed" and status == "recalled":
        delayed += 1
        if delayed >= len(REVIEW_DAYS):
            status, due = "mastered", None
        else:
            due = (now + timedelta(days=REVIEW_DAYS[delayed])).isoformat()
    return status, delayed, due, failed, streak


def rotate_focus(focus, answered, replacements):
    replacement = next((word for word in replacements if word not in focus), None)
    removable = next((word for word in focus if word in answered), None)
    if not replacement or not removable:
        return list(focus), {"removed": None, "added": None, "reason": "More practice with the same focus words."}
    return [replacement if word == removable else word for word in focus], {
        "removed": removable, "added": replacement,
        "reason": f"You recalled {removable}. Your next cycle introduces {replacement}.",
    }
