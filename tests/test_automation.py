import contextlib
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import automation as a
import enroll_baseline as enroll

GOOGLE = 'google0123456789abcdef.html'
OLD_ID = '11111111-1111-1111-1111-111111111111'
NEW_ID = '22222222-2222-2222-2222-222222222222'
OTHER_ID = '33333333-3333-3333-3333-333333333333'


def xml(count=20, group='news'):
    rows = ''.join(f'<url><loc>https://ddlille.eu/{group}/{i:024d}</loc></url>' for i in range(count))
    return ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            +rows+'</urlset>').encode()


@contextlib.contextmanager
def workspace():
    old = Path.cwd()
    with tempfile.TemporaryDirectory() as temp:
        os.chdir(temp)
        try:
            yield Path(temp)
        finally:
            os.chdir(old)


class AutomationTests(unittest.TestCase):
    def fixture(self):
        assets = {'index.html': b'<!doctype html><title>Existing page</title>',
                  GOOGLE: ('google-site-verification: '+GOOGLE).encode(),
                  '_headers': b'/sitemap.xml\n  Content-Type: application/xml\n'}
        Path('static').mkdir()
        for name, body in assets.items():
            (Path('static')/name).write_bytes(body)
        cfg = {'project': a.PROJECT, 'site_url': a.SITE, 'minimum_retained_ratio': .95,
               'verification_file': GOOGLE, 'static_files': {k:a.digest(v) for k,v in assets.items()}}
        Path('settings.json').write_text(json.dumps(cfg))
        def fetch(url):
            if url == a.SITE+'/sitemap.xml':
                return xml(20)
            name = url.rsplit('/',1)[-1] or 'index.html'
            return assets[name]
        return cfg, assets, fetch

    def generate(self, target, count=21):
        target.mkdir()
        (target/'sitemap.xml').write_bytes(xml(count))

    def project(self, deployment=OLD_ID):
        return {'name': a.PROJECT, 'subdomain': 'ddlille-sitemap.pages.dev',
                'production_branch': 'main', 'canonical_deployment': {'id': deployment}}

    def test_unenrolled_verification_prevents_activation(self):
        with workspace():
            Path('settings.json').write_text(json.dumps({'project':a.PROJECT,'site_url':a.SITE,
                'minimum_retained_ratio':.95,'verification_file':None,'static_files':{}}))
            with self.assertRaisesRegex(RuntimeError,'not been enrolled'):
                a.settings()

    def test_unknown_or_worker_files_refused(self):
        with workspace():
            cfg, _, _ = self.fixture()
            cfg['static_files']['_worker.js'] = '0'*64
            Path('settings.json').write_text(json.dumps(cfg))
            with self.assertRaises(RuntimeError):a.settings()

    def test_complete_candidate_retains_google_file_byte_for_byte(self):
        with workspace():
            cfg, assets, fetch = self.fixture()
            r = a.prepare(cfg, fetch, self.generate, lambda p:None)
            self.assertTrue(r['changed'])
            self.assertEqual((Path('publish')/GOOGLE).read_bytes(), assets[GOOGLE])
            self.assertEqual((Path('publish')/'index.html').read_bytes(),assets['index.html'])
            self.assertEqual(set(p.name for p in Path('publish').iterdir()),set(assets)|{'sitemap.xml'})

    def test_unchanged_xml_skips_publication(self):
        with workspace():
            cfg, _, fetch = self.fixture()
            r = a.prepare(cfg,fetch,lambda p:self.generate(p,20),lambda p:None)
            self.assertFalse(r['changed'])

    def test_strapi_failure_never_builds_publish_directory(self):
        with workspace():
            cfg, _, fetch = self.fixture()
            def failing(target):raise RuntimeError('API failed')
            with self.assertRaises(RuntimeError):a.prepare(cfg,fetch,failing,lambda p:None)
            self.assertFalse(Path('publish').exists())

    def test_failed_validation_never_builds_publish_directory(self):
        with workspace():
            cfg, _, fetch = self.fixture()
            def failing(target):raise RuntimeError('Invalid generated map')
            with self.assertRaises(RuntimeError):a.prepare(cfg,fetch,self.generate,failing)
            self.assertFalse(Path('publish').exists())

    def test_hosting_403_never_builds_publish_directory(self):
        with workspace():
            cfg, _, _ = self.fixture()
            def failing(url):raise RuntimeError('HTTP 403')
            with self.assertRaises(RuntimeError):a.prepare(cfg,failing,self.generate,lambda p:None)
            self.assertFalse(Path('publish').exists())

    def test_changed_google_file_prevents_publication(self):
        with workspace():
            cfg, _, fetch = self.fixture()
            def changed(url):return b'changed' if url.endswith(GOOGLE) else fetch(url)
            with self.assertRaises(RuntimeError):a.prepare(cfg,changed,self.generate,lambda p:None)
            self.assertFalse(Path('publish').exists())

    def test_local_google_tampering_detected(self):
        with workspace():
            cfg, _, fetch = self.fixture()
            (Path('static')/GOOGLE).write_bytes(b'incorrect')
            with self.assertRaises(RuntimeError):a.baseline(cfg,fetch)

    def test_incomplete_map_and_html_response_refused(self):
        with self.assertRaises(Exception):a.parse_map(b'<!doctype html><html></html>')
        with self.assertRaises(Exception):a.parse_map(xml()[:-10])

    def test_duplicate_urls_refused(self):
        data=xml().replace(b'</urlset>',b'<url><loc>https://ddlille.eu/news/000000000000000000000000</loc></url></urlset>')
        with self.assertRaises(RuntimeError):a.parse_map(data)

    def test_large_drop_in_one_group_refused_even_when_total_grows(self):
        old=a.parse_map(xml(100))|a.parse_map(xml(100,'event'))
        new=a.parse_map(xml(200))|a.parse_map(xml(90,'event'))
        with self.assertRaisesRegex(RuntimeError,'event'):a.retention(old,new,.95)

    def test_small_published_deletion_allowed(self):
        a.retention(a.parse_map(xml(100)),a.parse_map(xml(99)),.95)

    def test_preview_bytes_must_match(self):
        with workspace():
            cfg, assets, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            def preview(url):
                path=url.rsplit('/',1)[-1] or 'index.html'
                return xml(21) if path=='sitemap.xml' else assets[path]
            self.assertTrue(a.verify_host('https://abc.ddlille-sitemap.pages.dev',cfg,fetch=preview))
            with self.assertRaises(RuntimeError):a.verify_host('https://other.pages.dev',cfg,fetch=preview)
            with self.assertRaises(RuntimeError):a.verify_host(a.SITE,cfg,fetch=lambda url:b'bad')

    def test_preflight_observes_real_branch_and_previous_deployment(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            project=self.project();project['production_branch']='production'
            result=a.preflight(cfg,api=lambda:project,fetch=fetch)
            self.assertEqual(result['production_branch'],'production')
            self.assertEqual(json.loads(Path('runtime/preflight.json').read_text())['previous_id'],OLD_ID)

    def test_concurrent_production_change_prevents_publishing(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            def changed(url):return xml(22) if url.endswith('sitemap.xml') else fetch(url)
            with self.assertRaises(RuntimeError):a.preflight(cfg,api=self.project,fetch=changed)

    def test_rollback_restores_only_this_runs_deployment(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            a.preflight(cfg,api=self.project,fetch=fetch)
            calls=[];state={'id':NEW_ID}
            def api(suffix='',method='GET'):
                calls.append((suffix,method))
                if method=='POST':state['id']=OLD_ID;return {}
                return self.project(state['id'])
            self.assertTrue(a.rollback(NEW_ID,cfg,api=api,fetch=fetch)['rolled_back'])
            self.assertIn((f'/deployments/{OLD_ID}/rollback','POST'),calls)

    def test_rollback_will_not_overwrite_someone_elses_deployment(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            a.preflight(cfg,api=self.project,fetch=fetch)
            calls=[]
            def api(suffix='',method='GET'):
                calls.append(method);return self.project(OTHER_ID)
            with self.assertRaises(RuntimeError):a.rollback(NEW_ID,cfg,api=api,fetch=fetch)
            self.assertNotIn('POST',calls)

    def test_failed_publication_with_unchanged_production_needs_no_write(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            a.preflight(cfg,api=self.project,fetch=fetch)
            calls=[]
            def api(suffix='',method='GET'):
                calls.append(method);return self.project()
            self.assertTrue(a.rollback('',cfg,api=api,fetch=fetch)['rolled_back'])
            self.assertNotIn('POST',calls)

    def test_baseline_enrollment_is_read_only_to_hosting(self):
        with workspace():
            cfg, assets, fetch=self.fixture()
            Path('static').rename('source')
            result=enroll.enroll(Path('source'),GOOGLE,fetch)
            self.assertEqual(result['static_files'],cfg['static_files'])
            self.assertEqual(a.settings()['verification_file'],GOOGLE)

    def test_preview_branch_cannot_be_production(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            project=self.project();project['production_branch']='daily-sitemap-preview'
            with self.assertRaises(RuntimeError):a.preflight(cfg,api=lambda:project,fetch=fetch)

    def test_missing_rollback_identity_is_not_silently_reported_as_success(self):
        with workspace():
            cfg, _, fetch=self.fixture()
            a.prepare(cfg,fetch,self.generate,lambda p:None)
            a.preflight(cfg,api=self.project,fetch=fetch)
            with self.assertRaises(RuntimeError):
                a.rollback('',cfg,api=lambda:self.project(NEW_ID),fetch=fetch)

    def test_google_filename_cannot_escape_source_directory(self):
        with workspace():
            with self.assertRaises(RuntimeError):enroll.enroll(Path('.'),'../google123.html')
            self.assertFalse(Path('static').exists())

    def test_current_1675_url_fixture(self):
        data=(Path(__file__).parent/'fixtures'/'sitemap.xml').read_bytes()
        self.assertEqual(len(a.parse_map(data)),1675)
        self.assertEqual(a.groups(a.parse_map(data)),{'guide':611,'news':938,'event':102})


if __name__=='__main__':unittest.main(verbosity=2)
