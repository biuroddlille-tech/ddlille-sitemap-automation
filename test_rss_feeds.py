import copy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch, MagicMock
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET
import rss_feeds as r


def row(locale='pl', doc='a' * 24):
    return {'documentId': doc, 'locale': locale, 'publishedAt': '2026-12-11T14:00:00Z',
            'wojewodztwo': 'świętokrzyskie', 'tytul': 'Pałac & ogród <Polska> — été',
            'tresc': [{'type': 'paragraph', 'children': [{'text': 'Zażółć & été <test>.'}]}],
            'zdjecie1': {'url': 'https://res.cloudinary.com/demo/image/upload/a.jpg', 'mime': 'image/jpeg'}}


def page(rows, number=1, total=None, size=100):
    total = len(rows) if total is None else total
    return {'data': rows, 'meta': {'pagination': {'page': number, 'pageSize': size,
                            'pageCount': (total + size - 1) // size, 'total': total}}}


class RSS(unittest.TestCase):
    def test_public_verification_identifies_ddlille_client(self):
        with tempfile.TemporaryDirectory() as d:
            bodies = {}
            for locale in ('pl', 'fr'):
                bodies[locale] = r.render(self.selected(locale), locale)
                (Path(d) / ('guide-' + locale + '.xml')).write_bytes(bodies[locale])
            def open_feed(request, timeout):
                self.assertEqual(request.get_header('User-agent'), 'DDLille-RSS-Healthcheck/1.0')
                self.assertEqual(urlsplit(request.full_url).netloc, 'ddlille-rss.pages.dev')
                response = MagicMock()
                response.status = 200
                response.headers = {'Content-Type': 'application/rss+xml; charset=utf-8'}
                response.read.return_value = bodies['pl' if urlsplit(request.full_url).path.endswith('pl.xml') else 'fr']
                response.__enter__.return_value = response
                return response
            with patch.object(r, 'urlopen', side_effect=open_feed) as opener:
                r.verify(d)
            self.assertEqual(opener.call_count, 2)

    def test_verification_retries_stale_french_feed(self):
        with tempfile.TemporaryDirectory() as output:
            bodies = {}
            for locale in ('pl', 'fr'):
                bodies[locale] = r.render(self.selected(locale), locale)
                (Path(output) / ('guide-' + locale + '.xml')).write_bytes(bodies[locale])
            reads = []
            def open_feed(request, timeout):
                path = urlsplit(request.full_url).path
                locale = 'pl' if path.endswith('pl.xml') else 'fr'
                reads.append(locale)
                query = parse_qs(urlsplit(request.full_url).query)
                self.assertEqual(query['rss_sha256'], [r.hashlib.sha256(bodies[locale]).hexdigest()])
                response = MagicMock()
                response.status = 200
                response.headers = {'Content-Type': 'application/rss+xml'}
                response.read.return_value = b'stale' if reads == ['pl', 'fr'] else bodies[locale]
                response.__enter__.return_value = response
                return response
            with patch.object(r, 'urlopen', side_effect=open_feed), patch.object(r.time, 'sleep') as sleep:
                r.verify(output)
            self.assertEqual(reads, ['pl', 'fr', 'fr'])
            sleep.assert_called_once_with(10)

    def test_verification_fails_after_bounded_retries(self):
        with tempfile.TemporaryDirectory() as output:
            expected = r.render(self.selected(), 'pl')
            (Path(output) / 'guide-pl.xml').write_bytes(expected)
            response = MagicMock()
            response.status = 200
            response.headers = {'Content-Type': 'application/rss+xml'}
            response.read.return_value = b'wrong production content'
            response.__enter__.return_value = response
            with patch.object(r, 'urlopen', return_value=response) as opener, patch.object(r.time, 'sleep') as sleep:
                with self.assertRaisesRegex(ValueError, 'Published RSS differs'):
                    r.verify(output)
            self.assertEqual(opener.call_count, 7)
            self.assertEqual(sleep.call_count, 6)

    def selected(self, locale='pl', rows=None):
        rows = [row(locale)] if rows is None else rows
        return r.entries(rows, {'a' * 24: row()}, locale)[0]

    def test_roundtrip_unicode_and_xml_escaping(self):
        xml = r.render(self.selected(), 'pl')
        self.assertIn(b'&amp;', xml)
        item = ET.fromstring(xml).find('channel/item')
        self.assertEqual(item.findtext('description'), 'Zażółć & été <test>.')

    def test_french_uses_original_polish_route(self):
        rows = [row('fr')]
        rows[0]['wojewodztwo'] = 'Sainte-Croix'
        self.assertIn('/swietokrzyskie/', self.selected('fr', rows)[0]['url'])

    def test_language_guids_differ(self):
        a = ET.fromstring(r.render(self.selected(), 'pl')).findtext('channel/item/guid')
        b = ET.fromstring(r.render(self.selected('fr'), 'fr')).findtext('channel/item/guid')
        self.assertNotEqual(a, b)

    def test_deterministic_generation(self):
        self.assertEqual(r.render(self.selected(), 'pl'), r.render(self.selected(), 'pl'))

    def test_stable_guid_after_text_edit(self):
        a = self.selected()
        b = copy.deepcopy(a)
        b[0]['title'] = 'Nowy tytuł'
        self.assertEqual(ET.fromstring(r.render(a, 'pl')).findtext('channel/item/guid'),
                         ET.fromstring(r.render(b, 'pl')).findtext('channel/item/guid'))

    def test_missing_image_refuses_empty_feed(self):
        a = row(); a['zdjecie1'] = None
        with self.assertRaises(ValueError):
            self.selected(rows=[a])

    def test_missing_translation_not_fabricated(self):
        with self.assertRaises(ValueError):
            r.entries([row('fr')], {}, 'fr')

    def test_wrong_image_host_not_published(self):
        a = row(); a['zdjecie1']['url'] = 'https://evil.example/x.jpg'
        with self.assertRaises(ValueError):
            self.selected(rows=[a])

    def test_latest_50_and_order(self):
        rows = [row(doc=f'{i:024d}') for i in range(60)]
        selected, _ = r.entries(rows, {x['documentId']: x for x in rows}, 'pl')
        self.assertEqual(len(selected), 50)
        self.assertEqual(selected[0]['id'], f'{59:024d}')

    def test_missing_text_rejected(self):
        a = row(); a['tresc'] = []
        with self.assertRaises(ValueError):
            self.selected(rows=[a])

    def test_wrong_claimed_domain_rejected(self):
        a = self.selected(); a[0]['url'] = 'https://ddlille-rss.pages.dev/guide/x'
        with self.assertRaises(ValueError):
            r.render(a, 'pl')

    def test_duplicate_guid_rejected(self):
        a = self.selected()
        with self.assertRaises(ValueError):
            r.render(a + a, 'pl')

    def test_wrong_language_rejected(self):
        with self.assertRaises(ValueError):
            r.validate(r.render(self.selected(), 'pl'), 'fr')

    def test_naive_date_rejected(self):
        with self.assertRaises(ValueError):
            r.date('2026-12-11T14:00:00')

    def test_full_pagination(self):
        rows = [row(doc=f'{i:024d}') for i in range(101)]
        def fetch(url):
            n = int(parse_qs(urlsplit(url).query)['pagination[page]'][0])
            return page(rows[(n - 1)*100:n*100], n, 101)
        self.assertEqual(len(r.fetch_locale('pl', fetch)), 101)

    def test_incomplete_page_rejected(self):
        with self.assertRaises(ValueError):
            r.fetch_locale('pl', lambda u: page([row()], total=2))

    def test_empty_api_rejected(self):
        with self.assertRaises(ValueError):
            r.fetch_locale('pl', lambda u: page([]))

    def test_locale_and_draft_rejected(self):
        for field, value in [('locale', 'fr'), ('publishedAt', None)]:
            with self.subTest(field=field):
                a = row(); a[field] = value
                with self.assertRaises(ValueError):
                    r.fetch_locale('pl', lambda u: page([a]))

    def test_existing_output_unchanged_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'feeds'; p.mkdir()
            old = p / 'guide-pl.xml'; old.write_bytes(b'previous-good')
            with patch.object(r, 'fetch_locale', side_effect=RuntimeError('API unavailable')):
                with self.assertRaises(RuntimeError):
                    r.generate(p)
            self.assertEqual(old.read_bytes(), b'previous-good')

    def test_no_partial_output_if_french_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'feeds'
            bad = row('fr'); bad['tresc'] = []
            with patch.object(r, 'fetch_locale', side_effect=[[row()], [bad]]):
                with self.assertRaises(ValueError):
                    r.generate(p)
            self.assertFalse(p.exists())


if __name__ == '__main__':
    unittest.main()
