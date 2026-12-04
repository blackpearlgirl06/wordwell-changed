import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .db import connection, transaction
from . import russian

router = APIRouter(prefix="/auth", tags=["Accounts"])
COOKIE = "wordwell_session"
ROUNDS = 600_000
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
Db = Annotated[object, Depends(connection)]


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=80)
    role: Literal["student", "teacher"] = "student"
    teacher_code: str = Field(default="", max_length=32)


def now():
    return datetime.now(timezone.utc)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ROUNDS)


def current_user(request: Request, db: Db):
    token = request.cookies.get(COOKIE, "")
    record = db.execute("SELECT user_id FROM sessions WHERE token_hash=? AND expires_at>?",
                        (digest(token), now().isoformat())).fetchone() if token else None
    if not record:
        raise HTTPException(401, "Sign in to continue.")
    return record["user_id"]


def profile(db, user_id):
    user = db.execute("SELECT id,name,role,level FROM users WHERE id=?", (user_id,)).fetchone()
    if user["role"] == "teacher":
        classroom = db.execute("SELECT id,name,access_code FROM classes WHERE teacher_id=?", (user_id,)).fetchone()
    else:
        classroom = db.execute("""SELECT c.id,c.name FROM classes c JOIN class_members m ON m.class_id=c.id
                                   WHERE m.student_id=?""", (user_id,)).fetchone()
    return {**dict(user), "classroom": dict(classroom) if classroom else None}


def issue_session(db, user_id, request, response):
    token = secrets.token_urlsafe(32)
    with transaction(db):
        previous = request.cookies.get(COOKIE)
        if previous:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(previous),))
        db.execute("DELETE FROM sessions WHERE expires_at<=?", (now().isoformat(),))
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token),user_id,(now()+timedelta(days=30)).isoformat()))
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE,token,max_age=30*86400,httponly=True,secure=secure,samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return profile(db,user_id)


def normalized_email(value):
    email = value.strip().casefold()
    if not EMAIL.fullmatch(email):
        raise HTTPException(422, "Enter a valid email address.")
    return email


def enrollment_meanings(db, code):
    words = db.execute("""SELECT a.lemma FROM class_assignments a JOIN classes c ON c.id=a.class_id
                          WHERE c.access_code=?""", (code.strip().upper(),)).fetchall()
    return russian.reference_meanings(word["lemma"] for word in words)


def enroll(db, user_id, code, meanings):
    classroom = db.execute("SELECT id FROM classes WHERE access_code=?", (code.strip().upper(),)).fetchone()
    if not classroom:
        raise HTTPException(404, "That teacher code wasn’t found.")
    class_id = classroom["id"]
    existing = db.execute("SELECT class_id FROM class_members WHERE student_id=?", (user_id,)).fetchone()
    if existing and existing["class_id"] != class_id:
        raise HTTPException(409, "You already belong to a class.")
    db.execute("INSERT OR IGNORE INTO class_members VALUES(?,?)", (class_id, user_id))
    words = db.execute("SELECT lemma FROM class_assignments WHERE class_id=?", (class_id,)).fetchall()
    db.executemany("""INSERT INTO student_words(student_id,lemma,source,meaning) VALUES(?,?,'teacher',?)
                   ON CONFLICT(student_id,lemma,source) DO UPDATE SET meaning=excluded.meaning
                   WHERE student_words.meaning='' AND excluded.meaning<>''""",
                   [(user_id, word["lemma"], meanings.get(word["lemma"], russian.meaning(word["lemma"]))) for word in words])


@router.post("/register", status_code=201)
def register(payload: Registration, db: Db, request: Request, response: Response):
    email = normalized_email(payload.email)
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Enter your name.")
    user_id, salt = uuid4().hex, secrets.token_bytes(16)
    hashed = password_hash(payload.password,salt)
    code = payload.teacher_code.strip()
    meanings = enrollment_meanings(db, code) if code and payload.role == "student" else {}
    with transaction(db):
        if db.execute("SELECT 1 FROM accounts WHERE email=?", (email,)).fetchone():
            raise HTTPException(409, "An account already exists for this email. Sign in instead.")
        db.execute("INSERT INTO users(id,name,role) VALUES(?,?,?)", (user_id,name,payload.role))
        db.execute("INSERT INTO accounts VALUES(?,?,?,?)", (email,user_id,salt,hashed))
        if payload.role == "teacher":
            code = secrets.token_hex(6).upper()
            db.execute("INSERT INTO classes(id,name,teacher_id,access_code) VALUES(?,?,?,?)",
                       (uuid4().hex,name + "’s class",user_id,code))
        elif code:
            enroll(db, user_id, code, meanings)
    return issue_session(db,user_id,request,response)


@router.post("/login")
def login(payload: Credentials, db: Db, request: Request, response: Response):
    email = normalized_email(payload.email)
    cutoff = (now()-timedelta(minutes=15)).isoformat()
    with transaction(db):
        db.execute("DELETE FROM login_attempts WHERE at<?", (cutoff,))
        count = db.execute("SELECT COUNT(*) FROM login_attempts WHERE email=?", (email,)).fetchone()[0]
        if count >= 8:
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        db.execute("INSERT INTO login_attempts VALUES(?,?)", (email,now().isoformat()))
    row = db.execute("SELECT user_id,salt,password_hash FROM accounts WHERE email=?", (email,)).fetchone()
    attempt = password_hash(payload.password,row["salt"] if row else bytes(16))
    valid = hmac.compare_digest(attempt,row["password_hash"] if row else bytes(32))
    if not row or not valid:
        raise HTTPException(401, "Email or password is incorrect.")
    db.execute("DELETE FROM login_attempts WHERE email=?", (email,))
    return issue_session(db,row["user_id"],request,response)


@router.get("/me")
def me(response: Response, db: Db, user_id: Annotated[str, Depends(current_user)]):
    response.headers["Cache-Control"] = "no-store"
    return profile(db,user_id)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Db):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(token),))
    response.delete_cookie(COOKIE, httponly=True, samesite="lax")


@router.get("/demo-accounts")
def demo_accounts():
    """One-click demo accounts for presentations. Empty unless WORDWELL_DEMO=1."""
    from . import demo
    if not demo.enabled():
        return {"enabled": False, "accounts": []}
    return {"enabled": True, "accounts": [{key: account[key] for key in ("key", "name", "role", "about")}
                                          for account in demo.ACCOUNTS]}


@router.post("/demo-login/{key}")
def demo_login(key: str, db: Db, request: Request, response: Response):
    from . import demo
    account = next((account for account in demo.ACCOUNTS if account["key"] == key), None)
    if not demo.enabled() or not account:
        raise HTTPException(404, "Demo account not found.")
    row = db.execute("SELECT user_id FROM accounts WHERE email=?", (account["email"],)).fetchone()
    if not row:
        raise HTTPException(404, "The demo classroom isn’t set up yet. Run: python -m backend.demo")
    return issue_session(db, row["user_id"], request, response)
