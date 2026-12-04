"""Collect attributed CC BY English text from Frontiers for Young Minds."""
from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

from lxml import html

from ingest.common import DATA, CachedSource, emit, rows

BASE = "https://kids.frontiersin.org"
COLLECTIONS = [
    ("Psychology", "/collections/13845/the-psychology-behind-sports-performance"),
    ("Technology", "/collections/48072/technology-brain-health"),
    ("Health", "/collections/8603/understanding-traumatic-injury-to-the-human-brain"),
    ("Technology", "/collections/56185/soft-robotics"),
    ("Science", "/collections/7921/tropical-biodiversity-why-should-we-care"),
    ("Psychology", "/collections/73884/the-brain-prize-collection"),
    ("Science", "/collections/60951/if-then-women-in-science-collection"),
]
DOI = re.compile(r"10\.3389/frym\.\d{4}\.\d+")


def document(content: bytes):
    return html.fromstring(content.decode("utf-8", "replace"))


def publication_date(page, doi: str):
    metadata = page.xpath('//meta[@property="article:published_time"]/@content')
    if metadata:
        return metadata[0][:10]
    nodes = page.xpath('//article//text()[contains(.,"Published online")]')
    for node in nodes:
        match = re.search(r"Published online:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})", node)
        if match:
            return datetime.strptime(match[1], "%B %d, %Y").date().isoformat()
    return re.search(r"frym\.(\d{4})\.", doi)[1]


def collect(limit: int, previous_cache: Path | None):
    source = CachedSource("frym", 2)
    robots = RobotFileParser()
    robots.parse(source.fetch(BASE + "/robots.txt", "robots.txt").decode().splitlines())
    reviewed: dict[str, tuple[str, str]] = {}

    def add(topic: str, url: str):
        match = DOI.search(url)
        if match and url.startswith(BASE + "/articles/"):
            reviewed.setdefault(match[0], (topic, BASE + "/articles/" + match[0]))

    for line in (DATA / "frym_urls.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        topic, url = map(str.strip, line.split("|", 1))
        add(topic, url)

    if previous_cache:
        for name in ("frontiers", "frontiers2", "frontiers3"):
            path = previous_cache / f"{name}.html"
            if not path.exists():
                continue
            content = path.read_bytes()
            canonical = document(content).xpath('//link[@rel="canonical"]/@href')
            match = DOI.search(canonical[0]) if canonical else None
            if match:
                key = source.raw / (match[0].split("/")[-1] + ".html")
                if not key.exists():
                    key.write_bytes(content)

    results = []
    visited: set[str] = set()

    def article(doi: str, topic: str, url: str):
        if doi in visited or not robots.can_fetch(source.agent, url):
            return
        visited.add(doi)
        try:
            raw = source.fetch(url, doi.split("/")[-1] + ".html")
            page = document(raw)
            license_links = page.xpath('//article//a[contains(@href,"creativecommons.org/licenses/by/4.0/")]/@href')
            if not license_links:
                return
            title = page.xpath('//meta[@property="og:title"]/@content')[0]
            people = page.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," person ") and not(contains(@class,"alternative"))]')
            names = [person.text_content().strip().splitlines()[0].strip() for person in people]
            if not names:
                return
            authors = ", ".join(names)
            paragraphs = [p.text_content() for p in page.xpath('//*[contains(concat(" ", normalize-space(@class), " "), " fulltext-content ")]/p')]
            published = publication_date(page, doi)
            year = published[:4]
            attribution = (f"“{title}” by {authors}, originally published in Frontiers for Young Minds "
                           f"({year}), doi:{doi}, CC BY 4.0. Split into parts and vocabulary highlighted by Wordwell.")
            fields = dict(
                id="frym-" + doi.split(".")[-1], source="frym", source_url=url, title=title,
                author=authors, published=published, doi=doi, license="CC BY 4.0",
                license_url="https://creativecommons.org/licenses/by/4.0/", attribution=attribution,
                source_category=topic, topic=topic,
            )
            results.extend(rows(fields, paragraphs))
            emit("frym", results[:limit])
            print(f"Frontiers for Young Minds: {len(results[:limit])} readings", flush=True)
        except (OSError, ValueError, IndexError, TypeError) as error:
            print(f"Skipping {url}: {error}", flush=True)

    for doi, (topic, url) in reviewed.items():
        article(doi, topic, url)
        if len(results) >= limit:
            break
    for index, (topic, relative) in enumerate(COLLECTIONS):
        if len(results) >= limit:
            break
        url = BASE + relative
        if not robots.can_fetch(source.agent, url):
            continue
        try:
            page = document(source.fetch(url, f"collection-{index}.html"))
            links = list(dict.fromkeys(urljoin(BASE, link) for link in page.xpath('//main//a[contains(@href, "/articles/10.3389/frym.")]/@href')))
            articles = [link for link in links if DOI.search(link)][:6]
            for link in articles:
                add(topic, link)
            for doi, (source_topic, link) in reviewed.items():
                article(doi, source_topic, link)
                if len(results) >= limit:
                    break
        except (OSError, ValueError) as error:
            print(f"Skipping collection {url}: {error}", flush=True)
    emit("frym", results[:limit])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--previous-cache", type=Path)
    args = parser.parse_args()
    collect(args.limit, args.previous_cache)
