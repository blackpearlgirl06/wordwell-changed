import json
from types import SimpleNamespace

from backend import engine, study

STUDENT = {"id": "s1", "level": "B1"}


class Reads:
    """Fake database holding a student's rated reads, newest first."""

    def __init__(self, *ratings):
        self.rows = [{"cefr_level": level, "rating": rating} for level, rating in reversed(ratings)]

    def execute(self, sql, args=()):
        return SimpleNamespace(fetchall=lambda: self.rows, fetchone=lambda: self.rows[0] if self.rows else None)


def target(*ratings):
    return engine.LEVELS[study.reading_target(Reads(*ratings), STUDENT)]


def test_ratings_move_the_reading_level_carefully():
    assert target() == "B1"
    assert target(("B1", "Easy")) == "B1"                      # one rating alone does not move it
    assert target(("B1", "Easy"), ("B1", "Easy")) == "B2"      # two consistent ratings do
    assert target(("B1", "Hard")) == "B1"
    assert target(("B1", "Hard"), ("B1", "Hard")) == "A2"
    assert target(("B2", "Good"), ("B2", "Good")) == "B2"      # reading B2 comfortably
    assert target(*[("A2", "Good")] * 4) == "B1"               # Good on easy texts never lowers it
    assert target(*[("C1", "Hard")] * 4) == "B1"               # Hard on very hard texts never raises it
    assert target(("B1", "Easy"), ("B1", "Easy"), ("B2", "Hard"), ("B2", "Hard")) == "B1"


def test_struggling_student_is_not_stretched():
    levels, ceiling = study.level_plan(Reads(("B1", "Good")), STUDENT)
    assert levels == ["A2", "B1"] and engine.LEVELS[ceiling] == "B2"
    levels, ceiling = study.level_plan(Reads(("B1", "Good"), ("B1", "Hard")), STUDENT)
    assert engine.LEVELS[ceiling] == "B1"


def pick(monkeypatch, pool, *ratings):
    rows = [dict(id=f"r{n}", topic="Science", cefr_level=level, word_count=380, source_url=f"https://x/{n}",
                 counts=json.dumps({word: 2 for word in words})) for n, (level, words) in enumerate(pool)]
    monkeypatch.setattr(study, "candidates", lambda *args, **kwargs: rows)
    monkeypatch.setattr(study, "word_for", lambda *args: {"status": "learning"})
    chosen = study.choose_reading(Reads(*ratings), STUDENT, ["a", "b", "c"], engine.LEVELS, "personal", "Science",
                                  covered={"a", "b", "c"})
    return chosen["cefr_level"], len(json.loads(chosen["counts"]))


def test_all_focus_words_still_come_first_within_reach(monkeypatch):
    # One level above the student with all three words beats the student's level with two.
    assert pick(monkeypatch, [("B1", "ab"), ("B2", "abc")]) == ("B2", 3)


def test_far_harder_articles_need_more_than_one_extra_word(monkeypatch):
    # Two levels above counts as one word less: C1 with three words ties B1 with two, and easier wins.
    assert pick(monkeypatch, [("B1", "ab"), ("C1", "abc")]) == ("B1", 2)


def test_after_a_hard_rating_the_next_article_is_no_harder(monkeypatch):
    assert pick(monkeypatch, [("B1", "ab"), ("B2", "abc")], ("B1", "Hard")) == ("B1", 2)


def test_easy_ratings_bring_harder_articles(monkeypatch):
    pool = [("B1", "abc"), ("B2", "abc")]
    assert pick(monkeypatch, pool) == ("B1", 3)
    assert pick(monkeypatch, pool, ("B1", "Easy"), ("B1", "Easy")) == ("B2", 3)


def test_struggling_student_gets_comfortable_articles(monkeypatch):
    # Rated everything Hard: two levels above is never worth it, one level above only for much better coverage.
    hard = [("B1", "Hard"), ("B1", "Hard"), ("A2", "Hard")]
    assert pick(monkeypatch, [("A2", "a"), ("B2", "abc")], *hard) == ("A2", 1)


def test_last_article_still_brings_a_missing_word(monkeypatch):
    rows = [dict(id="easy", topic="Science", cefr_level="A2", word_count=380, source_url="https://x/1", counts=json.dumps({"a": 2})),
            dict(id="new", topic="Science", cefr_level="B2", word_count=380, source_url="https://x/2", counts=json.dumps({"c": 2}))]
    monkeypatch.setattr(study, "candidates", lambda *args, **kwargs: rows)
    monkeypatch.setattr(study, "word_for", lambda *args: {"status": "learning"})
    chosen = study.choose_reading(Reads(("B1", "Good"), ("B1", "Good")), STUDENT, ["a", "b", "c"], engine.LEVELS,
                                  "personal", "Science", covered={"a", "b"}, remaining=1)
    assert chosen["id"] == "new"  # "c" has not appeared in this set yet and this is the last chance
