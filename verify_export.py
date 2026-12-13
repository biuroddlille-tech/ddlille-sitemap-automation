#!/usr/bin/env python3
"""Validate an export locally; --live-sample adds six anonymous API GET requests."""
import argparse
from collections import Counter
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit
import xml.etree.ElementTree as ET
import generate_sitemap as g


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.canonicals = []
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a':
            self.urls.append(attrs.get('href'))
        if tag == 'script':
            self.scripts += 1
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonicals.append(attrs.get('href'))


def require(condition, message):
    if not condition:
        raise g.ExportError(message)


def verify(directory, live_sample=False):
    directory = Path(directory)
    report = json.loads((directory/'generation-report.json').read_text(encoding='utf-8'))
    manifest = json.loads((directory/'url-manifest.json').read_text(encoding='utf-8'))
    for name in ('sitemap.xml', 'sitemap.html', 'url-manifest.json'):
        actual = hashlib.sha256((directory/name).read_bytes()).hexdigest()
        require(actual == report['files_sha256'][name], f'Checksum mismatch: {name}')
    raw_xml = (directory/'sitemap.xml').read_bytes()
    require(len(raw_xml) <= 52428800, 'XML exceeds size limit')
    root = ET.fromstring(raw_xml)
    require(root.tag == f'{{{g.NS}}}urlset', 'Wrong XML namespace')
    nodes = root.findall(f'{{{g.NS}}}url')
    urls = [node.findtext(f'{{{g.NS}}}loc') for node in nodes]
    require(len(urls) <= 50000, 'URL limit exceeded')
    require(len(urls) == len(set(urls)) == report['urls'] == len(manifest), 'Missing or duplicate URLs')
    require(urls == [entry['url'] for entry in manifest], 'XML and manifest differ')
    for node, entry in zip(nodes, manifest):
        u = urlsplit(entry['url'])
        require(u.scheme == 'https' and u.netloc == 'ddlille.eu' and not u.query and not u.fragment,
                f'Noncanonical URL: {entry["url"]}')
        require(node.findtext(f'{{{g.NS}}}lastmod') == entry['lastmod'], 'lastmod mismatch')
        if entry['lastmod']:
            require(g.lastmod(entry['lastmod']) == entry['lastmod'], 'Invalid lastmod')
        if entry['group'] in ('Przewodniki', 'Aktualności', 'Wydarzenia'):
            require(bool(re.fullmatch(r'[a-z0-9]{24}', u.path.rsplit('/', 1)[-1])), 'Invalid document ID')
    counts = Counter(entry['group'] for entry in manifest)
    for collection, spec in g.COLLECTIONS.items():
        require(counts[spec['group']] == report['collections'][collection]['total'],
                f'API count mismatch: {collection}')
    require(counts['Strony'] == len(g.STATIC), 'Static routes missing')
    require(counts['Województwa'] == len(g.REGIONS), 'Region routes missing')
    parser = Links()
    parser.feed((directory/'sitemap.html').read_text(encoding='utf-8'))
    require(Counter(parser.urls) == Counter(urls), 'HTML link list differs from XML')
    require(parser.scripts == 0, 'HTML directory requires JavaScript')
    require(parser.canonicals == [g.ORIGIN+'/sitemap.html'], 'HTML canonical incorrect')
    checked = []
    if live_sample:
        for collection, spec in g.COLLECTIONS.items():
            candidates = [e for e in manifest if e['group'] == spec['group']]
            for entry in (candidates[0], candidates[-1]):
                doc = entry['url'].rsplit('/', 1)[-1]
                params = {'locale': 'pl', 'status': 'published'}
                fields = ['documentId', spec['title'], 'updatedAt', 'locale', 'publishedAt']
                if collection == 'przewodnikis':
                    fields.append('wojewodztwo')
                params.update({f'fields[{i}]': field for i, field in enumerate(fields)})
                row = g.get_json(f'{g.API}/{collection}/{doc}?{urlencode(params)}')['data']
                require(row['documentId'] == doc and row['locale'] == 'pl' and bool(row['publishedAt']),
                        'Live document identity/publication mismatch')
                require(row[spec['title']].strip() == entry['title'], 'Live title changed')
                require(g.lastmod(row['updatedAt']) == entry['lastmod'], 'Live modification date changed')
                if collection == 'przewodnikis':
                    require('/guide/'+g.region_slug(row['wojewodztwo'])+'/' in entry['url'],
                            'Live guide region mismatch')
                checked.append(entry['url'])
    return {'ok': True, 'urls': len(urls), 'counts': dict(counts), 'html_requires_js': False,
            'live_documents_verified': checked,
            'scope': 'Artifact and API consistency; not a Google indexing or rendered page test'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory')
    parser.add_argument('--live-sample', action='store_true')
    args = parser.parse_args()
    print(json.dumps(verify(args.directory, args.live_sample), ensure_ascii=False, indent=2))
