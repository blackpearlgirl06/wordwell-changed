"""Collect original Global Voices articles from public topic feeds."""
from __future__ import annotations

import argparse
import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse

from lxml import html

from ingest.common import CachedSource, emit, rows

BASE = "https://globalvoices.org"
NS = {"content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/"}
FEEDS = [
    ("Technology", "technology"), ("Business", "economics-business"),
    ("Psychology", "education-and-information"), ("Health", "health"),
    ("Science", "environment"), ("Sports", "sport"),
]
SYNDICATED = re.compile(r"(?:originally (?:published|appeared)|first appeared) (?:on|in|by)|republish(?:ed)? (?:here|with permission)|partnership agreement", re.I)
EXTERNAL = 'ancestor::figure|ancestor::figcaption|ancestor::blockquote|ancestor::*[contains(@class,"wp-caption") or contains(@class,"embed")]'


def document(content: bytes | str):
    return html.fromstring(content.decode("utf-8", "replace") if isinstance(content, bytes) else content)


def collect(limit: int, previous_cache: Path | None):
    source = CachedSource("globalvoices", 2)
    policy = document(source.fetch(BASE + "/about/global-voices-attribution-policy/", "republishing-policy.html"))
    if not policy.xpath('//a[contains(@href,"creativecommons.org/licenses/by/3.0/")]'):
        raise RuntimeError("Global Voices attribution license was not confirmed")
    merged = []
    used: set[str] = set()

    def append(topic: str, url: str, title: str, authors: str, date: str | None, writable: list[str]):
        if (not writable or not authors or re.search(r"Dialogue Earth|CONNECTAS|HiiL", authors, re.I)
                or any(SYNDICATED.search(s) for s in writable[:6])):
            # Explicitly syndicated publishers can carry a different reuse agreement.
            return
        attribution = (f"This story by {authors} originally appeared on Global Voices"
                       f"{' on ' + date if date else ''} ({url}), CC BY 3.0. "
                       "Images removed and vocabulary highlighted by Wordwell.")
        uid = hashlib.sha256(url.encode()).hexdigest()[:12]
        fields = dict(
            id="globalvoices-" + uid, source="globalvoices", source_url=url, title=title,
            author=authors, published=date, license="CC BY 3.0",
            license_url="https://creativecommons.org/licenses/by/3.0/", attribution=attribution,
            source_category=topic, topic=topic,
        )
        merged.extend(rows(fields, writable))
        emit("globalvoices", merged[:limit])

    def texts(region):
        paragraphs = []
        for part in region.xpath(".//p"):
            if part.xpath(EXTERNAL):
                continue
            text = part.text_content().strip()
            # Full RSS entries carry this self-credit before the paid/embedded content.
            if (text.casefold().rstrip(".") == "originally published on global voices"
                    or re.match(r"this (?:post|interview) is part of (?:a series of spotlights|global voices)", text, re.I)):
                continue
            if part.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," tagline ")]'):
                continue
            paragraphs.append(text)
        return paragraphs

    def article(topic: str, url: str, feed_html: str | None = None,
                title: str = "", authors: str = "", date: str | None = None):
        parts = urlparse(url)
        if parts.scheme != "https" or parts.netloc != "globalvoices.org" or not re.match(r"^/\d{4}/\d{2}/\d{2}/", parts.path):
            return
        if url in used:
            return
        used.add(url)
        file = hashlib.sha256(url.encode()).hexdigest()[:12] + ".html"
        if feed_html:
            append(topic, url, title, authors, date, texts(document(feed_html)))
            return
        raw = source.fetch(url, file)
        page = document(raw)
        if not page.xpath('//a[contains(@href,"creativecommons.org/licenses/by/3.0/") and @rel="license"]'):
            return
        regions = page.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," entry ")]')
        if not regions:
            return
        author_nodes = page.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," contributor-name ")]/a')
        names = authors or next((a.text_content().strip() for a in author_nodes), "")
        heading = title or next(iter(page.xpath('//meta[@property="og:title"]/@content')), "")
        publication = next(iter(page.xpath('//meta[@property="article:published_time"]/@content')), None)
        append(topic, url, heading, names, date or (publication[:10] if publication else None), texts(regions[0]))

    if previous_cache:
        path = previous_cache / "global2.html"
        if path.exists():
            data = path.read_bytes()
            canonical = document(data).xpath('//link[@rel="canonical"]/@href')
            if canonical:
                cached_url = canonical[0]
                file = hashlib.sha256(cached_url.encode()).hexdigest()[:12] + ".html"
                cached_path = source.raw / file
                if not cached_path.exists():
                    cached_path.write_bytes(data)
                article("Science", cached_url)

    gathered = []
    for topic, tag in FEEDS:
        try:
            content = source.fetch(f"{BASE}/-/topics/{tag}/feed/", f"feed-{tag}.xml")
            entry_list = ET.fromstring(content).findall("./channel/item")
            gathered.append((topic, entry_list))
        except (OSError, ValueError, ET.ParseError) as error:
            print(f"Skipping feed {tag}: {error}", flush=True)
    for index in range(max((len(entries) for _, entries in gathered), default=0)):
        for topic, entries in gathered:
            if index >= len(entries):
                continue
            entry = entries[index]
            url = entry.findtext("link", "")
            date = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)
            try:
                article(topic, url, entry.findtext("content:encoded", namespaces=NS),
                        entry.findtext("title", ""), entry.findtext("dc:creator", "", namespaces=NS),
                        "-".join(date.groups()) if date else None)
            except (OSError, ValueError, IndexError) as error:
                print(f"Skipping {url}: {error}", flush=True)
        print(f"Global Voices: {len(merged[:limit])} readings", flush=True)
        if len(merged) >= limit:
            break
    emit("globalvoices", merged[:limit])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--previous-cache", type=Path)
    args = parser.parse_args()
    collect(args.limit, args.previous_cache)
