"""Collect full-text Simple English Wikipedia excerpts with the Action API."""
from __future__ import annotations

import argparse
import base64
import json
import re
from pathlib import Path
from urllib.parse import urlencode

from ingest.common import CachedSource, emit, rows

BASE = "https://simple.wikipedia.org"
POSTSCRIPT = re.compile(r"\n+ *(?:References|Citations|Notes|Other websites|External links|Related pages|Further reading|Sources|Bibliography|Publications|Selected works|Related articles|See also) *\n", re.I)
CATEGORIES = {
    "Psychology": ("Psychology", "Cognition", "Emotions", "Mental processes", "Psychologists"),
    "Health": ("Health", "Medicine", "Nutrition", "Diseases", "Human body"),
    "Technology": ("Technology", "Computing", "Computer science", "Engineering", "Software"),
    "Business": ("Economics", "Business", "Finance", "Commerce", "Management"),
    "Science": ("Biology", "Environmental science", "Earth sciences", "Astronomy", "Chemistry"),
    "Sports": ("Sports", "Team sports", "Athletics", "Sports rules and regulations", "Olympic sports"),
}
TOPIC_PATTERNS = {
    "Psychology": r"psycholog|cognit|mental process|behavio|mind|learn|emotions",
    "Health": r"medicin|health|disease|nutrition|surgery|human body",
    "Technology": r"comput|engineer|softwar|technolog|digital|internet|vehicle|electronic",
    "Business": r"economic|manag|business|finance|trade|industry|market|company",
    "Sports": r"sports?|athlet|football|basketball|tennis|olympic|hockey|soccer",
    "Science": r"planet|physic|natur|zoolog|biolog|animal|forest|plant|chemistr|astronom|island|ocean|science|scientist|species|mathemat|geograph|discov",
}


def categorize(page: dict) -> str | None:
    classifiers = page["title"] + " " + " ".join(c["title"] for c in page.get("categories", []))
    return next((topic for topic, pattern in TOPIC_PATTERNS.items() if re.search(pattern, classifiers, re.I)), None)


def load_cache(folder: Path, source: CachedSource):
    if not folder.is_dir():
        return
    for path in folder.iterdir():
        try:
            parsed = json.loads(path.read_bytes())["data"]
            if not parsed["url"].startswith(BASE + "/w/api.php?"):
                continue
            content = base64.b64decode(parsed["body"])
            pages = json.loads(content).get("query", {}).get("pages", [])
            if len(pages) != 1 or not pages[0].get("extract"):
                continue
            key = source.raw / f"{pages[0]['pageid']}.json"
            if not key.exists():
                key.write_bytes(content)
        except (OSError, ValueError, KeyError, TypeError):
            continue


def collect(limit: int, cache: Path | None, focus_queries: bool):
    source = CachedSource("simplewiki", 1)
    if cache:
        load_cache(cache, source)

    def api(key: str, **params):
        url = BASE + "/w/api.php?" + urlencode({"action": "query", "format": "json", "formatversion": "2", "maxlag": 5, **params})
        return json.loads(source.fetch(url, key))

    records: list[dict] = []
    visited: set[int] = set()
    assignments_path = source.raw / "assignments.json"
    assignments = json.loads(assignments_path.read_text()) if assignments_path.exists() else {}

    def ingest(page: dict, category: str, forced_topic: str | None = None):
        pageid = page.get("pageid")
        if not pageid or pageid in visited or not page.get("extract") or "disambiguation" in page.get("pageprops", {}):
            return
        visited.add(pageid)
        title = page["title"]
        topic = forced_topic or categorize(page)
        if not topic or re.fullmatch(r"\d{1,8}s?", title) or title.startswith("List of ") or "disambiguation" in title.lower():
            return
        paragraphs = POSTSCRIPT.split(page["extract"], maxsplit=1)[0].splitlines()
        link = page.get("fullurl") or f"{BASE}/?curid={pageid}"
        revision = f"{BASE}/w/index.php?oldid={page['lastrevid']}" if page.get("lastrevid") else link
        history = f"{BASE}/w/index.php?curid={pageid}&action=history"
        attribution = (
            f"From the Simple English Wikipedia article “{title}” ({revision}), "
            f"by its contributors ({history}), CC BY-SA 4.0. Split into parts where needed and highlighted by Wordwell."
        )
        fields = dict(
            id=f"simplewiki-{pageid}", source="simplewiki", source_url=link, title=title,
            author="Simple English Wikipedia contributors", published=None,
            revision_url=revision, contributors_url=history, license="CC BY-SA 4.0",
            license_url="https://creativecommons.org/licenses/by-sa/4.0/", attribution=attribution,
            source_category=category, topic=topic,
        )
        records.extend(rows(fields, paragraphs))

    for path in source.raw.glob("[0-9]*.json"):
        try:
            page = json.loads(path.read_bytes())["query"]["pages"][0]
            category, topic = assignments.get(str(page["pageid"]), [next((item["title"] for item in page.get("categories", [])), "General"), None])
            ingest(page, category, topic)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    emit("simplewiki", records[:limit])
    print(f"Simple Wikipedia: {len(records)} readings from cached API responses", flush=True)

    if focus_queries:
        searches = [
            "maintain significant approach", "allocate consequence establish",
            "influence establish significant", "approach consequence influence",
            "maintain establish approach", "significant consequence maintain",
            "psychology behavior memory attention", "learning attention memory behavior",
        ]
        for query in searches:
            try:
                pages = api("search-" + query.replace(" ", "-") + ".json", list="search", srsearch=query, srnamespace=0, srlimit=10)["query"]["search"]
            except (OSError, ValueError, KeyError) as error:
                print(f"Skipping search {query}: {error}", flush=True)
                continue
            for result in pages:
                pageid = result["pageid"]
                if pageid in visited:
                    continue
                try:
                    data = api(f"{pageid}.json", prop="extracts|info|pageprops|categories", explaintext=1,
                               exsectionformat="plain", inprop="url", pageids=pageid, clshow="!hidden", cllimit=20)
                    ingest(data["query"]["pages"][0], "Vocabulary coverage")
                except (OSError, ValueError, KeyError, IndexError) as error:
                    print(f"Skipping page {pageid}: {error}", flush=True)
            emit("simplewiki", records[:limit])
            if len(records) >= limit:
                return

    for slot in range(max(map(len, CATEGORIES.values()))):
        for topic, category_names in CATEGORIES.items():
            category = category_names[slot]
            try:
                candidates = api(f"category-{topic}-{slot}.json", list="categorymembers", cmtitle=f"Category:{category}", cmtype="page", cmlimit=9)
                for item in candidates["query"]["categorymembers"]:
                    pageid = item["pageid"]
                    if pageid in visited:
                        continue
                    try:
                        data = api(f"{pageid}.json", prop="extracts|info|pageprops|categories", explaintext=1,
                                   exsectionformat="plain", inprop="url", pageids=pageid, clshow="!hidden", cllimit=20)
                        assignments[str(pageid)] = [category, topic]
                        assignments_path.write_text(json.dumps(assignments))
                        ingest(data["query"]["pages"][0], category, topic)
                    except (OSError, ValueError, KeyError, IndexError) as error:
                        print(f"Skipping {item['title']}: {error}", flush=True)
                    if len(records) >= limit:
                        break
            except (OSError, ValueError, KeyError) as error:
                print(f"Skipping category {category}: {error}", flush=True)
            emit("simplewiki", records[:limit])
            print(f"Simple Wikipedia: {len(records[:limit])} readings", flush=True)
            if len(records) >= limit:
                return


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--previous-cache", type=Path)
    parser.add_argument("--focus-queries", action="store_true")
    args = parser.parse_args()
    collect(args.limit, args.previous_cache, args.focus_queries)
