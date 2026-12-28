#!/usr/bin/env python3
"""Independent, standard-library RSS publisher. Never modifies the sitemap project."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from generate_sitemap import region_slug

API = 'https://ddlille-9b0a6ce9f6c7.herokuapp.com/api/przewodnikis'
ORIGIN = 'https://ddlille.eu'
PROJECT = 'ddlille-rss'
HOST = 'https://ddlille-rss.pages.dev'
MEDIA = 'http://search.yahoo.com/mrss/'
ET.register_namespace('media', MEDIA)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(url):
    with urlopen(Request(url, headers={'User-Agent': 'DDLille-RSS/1.0',
                                      'Accept': 'application/json'}), timeout=40) as r:
        require(r.status == 200 and 'json' in r.headers.get('Content-Type', ''),
                'API must return HTTP 200 JSON')
        return json.load(r)


def fetch_locale(locale, fetch=read_json):
    records, expected = [], None
    page = 1
    while True:
        params = {'locale': locale, 'status': 'published', 'sort[0]': 'documentId:asc',
                  'pagination[page]': page, 'pagination[pageSize]': 100,
                  'pagination[withCount]': 'true', 'populate[zdjecie1]': 'true'}
        p = fetch(API + '?' + urlencode(params))
        rows, m = p['data'], p['meta']['pagination']
        total, size, pages = m['total'], m['pageSize'], m['pageCount']
        require(all(type(x) is int for x in (total, size, pages)), 'Invalid pagination types')
        require(total > 0 and size > 0 and pages == math.ceil(total / size), 'Empty or invalid pagination')
        require(m['page'] == page and len(rows) == min(size, total - (page - 1) * size),
                'Incomplete API page')
        current = (total, size, pages)
        expected = expected or current
        require(current == expected, 'API collection changed during pagination')
        for row in rows:
            require(row.get('locale') == locale and row.get('publishedAt'), 'Wrong locale or draft')
        records.extend(rows)
        if page == pages:
            break
        page += 1
    ids = [r.get('documentId') for r in records]
    require(all(isinstance(x, str) and re.fullmatch('[a-z0-9]{24}', x) for x in ids), 'Invalid document ID')
    require(len(set(ids)) == expected[0] and ids == sorted(ids), 'Duplicate or unordered documents')
    return records


def date(value):
    d = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(d.tzinfo is not None, 'Date must have timezone')
    return d.astimezone(timezone.utc)


def text_blocks(blocks):
    if isinstance(blocks, list):
        return ' '.join(filter(None, (text_blocks(b) for b in blocks)))
    if isinstance(blocks, dict):
        return blocks.get('text', '') + text_blocks(blocks.get('children', []))
    return ''


def clean(value, limit):
    return re.sub(r'\s+', ' ', value).strip()[:limit]


def entries(rows, polish, locale, limit=50):
    result, skipped = [], []
    for row in rows:
        doc = row['documentId']
        base = polish.get(doc)
        if not base:
            skipped.append({'documentId': doc, 'reason': 'no published Polish route'})
            continue
        image = row.get('zdjecie1')
        if isinstance(image, list):
            image = image[0] if image else None
        image = image or {}
        image_url, mime = image.get('url', ''), image.get('mime', '')
        u = urlsplit(image_url)
        if u.scheme != 'https' or u.hostname != 'res.cloudinary.com' or not mime.startswith('image/'):
            skipped.append({'documentId': doc, 'reason': 'no valid public image'})
            continue
        title = clean(row.get('tytul', ''), 100)
        description = clean(text_blocks(row.get('tresc', [])), 500)
        require(title and description, 'Missing title or description: ' + doc)
        result.append({'id': doc, 'title': title, 'description': description,
                       'url': ORIGIN + '/guide/' + region_slug(base['wojewodztwo']) + '/' + doc,
                       'published': date(row['publishedAt']),
                       'image': image_url, 'mime': mime, 'locale': locale})
    result.sort(key=lambda r: (r['published'], r['id']), reverse=True)
    require(len(result) >= 1, 'No publishable RSS items for ' + locale)
    return result[:limit], skipped


def render(rows, locale):
    root = ET.Element('rss', version='2.0')
    channel = ET.SubElement(root, 'channel')
    name = 'Przewodnik po Polsce' if locale == 'pl' else 'Guide de voyage en Pologne'
    for tag, value in [('title', 'Dzień Dobry Lille — ' + name), ('link', ORIGIN + '/guide'),
                       ('description', name + ' — Dzień Dobry Lille / Bonjour Lille'),
                       ('language', locale), ('ttl', '1440'),
                       ('lastBuildDate', format_datetime(max(r['published'] for r in rows)))]:
        ET.SubElement(channel, tag).text = value
    for r in rows:
        item = ET.SubElement(channel, 'item')
        for tag in ('title', 'description'):
            ET.SubElement(item, tag).text = r[tag]
        ET.SubElement(item, 'link').text = r['url']
        ET.SubElement(item, 'guid', isPermaLink='false').text = 'ddlille-guide-' + locale + '-' + r['id']
        ET.SubElement(item, 'pubDate').text = format_datetime(r['published'])
        ET.SubElement(item, '{' + MEDIA + '}content', url=r['image'], type=r['mime'], medium='image')
    ET.indent(root)
    xml = ET.tostring(root, encoding='utf-8', xml_declaration=True) + b'\n'
    validate(xml, locale)
    return xml


def validate(xml, locale):
    root = ET.fromstring(xml)
    require(root.tag == 'rss' and root.get('version') == '2.0', 'RSS 2.0 required')
    require(root.findtext('channel/language') == locale, 'Wrong RSS language')
    items = root.findall('channel/item')
    require(0 < len(items) <= 50, 'Unexpected RSS item count')
    guids = []
    for item in items:
        u = urlsplit(item.findtext('link') or '')
        require(u.scheme == 'https' and u.netloc == 'ddlille.eu' and u.path.startswith('/guide/'),
                'Item must link to the claimed DDLille domain')
        require(item.findtext('title') and item.findtext('description'), 'Missing Pin text')
        image = item.find('{' + MEDIA + '}content')
        require(image is not None and image.get('url', '').startswith('https://res.cloudinary.com/'),
                'Missing Pin image')
        guid = item.findtext('guid')
        require(guid and guid.startswith('ddlille-guide-' + locale + '-'), 'Wrong GUID')
        require(item.find('guid').get('isPermaLink') == 'false', 'GUID must be opaque')
        date(format_to_iso(item.findtext('pubDate')))
        guids.append(guid)
    require(len(guids) == len(set(guids)), 'Duplicate GUID')
    return len(items)


def format_to_iso(value):
    from email.utils import parsedate_to_datetime
    return parsedate_to_datetime(value).isoformat()


def generate(output):
    pl, fr = fetch_locale('pl'), fetch_locale('fr')
    polish = {r['documentId']: r for r in pl}
    output = Path(output)
    require(not output.exists(), 'Use a new output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.rss-stage-', dir=output.parent))
    try:
        report = {'source_counts': {'pl': len(pl), 'fr': len(fr)}, 'feeds': {},
                  'destination_language_warning': 'PL and FR currently share article URLs; destination language follows the website preference.'}
        for locale, rows in [('pl', pl), ('fr', fr)]:
            selected, skipped = entries(rows, polish, locale)
            body = render(selected, locale)
            (stage / ('guide-' + locale + '.xml')).write_bytes(body)
            report['feeds'][locale] = {'items': len(selected), 'skipped': skipped,
                                      'sha256': hashlib.sha256(body).hexdigest()}
        (stage / '_headers').write_text('/*.xml\n  Content-Type: application/rss+xml; charset=utf-8\n  Cache-Control: public, max-age=300\n', encoding='utf-8')
        (stage / 'index.html').write_text('<!doctype html><html lang="pl"><meta charset="utf-8"><title>RSS DDLille</title><h1>Przewodnik DDLille — RSS</h1><p><a href="guide-pl.xml">Polski</a> | <a href="guide-fr.xml">Français</a></p><p><a href="https://ddlille.eu/guide">Przewodnik / Guide</a></p></html>', encoding='utf-8')
        (stage / 'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        stage.rename(output)
        print(json.dumps(report, ensure_ascii=False))
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def cf_api(path, method='GET', payload=None):
    account = os.environ['CLOUDFLARE_ACCOUNT_ID']
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request('https://api.cloudflare.com/client/v4/accounts/' + account + '/pages/projects' + path,
                  data=data, method=method, headers={'Authorization': 'Bearer ' + os.environ['CLOUDFLARE_API_TOKEN'],
                                                     'Content-Type': 'application/json'})
    with urlopen(req, timeout=40) as r:
        d = json.load(r)
    require(d.get('success'), 'Cloudflare operation failed')
    return d['result']


def project():
    # Hard-coded independent project. Never writes to ddlille-sitemap.
    try:
        p = cf_api('/' + PROJECT)
    except HTTPError as e:
        if e.code != 404:
            raise
        p = cf_api('', 'POST', {'name': PROJECT, 'production_branch': 'main'})
    require(p['name'] == PROJECT and p['subdomain'] == 'ddlille-rss.pages.dev', 'Unexpected project')
    old = (p.get('canonical_deployment') or {}).get('id', '')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
            f.write('previous=' + old + '\n')
    print('Independent RSS project ready; previous deployment:', old or 'none')


def verify(output):
    attempts = 7
    for locale in ('pl', 'fr'):
        filename = 'guide-' + locale + '.xml'
        expected = (Path(output) / filename).read_bytes()
        validate(expected, locale)
        expected_hash = hashlib.sha256(expected).hexdigest()
        url = HOST + '/' + filename + '?' + urlencode({'rss_sha256': expected_hash})
        for attempt in range(1, attempts + 1):
            try:
                with urlopen(Request(url, headers={
                        'Cache-Control': 'no-cache',
                        'User-Agent': 'DDLille-RSS-Healthcheck/1.0'}), timeout=40) as response:
                    body = response.read()
                    require(response.status == 200 and
                            'xml' in response.headers.get('Content-Type', ''),
                            'Public XML response invalid')
                require(body == expected, 'Published RSS differs from tested candidate')
                count = validate(body, locale)
            except (OSError, ValueError) as error:
                if attempt == attempts:
                    raise
                print(filename, 'verification attempt', attempt, 'failed:', error,
                      '; retrying in 10 seconds')
                time.sleep(10)
            else:
                print(filename, 'verified:', count, 'items')
                break


def rollback():
    old = os.environ.get('RSS_PREVIOUS_DEPLOYMENT', '')
    if old:
        cf_api('/' + PROJECT + '/deployments/' + old + '/rollback', 'POST')
        print('Previous RSS deployment restored')
    else:
        print('No previous RSS deployment exists; review failed first publication')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['generate', 'project', 'verify', 'rollback'])
    parser.add_argument('--output', default='rss-publish')
    args = parser.parse_args()
    if args.command == 'generate':
        generate(args.output)
    elif args.command == 'project':
        project()
    elif args.command == 'verify':
        verify(args.output)
    else:
        rollback()
