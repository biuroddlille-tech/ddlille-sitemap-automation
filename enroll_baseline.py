#!/usr/bin/env python3
"""Enroll the existing hosting files ONCE, locally, without uploading anything.
Run only against a complete copy of the current deployment, after account review.
The public hosting bytes must match. Never invent or regenerate the Google file.
"""
import argparse
import json
import re
from pathlib import Path
import shutil
import tempfile
from automation import PROJECT, SITE, baseline, digest, require


def enroll(source, google, fetch=None):
    source = Path(source)
    require(re.fullmatch(r'google[a-f0-9]+\.html', google or ''), 'Invalid Google filename')
    require(not Path('static').exists(), 'Baseline already exists; review changes explicitly')
    require((source/google).is_file(), 'Missing original Google verification file')
    allowed = {'index.html', '404.html', '_headers', 'robots.txt', 'sitemap.xml', google}
    files = list(source.iterdir())
    require(all(p.name in allowed and p.is_file() and not p.is_symlink() for p in files),
            'Unexpected files in deployment snapshot; manual review required')
    cfg = {'project': PROJECT, 'site_url': SITE, 'minimum_retained_ratio': .95,
           'verification_file': google,
           'static_files': {p.name: digest(p.read_bytes()) for p in files if p.name != 'sitemap.xml'}}
    require('index.html' in cfg['static_files'], 'Missing existing homepage')
    with tempfile.TemporaryDirectory(dir='.') as temp:
        stage = Path(temp)/'static'
        stage.mkdir()
        for name in cfg['static_files']:
            shutil.copyfile(source/name, stage/name)
        kwargs = {'directory': stage}
        if fetch:
            kwargs['fetch'] = fetch
        baseline(cfg, **kwargs)
        shutil.move(str(stage), 'static')
    Path('settings.json').write_text(json.dumps(cfg, indent=2)+'\n')
    return cfg


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', required=True)
    parser.add_argument('--google-file', required=True)
    args = parser.parse_args()
    enroll(args.source_dir, args.google_file)
    print('Existing Google file and static assets enrolled; no publication performed')
