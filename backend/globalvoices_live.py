"""Live search of Global Voices stories (CC BY 3.0) through the site's search RSS feed.

One request returns up to 10 stories with title, link, author and full text,
the same RSS format ingest/globalvoices.py reads for the bundle.
"""
import hashlib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from ingest.common import clean_text, text_words

from . import livequality

BASE = "https://globalvoices.org"
AGENT = "Wordwell/1.0 (licensed reading prototype; https://github.com/blackpearlgirl06/wordwell-app)"
NS = {"content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/"}
# Stories republished from partner outlets can carry a different reuse agreement, so they are skipped.
SYNDICATED = re.compile(
    r"originally (?:published|appeared) (?:on|in|by)|first appeared (?:on|in)|republish(?:ed)? (?:here|with permission|under)"
    r"|partnership agreement|content[- ]sharing (?:agreement|partnership)|reproduced (?:here )?with permission", re.I)
PARTNER_AUTHORS = re.compile(r"Dialogue Earth|CONNECTAS|HiiL|Nepali Times|\bTimes\b|\bNews\b|\bMedia\b|\bMagazine\b", re.I)
SELF_CREDIT = re.compile(r"^(?:originally published on global voices\.?|this (?:post|interview|story) is part of\b)", re.I)
SKIPPED_TAGS = {"figure", "figcaption", "blockquote", "iframe", "script", "style", "table", "noscript"}
SKIPPED_CLASSES = re.compile(r"wp-caption|embed|tagline|credit", re.I)
VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "param", "track"}
TOPICS = [("Health", r"health"), ("Sports", r"sport"), ("Technology", r"technolog|digital|internet"),
          ("Science", r"environment|science|climate|disaster|agricultur|food"),
          ("Business", r"econom|business|labor|trade|development"), ("Psychology", r"education|youth|psycholog")]


class Paragraphs(HTMLParser):
    """Text of <p> elements, leaving out photos, captions, quotes, embeds and taglines."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.skip, self.current, self.discard, self.paragraphs = [], 0, None, False, []

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            if tag == "br" and self.current is not None:
                self.current.append(" ")
            return
        skipped = tag in SKIPPED_TAGS or bool(SKIPPED_CLASSES.search(dict(attrs).get("class") or ""))
        if skipped and self.current is not None:
            self.discard = True  # a caption or tagline inside a paragraph spoils the whole paragraph
        self.stack.append((tag, skipped))
        self.skip += skipped
        if tag == "p" and not self.skip:
            self.current, self.discard = [], False

    def handle_endtag(self, tag):
        if tag in VOID_TAGS or all(name != tag for name, _ in self.stack):
            return
        while self.stack:
            name, skipped = self.stack.pop()
            self.skip -= skipped
            if name == "p" and self.current is not None:
                text = clean_text(" ".join("".join(self.current).split()))
                if not self.discard and text_words(text) >= 6 and not SELF_CREDIT.match(text):
                    self.paragraphs.append(text)
                self.current = None
            if name == tag:
                break

    def handle_data(self, data):
        if self.current is not None and not self.skip:
            self.current.append(data)


def search_feed(query):
    """Stories containing every word of the query (WordPress search)."""
    url = BASE + "/?" + urlencode({"s": query, "feed": "rss2"})
    with urlopen(Request(url, headers={"User-Agent": AGENT}), timeout=4) as response:
        root = ET.fromstring(response.read(4_000_000))
    return [dict(title=item.findtext("title", ""), link=item.findtext("link", ""),
                 author=item.findtext("dc:creator", "", NS), html=item.findtext("content:encoded", "", NS),
                 categories=[category.text or "" for category in item.findall("category")])
            for item in root.findall("./channel/item")]


def topic_of(categories):
    joined = " ".join(categories)
    return next((topic for topic, pattern in TOPICS if re.search(pattern, joined, re.I)), "General")


def story_reading(item, words):
    url, author, title = item["link"].strip(), " ".join(item["author"].split()), item["title"].strip()
    parts = urlparse(url)
    date = re.match(r"^/(\d{4})/(\d{2})/(\d{2})/", parts.path)
    if parts.scheme != "https" or parts.netloc != "globalvoices.org" or not date or not author or not title:
        return None
    if PARTNER_AUTHORS.search(author):
        return None
    parser = Paragraphs()
    parser.feed(item["html"])
    paragraphs = parser.paragraphs
    if not paragraphs or any(SYNDICATED.search(paragraph) for paragraph in paragraphs):
        return None
    paragraphs = livequality.best_passage(paragraphs, livequality.word_list(words))
    if not paragraphs or sum(map(text_words, paragraphs)) < 45:
        return None
    published = "-".join(date.groups())
    return livequality.build_reading(dict(
        id="live-globalvoices-" + hashlib.sha256(url.encode()).hexdigest()[:12], source="globalvoices",
        source_url=url, title=title, part=1, parts=1, author=author, published=published, license="CC BY 3.0",
        attribution=(f"Excerpt from a story by {author} that originally appeared on Global Voices on {published} "
                     f"({url}), CC BY 3.0. Images removed, shortened and vocabulary highlighted by Wordwell."),
        topic=topic_of(item["categories"])), paragraphs, words)


def readings(words):
    try:
        items = search_feed(" ".join(livequality.word_list(words)))
    except (OSError, ValueError, ET.ParseError):
        return []
    return [reading for item in items if (reading := story_reading(item, words))]
