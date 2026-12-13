#!/usr/bin/env python3
"""DDLille: public Strapi GET -> validated local sitemap and HTML link directory.

Python 3.10+, standard library only. Never uploads, submits, or changes a server.
Output must be a NEW directory; a failed fetch cannot replace a previous export.
"""
import argparse
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

API = "https://ddlille-9b0a6ce9f6c7.herokuapp.com/api"
ORIGIN = "https://ddlille.eu"
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
REGIONS = tuple(sorted("dolnoslaskie kujawsko-pomorskie lodzkie lubelskie lubuskie "
    "malopolskie mazowieckie opolskie podkarpackie podlaskie pomorskie slaskie "
    "swietokrzyskie warminsko-mazurskie wielkopolskie zachodniopomorskie".split()))
STATIC = {"/": "Strona główna", "/about": "O nas", "/events": "Wydarzenia",
          "/news": "Aktualności", "/guide": "Przewodnik po Polsce",
          "/joinus": "Dołącz do nas", "/privacy": "Polityka prywatności",
          "/terms": "Warunki"}
COLLECTIONS = {
    "przewodnikis": {"title": "tytul", "group": "Przewodniki", "route": "guide"},
    "aktualnosci": {"title": "Tytul", "group": "Aktualności", "route": "news"},
    "events": {"title": "Tytul", "group": "Wydarzenia", "route": "event"},
}
ET.register_namespace("", NS)


class ExportError(Exception):
    pass


def get_json(url):
    """Only anonymous GET. Three bounded attempts for transient failures."""
    for attempt in range(3):
        try:
            request = Request(url, headers={"Accept": "application/json",
                "User-Agent": "DDLille-Sitemap-Exporter/1.0"}, method="GET")
            with urlopen(request, timeout=40) as response:
                if response.status != 200 or "json" not in response.headers.get("Content-Type", ""):
                    raise ExportError("API did not return HTTP 200 JSON")
                return json.load(response)
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise ExportError(f"API HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt == 2:
                raise ExportError("API unavailable after three attempts") from exc
        except (ValueError, UnicodeError) as exc:
            raise ExportError("Invalid API JSON") from exc
        time.sleep(2 ** attempt)
    raise ExportError("API fetch failed")


def api_url(collection, page, page_size):
    spec = COLLECTIONS[collection]
    fields = ["documentId", spec["title"], "updatedAt", "publishedAt", "locale"]
    if collection == "przewodnikis":
        fields.append("wojewodztwo")
    params = {"locale": "pl", "status": "published", "sort[0]": "documentId:asc",
              "pagination[page]": page, "pagination[pageSize]": page_size,
              "pagination[withCount]": "true"}
    params.update({f"fields[{i}]": value for i, value in enumerate(fields)})
    return f"{API}/{collection}?{urlencode(params)}"


def unpack_page(payload, page):
    try:
        data, meta = payload["data"], payload["meta"]["pagination"]
        total, size, count = meta["total"], meta["pageSize"], meta["pageCount"]
        if not isinstance(data, list) or not all(type(v) is int for v in (total, size, count)):
            raise ValueError()
        if size < 1 or total < 1 or count != math.ceil(total / size) or meta["page"] != page:
            raise ValueError()
        expected = min(size, total - (page - 1) * size)
        if expected < 1 or len(data) != expected:
            raise ValueError()
        return data, (total, size, count)
    except (KeyError, TypeError, ValueError) as exc:
        raise ExportError("Invalid, empty, or incomplete API pagination") from exc


def fetch_collection(collection, fetch=get_json, page_size=100):
    first_url = api_url(collection, 1, page_size)
    first = fetch(first_url)
    rows, expected = unpack_page(first, 1)
    records = list(rows)
    requests = [first_url]
    for page in range(2, expected[2] + 1):
        url = api_url(collection, page, expected[1])
        part, meta = unpack_page(fetch(url), page)
        if meta != expected:
            raise ExportError(f"Collection changed during pagination: {collection}")
        records.extend(part)
        requests.append(url)
    ids = [row.get("documentId") for row in records]
    if any(not isinstance(i, str) or not re.fullmatch(r"[a-z0-9]{24}", i) for i in ids):
        raise ExportError(f"Missing or invalid Strapi documentId: {collection}")
    if len(set(ids)) != expected[0] or ids != sorted(ids):
        raise ExportError(f"Duplicate, missing, or unsorted documents: {collection}")
    # A lightweight second count detects additions/deletions while this collection was read.
    count_url = api_url(collection, 1, 1)
    _, checked = unpack_page(fetch(count_url), 1)
    requests.append(count_url)
    if checked[0] != expected[0]:
        raise ExportError(f"Collection count changed: {collection}; run again")
    for row in records:
        if row.get("locale") != "pl" or not row.get("publishedAt"):
            raise ExportError(f"Unexpected locale or unpublished document: {collection}")
    return records, {"total": expected[0], "pages": expected[2], "requests": requests}


def region_slug(value):
    if not isinstance(value, str):
        raise ExportError("Missing region")
    value = unicodedata.normalize("NFKD", value.strip().lower().replace("ł", "l"))
    value = "".join(c for c in value if not unicodedata.combining(c))
    if value not in REGIONS:
        raise ExportError(f"Unknown region: {value!r}")
    return value


def lastmod(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError()
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (AttributeError, TypeError, ValueError) as exc:
        raise ExportError("Missing or invalid updatedAt; refusing fabricated lastmod") from exc


def build_entries(collections):
    entries = [{"url": ORIGIN + path, "title": title, "group": "Strony", "lastmod": None}
               for path, title in STATIC.items()]
    entries += [{"url": f"{ORIGIN}/guide/{region}", "title": f"Przewodnik: {region}",
                 "group": "Województwa", "lastmod": None} for region in REGIONS]
    for collection, records in collections.items():
        spec = COLLECTIONS[collection]
        for row in records:
            doc = row["documentId"]
            if not isinstance(doc, str) or not re.fullmatch(r"[a-z0-9]{24}", doc):
                raise ExportError("Invalid documentId")
            title = row.get(spec["title"])
            if not isinstance(title, str) or not title.strip():
                raise ExportError(f"Missing title: {collection}/{doc}")
            path = (f"/guide/{region_slug(row.get('wojewodztwo'))}/{doc}"
                    if collection == "przewodnikis" else f"/{spec['route']}/{doc}")
            entries.append({"url": ORIGIN + path, "title": title.strip(),
                            "group": spec["group"], "lastmod": lastmod(row.get("updatedAt"))})
    urls = [e["url"] for e in entries]
    if len(urls) != len(set(urls)):
        raise ExportError("Duplicate URLs")
    if len(entries) > 50000:
        raise ExportError("More than 50,000 URLs: implement a sitemap index before exporting")
    return sorted(entries, key=lambda e: e["url"])


def render_xml(entries):
    root = ET.Element(f"{{{NS}}}urlset")
    for entry in entries:
        node = ET.SubElement(root, f"{{{NS}}}url")
        ET.SubElement(node, f"{{{NS}}}loc").text = entry["url"]
        if entry["lastmod"]:
            ET.SubElement(node, f"{{{NS}}}lastmod").text = entry["lastmod"]
    ET.indent(root)
    content = ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
    if len(content) > 52428800:
        raise ExportError("Sitemap exceeds 50 MiB")
    return content


def render_html(entries):
    parts = ['<!doctype html><html lang="pl"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>Mapa strony – Dzien Dobry Lille</title>',
        '<meta name="description" content="Wszystkie opublikowane aktualności, wydarzenia i przewodniki Dzien Dobry Lille.">',
        f'<link rel="canonical" href="{ORIGIN}/sitemap.html">',
        '<style>body{font:18px/1.5 system-ui;max-width:70rem;margin:2rem auto;padding:0 1rem}li{margin:.5rem 0}a{color:#174b81}</style>',
        '</head><body><main><h1>Mapa strony Dzien Dobry Lille</h1>',
        '<p>Pełny spis publikacji. Linki działają bez JavaScript.</p>']
    for group in ("Strony", "Województwa", "Aktualności", "Wydarzenia", "Przewodniki"):
        parts.append(f'<section><h2>{group}</h2><ul>')
        for entry in entries:
            if entry["group"] == group:
                parts.append(f'<li><a href="{html.escape(entry["url"], quote=True)}">{html.escape(entry["title"])}</a></li>')
        parts.append('</ul></section>')
    parts.append('</main></body></html>')
    return '\n'.join(parts).encode('utf-8') + b'\n'


def save_export(output, entries, evidence):
    output = Path(output).resolve()
    if output.exists():
        raise ExportError("Output directory already exists; choose a NEW directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".ddlille-export-", dir=output.parent))
    try:
        (stage / "sitemap.xml").write_bytes(render_xml(entries))
        (stage / "sitemap.html").write_bytes(render_html(entries))
        (stage / "url-manifest.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
        evidence = dict(evidence)
        evidence["urls"] = len(entries)
        evidence["files_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                     for p in sorted(stage.iterdir())}
        (stage / "generation-report.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
        os.rename(stage, output)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def run(output, fetch=get_json, page_size=100):
    if Path(output).exists():
        raise ExportError("Output directory already exists; previous files kept untouched")
    collections, evidence = {}, {"started_at_utc": datetime.now(timezone.utc).isoformat(),
        "api": API, "origin": ORIGIN, "locale": "pl", "status": "published", "collections": {}}
    for name in COLLECTIONS:
        collections[name], evidence["collections"][name] = fetch_collection(name, fetch, page_size)
    entries = build_entries(collections)
    evidence["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    save_export(output, entries, evidence)
    return evidence | {"urls": len(entries)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, help="New local output directory; never a server destination")
    args = parser.parse_args()
    try:
        result = run(args.output_dir)
        print(json.dumps({"output": str(Path(args.output_dir).resolve()), "urls": result["urls"],
            "collections": {k: v["total"] for k, v in result["collections"].items()}}, ensure_ascii=False))
    except (ExportError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
