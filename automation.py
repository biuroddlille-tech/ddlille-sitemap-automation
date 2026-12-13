#!/usr/bin/env python3
"""Local preparation and checks. Only the explicit rollback command writes to CF.
Wrangler publication is a separate, gated workflow step, never called by prepare.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
import xml.etree.ElementTree as ET
import generate_sitemap as generator
from verify_export import verify

PROJECT = 'ddlille-sitemap'
SITE = 'https://ddlille-sitemap.pages.dev'
NS = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
LIMIT = 25 * 1024 * 1024


class NoAPIRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError('Cloudflare API redirect refused')


def require(value, message):
    if not value:
        raise RuntimeError(message)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def settings(path='settings.json'):
    cfg = json.loads(Path(path).read_text(encoding='utf-8'))
    require(cfg.get('project') == PROJECT and cfg.get('site_url') == SITE, 'Wrong project/origin')
    require(.95 <= cfg.get('minimum_retained_ratio', 0) <= 1, 'Invalid retention threshold')
    google = cfg.get('verification_file')
    require(isinstance(google, str) and re.fullmatch(r'google[a-f0-9]+\.html', google),
            'Google verification file has not been enrolled; publication blocked')
    files = cfg.get('static_files', {})
    require(google in files and 'index.html' in files, 'Incomplete baseline')
    for name, sha in files.items():
        require(name in {'index.html', '404.html', '_headers', 'robots.txt', google},
                'Unexpected static file; manual review required')
        require(re.fullmatch(r'[a-f0-9]{64}', sha or ''), 'Missing SHA-256 baseline')
    return cfg


def read_public(url):
    """Anonymous GET limited to this production/preview Pages project."""
    u = urlsplit(url)
    require(u.scheme == 'https' and (u.hostname == 'ddlille-sitemap.pages.dev' or
            u.hostname.endswith('.ddlille-sitemap.pages.dev')) and not u.username and not u.port,
            'Unexpected hosting URL')
    try:
        with urlopen(Request(url, headers={'Cache-Control': 'no-cache',
                     'User-Agent': 'DDLille-Daily-Sitemap/1.0'}, method='GET'), timeout=30) as r:
            require(r.status == 200 and urlsplit(r.url).hostname == u.hostname, 'Unexpected response or redirect')
            body = r.read(LIMIT+1)
            require(len(body) <= LIMIT, 'Response too large')
            return body
    except HTTPError as exc:
        raise RuntimeError(f'Public hosting HTTP {exc.code}; no publication') from None
    except (URLError, TimeoutError):
        raise RuntimeError('Public hosting unavailable; no publication') from None


def parse_map(body):
    require(len(body) <= LIMIT, 'Sitemap too large')
    root = ET.fromstring(body)
    require(root.tag == NS+'urlset', 'Response is not a sitemap')
    urls = [e.findtext(NS+'loc') for e in root.findall(NS+'url')]
    require(0 < len(urls) <= 50000 and len(set(urls)) == len(urls), 'Empty/duplicate/oversized map')
    for value in urls:
        require(isinstance(value, str), 'Missing URL')
        u = urlsplit(value)
        require(u.scheme == 'https' and u.netloc == 'ddlille.eu' and not u.query and not u.fragment,
                'Unexpected sitemap URL')
    return set(urls)


def groups(urls):
    result = Counter()
    for url in urls:
        parts = urlsplit(url).path.strip('/').split('/')
        if parts[0] in ('news', 'event') and len(parts) == 2:
            result[parts[0]] += 1
        elif parts[0] == 'guide' and len(parts) == 3:
            result['guide'] += 1
    return result


def retention(previous, new, ratio):
    require(len(new) >= math.ceil(len(previous)*ratio), 'Unexpected total URL loss')
    old, current = groups(previous), groups(new)
    for group, count in old.items():
        require(current[group] >= math.ceil(count*ratio), f'Unexpected URL loss in {group}')


def baseline(cfg, fetch=read_public, directory=Path('static')):
    assets = {}
    for name, sha in cfg['static_files'].items():
        path = directory/name
        require(path.is_file() and not path.is_symlink(), 'Missing baseline file')
        content = path.read_bytes()
        require(digest(content) == sha, f'Local baseline differs: {name}')
        if name != '_headers':  # Cloudflare parses this file; it is not publicly served.
            route = '/' if name == 'index.html' else '/'+name
            require(fetch(SITE+route) == content, f'Production file changed: {name}')
        assets[name] = content
    name = cfg['verification_file']
    require(assets[name].strip() == ('google-site-verification: '+name).encode(),
            'Incorrect Google verification file contents')
    return assets


def prepare(cfg, fetch=read_public, generate=generator.run, check=verify,
            output=Path('publish'), runtime=Path('runtime'), static=Path('static')):
    require(not output.exists() and not runtime.exists(), 'Use a fresh working directory')
    assets = baseline(cfg, fetch, static)
    previous_bytes = fetch(SITE+'/sitemap.xml')
    previous = parse_map(previous_bytes)
    with tempfile.TemporaryDirectory() as temp:
        export = Path(temp)/'generated'
        generate(export)
        check(export)
        candidate = (export/'sitemap.xml').read_bytes()
        current = parse_map(candidate)
        retention(previous, current, cfg['minimum_retained_ratio'])
        # Nothing exists at the publish path until all checks pass.
        stage = Path(temp)/'publish'
        stage.mkdir()
        for name, content in assets.items():
            (stage/name).write_bytes(content)
        (stage/'sitemap.xml').write_bytes(candidate)
        output.mkdir()
        try:
            for file in stage.iterdir():
                shutil.copyfile(file, output/file.name)
        except Exception:
            shutil.rmtree(output)
            raise
    runtime.mkdir()
    (runtime/'previous.xml').write_bytes(previous_bytes)
    report = {'previous_sha256': digest(previous_bytes), 'candidate_sha256': digest(candidate),
              'urls': len(current), 'changed': candidate != previous_bytes,
              'protected_files': cfg['static_files']}
    (runtime/'candidate.json').write_text(json.dumps(report, indent=2)+'\n')
    return report


def verify_host(origin, cfg, directory=Path('publish'), fetch=read_public):
    require(origin == SITE or (origin.startswith('https://') and
            urlsplit(origin).hostname.endswith('.ddlille-sitemap.pages.dev')), 'Wrong deployment URL')
    for name in ['sitemap.xml', *cfg['static_files']]:
        if name == '_headers':
            continue
        route = '/' if name == 'index.html' else '/'+name
        require(fetch(origin.rstrip('/')+route) == (directory/name).read_bytes(),
                f'Deployment content mismatch: {name}')
    return True


def cf_api(suffix='', method='GET'):
    account = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '')
    token = os.environ.get('CLOUDFLARE_API_TOKEN', '')
    require(re.fullmatch(r'[a-f0-9]{32}', account) and token, 'Missing Cloudflare CI credentials')
    require(re.fullmatch(r'cfat_[A-Za-z0-9_-]{20,200}', token),
            'GitHub secret is not a single account API token; copy only the cfat_ token value')
    require(method == 'GET' or (method == 'POST' and re.fullmatch(
        r'/deployments/[a-f0-9-]{36}/rollback', suffix)), 'Disallowed Cloudflare API write')
    url = f'https://api.cloudflare.com/client/v4/accounts/{account}/pages/projects/{PROJECT}{suffix}'
    phase = 'project access'
    try:
        if method == 'GET' and suffix == '':
            phase = 'token verification'
            verify_url = f'https://api.cloudflare.com/client/v4/accounts/{account}/tokens/verify'
            with build_opener(NoAPIRedirect).open(Request(verify_url, headers={
                    'Authorization': 'Bearer '+token, 'Accept': 'application/json',
                    'User-Agent': 'DDLille-Daily-Sitemap/1.0'}), timeout=30) as verification:
                verified = json.load(verification)
            require(verified.get('success') is True and
                    verified.get('result', {}).get('status') == 'active',
                    'Cloudflare account token is not active')
            phase = 'project access'
        with build_opener(NoAPIRedirect).open(Request(url, headers={'Authorization': 'Bearer '+token,
                     'Accept': 'application/json', 'User-Agent': 'DDLille-Daily-Sitemap/1.0'}, method=method), timeout=30) as response:
            payload = json.load(response)
    except HTTPError as error:
        codes = []
        try:
            details = json.loads(error.read(65536))
            def collect(items):
                for item in items if isinstance(items, list) else []:
                    if not isinstance(item, dict):
                        continue
                    if type(item.get('code')) is int:
                        codes.append(str(item['code']))
                    collect(item.get('error_chain', []))
            collect(details.get('errors', []))
        except Exception:
            pass
        raise RuntimeError(f'Cloudflare API {phase} HTTP {error.code}; error codes: '+
                           (','.join(codes) or 'unavailable')) from None
    except Exception:
        raise RuntimeError('Cloudflare API connection or response failed; credentials redacted') from None
    require(payload.get('success') is True, 'Cloudflare API rejected request')
    return payload['result']


def preflight(cfg, api=cf_api, fetch=read_public):
    project = api()
    require(project['name'] == PROJECT and project.get('subdomain') == 'ddlille-sitemap.pages.dev',
            'Wrong Cloudflare project')
    branch = project['production_branch']
    require(re.fullmatch(r'[A-Za-z0-9._/-]+', branch or ''), 'Invalid production branch')
    require(branch != 'daily-sitemap-preview', 'Preview branch is production; choose a different preview name')
    old_id = project['canonical_deployment']['id']
    require(re.fullmatch(r'[a-f0-9-]{36}', old_id or ''), 'No successful production deployment for rollback')
    baseline(cfg, fetch)
    saved = json.loads(Path('runtime/candidate.json').read_text())
    require(digest(fetch(SITE+'/sitemap.xml')) == saved['previous_sha256'],
            'Production sitemap changed during generation; retry next run')
    Path('runtime/preflight.json').write_text(json.dumps({'previous_id': old_id,
                                                        'production_branch': branch})+'\n')
    return {'production_branch': branch, 'changed': str(saved['changed']).lower()}


def rollback(bad_id, cfg, api=cf_api, fetch=read_public):
    state = json.loads(Path('runtime/preflight.json').read_text())
    previous_id = state['previous_id']
    require(re.fullmatch(r'[a-f0-9-]{36}', previous_id or ''), 'Invalid rollback target')
    current_id = api()['canonical_deployment']['id']
    if current_id != previous_id:
        require(re.fullmatch(r'[a-f0-9-]{36}', bad_id or '') and current_id == bad_id,
                'Deployment is not from this run; refusing to replace another deployment')
        api(f'/deployments/{previous_id}/rollback', method='POST')
        require(api()['canonical_deployment']['id'] == previous_id, 'Rollback not confirmed')
    require(fetch(SITE+'/sitemap.xml') == Path('runtime/previous.xml').read_bytes(),
            'Previous sitemap restoration not confirmed')
    baseline(cfg, fetch)
    return {'rolled_back': True, 'previous_id': previous_id}


def outputs(values):
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            for key, value in values.items():
                stream.write(f'{key}={value}\n')


def account_token_value(raw):
    values = set(re.findall(r'(?<![A-Za-z0-9_-])cfat_[A-Za-z0-9_-]{20,200}(?![A-Za-z0-9_-])', raw))
    require(len(values) == 1, 'Secret must contain exactly one account token; secure recopy required')
    return values.pop()


def normalize_token_for_job():
    require(os.environ.get('GITHUB_ACTIONS') == 'true' and os.environ.get('GITHUB_ENV'),
            'Token normalization is restricted to the GitHub runner environment')
    token = account_token_value(os.environ.get('CLOUDFLARE_API_TOKEN', ''))
    # Register masking before sharing the value with subsequent steps. This runner
    # environment file is ephemeral, never a repository file or uploaded artifact.
    print('::add-mask::'+token, flush=True)
    with open(os.environ['GITHUB_ENV'], 'a') as stream:
        stream.write('CLOUDFLARE_API_TOKEN='+token+'\n')
    print('Account token prepared in the masked job environment')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare', 'preflight', 'verify-host', 'rollback', 'health', 'normalize-token'])
    args = parser.parse_args()
    if args.command == 'normalize-token':
        normalize_token_for_job()
        return
    if args.command == 'health':
        Path('.state').mkdir(exist_ok=True)
        report = {'checked_at_utc': datetime.now(timezone.utc).isoformat(),
                  'result': os.environ.get('DAILY_RESULT', 'unknown')}
        if Path('runtime/candidate.json').exists():
            report['candidate'] = json.loads(Path('runtime/candidate.json').read_text())
        Path('.state/last-run.json').write_text(json.dumps(report, indent=2)+'\n')
        return
    cfg = settings()
    if args.command == 'prepare':
        print(json.dumps(prepare(cfg)))
    elif args.command == 'preflight':
        result = preflight(cfg)
        outputs(result)
        print(json.dumps(result))
    elif args.command == 'rollback':
        print(json.dumps(rollback(os.environ.get('BAD_DEPLOYMENT_ID', ''), cfg)))
    else:
        for attempt in range(5):
            try:
                verify_host(os.environ.get('DEPLOYMENT_URL', ''), cfg)
                print('Deployment XML and Google file verified byte for byte')
                return
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(2)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'FAILED: {exc}', file=sys.stderr)
        sys.exit(1)
