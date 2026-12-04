import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
  id TEXT PRIMARY KEY, source TEXT NOT NULL, source_url TEXT NOT NULL, title TEXT NOT NULL,
  part INTEGER NOT NULL, parts INTEGER NOT NULL, author TEXT NOT NULL, published TEXT,
  license TEXT NOT NULL, attribution TEXT NOT NULL, topic TEXT NOT NULL, cefr_level TEXT NOT NULL,
  word_count INTEGER NOT NULL, paragraphs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reading_lemmas (
  reading_id TEXT NOT NULL REFERENCES readings(id) ON DELETE CASCADE, lemma TEXT NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (reading_id, lemma)
);
CREATE INDEX IF NOT EXISTS lemma_search ON reading_lemmas(lemma, reading_id);
CREATE TABLE IF NOT EXISTS reading_spans (
  reading_id TEXT NOT NULL REFERENCES readings(id) ON DELETE CASCADE, id TEXT NOT NULL,
  lemma TEXT NOT NULL, paragraph INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, sentence TEXT NOT NULL,
  PRIMARY KEY (reading_id,id)
);
CREATE INDEX IF NOT EXISTS spans_by_word ON reading_spans(reading_id,lemma,paragraph,start);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('student','teacher')),
  level TEXT NOT NULL DEFAULT 'B1', clock_days INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS classes (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, teacher_id TEXT NOT NULL REFERENCES users(id), leaderboard_visible INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS class_members (
  class_id TEXT NOT NULL REFERENCES classes(id), student_id TEXT NOT NULL REFERENCES users(id),
  PRIMARY KEY (class_id,student_id)
);
CREATE TABLE IF NOT EXISTS student_words (
  student_id TEXT NOT NULL REFERENCES users(id), lemma TEXT NOT NULL, source TEXT NOT NULL CHECK(source IN ('teacher','personal')),
  meaning TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'learning', exposures INTEGER NOT NULL DEFAULT 0,
  correct_streak INTEGER NOT NULL DEFAULT 0, next_check_at TEXT, last_failed_at TEXT,
  last_result INTEGER, delayed_success INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (student_id,lemma,source)
);
CREATE TABLE IF NOT EXISTS reading_plans (
  id TEXT PRIMARY KEY, student_id TEXT NOT NULL REFERENCES users(id), mode TEXT NOT NULL,
  topic TEXT NOT NULL, focus_words TEXT NOT NULL, cycle INTEGER NOT NULL DEFAULT 1,
  in_cycle INTEGER NOT NULL DEFAULT 0, allowed_levels TEXT NOT NULL, current_reading TEXT REFERENCES readings(id),
  state TEXT NOT NULL, rotation TEXT, notice TEXT, UNIQUE(student_id,mode)
);
CREATE TABLE IF NOT EXISTS reads (
  student_id TEXT NOT NULL REFERENCES users(id), reading_id TEXT NOT NULL REFERENCES readings(id), plan_id TEXT NOT NULL REFERENCES reading_plans(id),
  cycle INTEGER NOT NULL, finished_at TEXT NOT NULL, rating TEXT NOT NULL,
  PRIMARY KEY (plan_id,reading_id)
);
CREATE TABLE IF NOT EXISTS reading_positions (
  plan_id TEXT NOT NULL REFERENCES reading_plans(id), reading_id TEXT NOT NULL REFERENCES readings(id),
  paragraph INTEGER NOT NULL, fraction REAL NOT NULL, PRIMARY KEY(plan_id,reading_id)
);
CREATE TABLE IF NOT EXISTS discovery_attempts (lemma TEXT PRIMARY KEY, tried_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS lookups (
  id INTEGER PRIMARY KEY, student_id TEXT NOT NULL REFERENCES users(id), lemma TEXT NOT NULL,
  reading_id TEXT NOT NULL REFERENCES readings(id), at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quizzes (
  id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES reading_plans(id), cycle INTEGER NOT NULL,
  completed INTEGER NOT NULL DEFAULT 0, result TEXT, UNIQUE(plan_id,cycle)
);
CREATE TABLE IF NOT EXISTS quiz_items (
  id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL REFERENCES quizzes(id), word TEXT NOT NULL, source TEXT NOT NULL,
  kind TEXT NOT NULL, options TEXT NOT NULL, answer TEXT NOT NULL, submitted TEXT, correct INTEGER,
  feedback TEXT, resulting_status TEXT
);
CREATE TABLE IF NOT EXISTS gloss_cache (
  reading_id TEXT NOT NULL REFERENCES readings(id), sentence_hash TEXT NOT NULL, lemma TEXT NOT NULL,
  uzbek TEXT NOT NULL, note TEXT NOT NULL, part_of_speech TEXT NOT NULL, origin TEXT NOT NULL,
  PRIMARY KEY (reading_id,sentence_hash,lemma)
);
CREATE TABLE IF NOT EXISTS accounts (
 email TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id),
 salt BLOB NOT NULL, password_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (email TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS login_by_email ON login_attempts(email);
CREATE TABLE IF NOT EXISTS class_assignments (
 class_id TEXT NOT NULL REFERENCES classes(id), lemma TEXT NOT NULL, PRIMARY KEY(class_id,lemma)
);
CREATE TABLE IF NOT EXISTS russian_gloss_cache (
 reading_id TEXT NOT NULL REFERENCES readings(id), sentence_hash TEXT NOT NULL, lemma TEXT NOT NULL,
 russian TEXT NOT NULL, origin TEXT NOT NULL, PRIMARY KEY(reading_id,sentence_hash,lemma)
);
CREATE TABLE IF NOT EXISTS point_events (
  id INTEGER PRIMARY KEY, student_id TEXT NOT NULL REFERENCES users(id), kind TEXT NOT NULL, points INTEGER NOT NULL, at TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    url = os.environ.get("DATABASE_URL", "sqlite:///data/wordwell.sqlite3")
    if not url.startswith("sqlite:///"):
        raise ValueError("Wordwell uses SQLite. Set DATABASE_URL to sqlite:///path/to/file.")
    path = url.removeprefix("sqlite:///")
    target = Path(path) if Path(path).is_absolute() else ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=5, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def initialize(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    if "access_code" not in {row["name"] for row in db.execute("PRAGMA table_info(classes)")}:
        db.execute("ALTER TABLE classes ADD COLUMN access_code TEXT")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS class_access_code ON classes(access_code)")
    if "cycle_size" not in {row["name"] for row in db.execute("PRAGMA table_info(reading_plans)")}:
        db.execute("ALTER TABLE reading_plans ADD COLUMN cycle_size INTEGER NOT NULL DEFAULT 3")
    if any(row["name"] == "student_id" and row["pk"] for row in db.execute("PRAGMA table_info(reads)")):
        with transaction(db):
            db.execute("ALTER TABLE reads RENAME TO previous_reads")
            db.execute("""CREATE TABLE reads (
                student_id TEXT NOT NULL REFERENCES users(id), reading_id TEXT NOT NULL REFERENCES readings(id),
                plan_id TEXT NOT NULL REFERENCES reading_plans(id), cycle INTEGER NOT NULL,
                finished_at TEXT NOT NULL, rating TEXT NOT NULL, PRIMARY KEY(plan_id,reading_id))""")
            db.execute("INSERT INTO reads SELECT * FROM previous_reads")
            db.execute("DROP TABLE previous_reads")
    db.execute("CREATE INDEX IF NOT EXISTS reads_by_student ON reads(student_id,reading_id)")


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def connection():
    db = connect()
    try:
        yield db
    finally:
        db.close()
