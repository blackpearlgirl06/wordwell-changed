"""Shared source caching, text cleaning and reading serialization."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
PUNCT = re.compile(r"\s+")
WORD = re.compile(r"\b[A-Za-z]+(?:['’-][A-Za-z]+)*\b")
FIGURE = re.compile(r"\s*\(?(?:see\s+)?(?:figures?|fig\.)\s*\d+[A-Za-z]?(?:\s*[,–-]\s*\d+)?\)?", re.I)
BOILERPLATE = re.compile(
    r"^(?:figure|image|photo|illustration)\s*(?::|\d|credits?|by)|^\d{4}\s+[–—]\s+",
    re.I,
)
NOTE = re.compile(r"\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\]")


class CachedSource:
    def __init__(self, name: str, pause: float):
        self.raw = DATA / "raw" / name
        self.raw.mkdir(parents=True, exist_ok=True)
        self.pause = pause
        self.last_finished = 0.0
        contact = os.environ.get("WORDWELL_CONTACT", "https://github.com/blackpearlgirl06/wordwell")
        self.agent = f"WordwellHackathon/0.1 (licensed reading corpus; {contact})"

    def fetch(self, url: str, key: str | None = None) -> bytes:
        path = self.raw / (key or hashlib.sha256(url.encode()).hexdigest())
        if path.exists():
            return path.read_bytes()
        time.sleep(max(0, self.pause - (time.monotonic() - self.last_finished)))
        try:
            with urlopen(Request(url, headers={"User-Agent": self.agent}), timeout=10) as response:
                content = response.read()
            path.write_bytes(content)
            return content
        finally:
            self.last_finished = time.monotonic()


def text_words(text: str) -> int:
    return len(WORD.findall(text))


def clean_text(text: str) -> str:
    return PUNCT.sub(" ", NOTE.sub("", FIGURE.sub("", text))).strip()


def split_readings(paragraphs: list[str]) -> list[list[str]]:
    parts: list[list[str]] = []
    chunk: list[str] = []
    size = 0
    for paragraph in paragraphs:
        if BOILERPLATE.search(paragraph.strip()):
            continue
        paragraph = clean_text(paragraph)
        count = text_words(paragraph)
        if count < 6:
            continue
        if count > 500:
            continue
        if chunk and (size + count > 500 or (size >= 300 and size + count > 420)):
            if size >= 150:
                parts.append(chunk)
            chunk = []
            size = 0
        chunk.append(paragraph)
        size += count
    if size >= 150:
        parts.append(chunk)
    elif chunk and parts and sum(map(text_words, parts[-1])) + size <= 500:
        parts[-1].extend(chunk)
    return parts


def rows(record: dict, paragraphs: list[str]):
    parts = split_readings(paragraphs)
    for number, paragraph_part in enumerate(parts, 1):
        yield {
            **record,
            "id": f"{record['id']}-{number}",
            "part": number,
            "parts": len(parts),
            "paragraphs": paragraph_part,
        }


def emit(source: str, data: list[dict]):
    path = DATA / f"{source}.jsonl"
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in data), encoding="utf-8")
    tmp.replace(path)
