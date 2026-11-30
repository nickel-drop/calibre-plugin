"""Settings, wording, and relays that moved."""
import os
import tempfile
import unittest

import load  # noqa: F401
from nickeldrop import client as c
from nickeldrop import settings as s
from nickeldrop import words as w
from nickeldrop.send import megabytes
from nickeldrop.store import Store

NOW, MIN, HOUR = 1_800_000_000_000, 60_000, 3_600_000


def session(n, name='', created=None, relay='https://a.example'):
    return c.Session(relay, str(n) * 32, str(n + 4) * 32, 'calibre', bytes(32), name, 'Kobo Clara Colour', created or n)


class Settings(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(s.formats({}), s.FORMATS)
        self.assertEqual(s.formats(s.DEFAULTS), s.FORMATS)
        self.assertTrue(s.kepub({}))
        self.assertFalse(s.kepub({'kepub': False}))

    def test_order_and_off(self):
        got = s.formats({'order': ['PDF', 'EPUB', 'NEW', 'PDF', 5], 'off': ['KEPUB', 'CBR', 'NEW']})
        self.assertEqual(got, ('PDF', 'EPUB', 'CBZ', 'MOBI', 'TXT', 'HTML', 'RTF'))

    def test_broken(self):
        for bad in ('PDF', 5, None, {}, [[]], [None]):
            self.assertEqual(s.formats({'order': bad, 'off': bad}), s.FORMATS)
        self.assertEqual(s.formats({'off': list(s.FORMATS)}), s.FORMATS)

    def test_default_kobo(self):
        a, b = session(1), session(2)
        self.assertIsNone(s.default_kobo({}, []))
        self.assertIs(s.default_kobo({}, [b, a]), a)
        self.assertIs(s.default_kobo({'default_kobo': b.device_id}, [b, a]), b)
        self.assertIs(s.default_kobo({'default_kobo': 'gone'}, [b, a]), a)


class Words(unittest.TestCase):
    def test_labels(self):
        got = w.labels([session(3), session(2, 'Clara'), session(1)])
        self.assertEqual(list(got.values()), ['your Kobo Clara Colour', 'Clara', 'your Kobo Clara Colour (2)'])
        odd = w.labels([session(1, 'A'), session(2, 'A'), session(3, 'A (2)')])
        self.assertEqual(len(set(odd.values())), 3)

    def test_plain(self):
        self.assertEqual(w.plain('<b>\n\n&'), '<p>&lt;b&gt;</p><p>&amp;</p>')

    def test_sizes(self):
        self.assertEqual([megabytes(n) for n in (0, 1, 50_000, 104_858, 3 << 20, 50 << 20)],
                         ['1 KB', '1 KB', '49 KB', '0.1 MB', '3.0 MB', '50 MB'])

    def test_times(self):
        self.assertEqual([w.ago(NOW - t, NOW) for t in (-MIN, 0, 5 * MIN, 5 * HOUR, 26 * HOUR, 72 * HOUR)],
                         ['just now', 'just now', '5 min ago', '5 h ago', 'yesterday', '3 days ago'])
        self.assertEqual([w.time_left(NOW + t, NOW) for t in (0, 5 * MIN, HOUR, 90 * MIN, 23 * HOUR)],
                         ['less than a minute left', '5 min left', '1 h left', '1 h 30 min left', '23 h left'])
        self.assertEqual([w.kept_for({'keep_hours': h}) for h in (24, 72, 36, None, 'x')],
                         ['24 hours', '3 days', '36 hours', '24 hours', '24 hours'])

    def test_status(self):
        def st(sending=False, **item):
            text, colour, _, removable = w.item_status(item, NOW, {}, sending)
            return text, colour, removable
        self.assertEqual(st(state='received', received=NOW), ('On your Kobo', 'ok', False))
        self.assertEqual(st(state='waiting', expires=NOW + 5 * HOUR), ('Waiting for Kobo, 5 h left', '', True))
        self.assertEqual(st(state='waiting', expires=NOW + 5 * MIN), ('Waiting for Kobo, 5 min left', 'warn', True))
        self.assertEqual(st(state='waiting', expires=NOW - 1), ('Ran out', 'bad', True))
        self.assertEqual(st(state='expired'), ('Ran out', 'bad', True))
        self.assertEqual(st(state='uploading'), ("Didn't finish", 'bad', True))
        self.assertEqual(st(state='uploading', sending=True), ('Uploading', '', False))
        self.assertEqual(st(state='waiting', expires='x'), ('Waiting for Kobo', '', True))
        self.assertEqual(st(), ("Didn't finish", 'bad', True))


class Site:
    """The website's relays.json."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def request(self, method, url, body=None, headers=None, timeout=None):
        self.asked += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return 200, answer


class Moves(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.store = Store(os.path.join(t.name, 's.json'))
        self.s = session(1)
        self.store.save(self.s)

    def test_followed_and_kept(self):
        site = Site({'moved': {'https://a.example': 'https://b.example'}})
        self.store.follow_moves(site, self.s)
        self.assertEqual(self.store.list()[0].relay, 'https://b.example')
        self.store.follow_moves(site, self.s)
        self.assertEqual((site.asked, self.s.relay), (1, 'https://b.example'))

    def test_asked_again_after_a_failure(self):
        site = Site(c.Unreachable('x'), {'moved': {}})
        for _ in range(3):
            self.store.follow_moves(site, self.s)
        self.assertEqual((site.asked, self.s.relay), (2, 'https://a.example'))

    def test_only_to_https(self):
        self.store.follow_moves(Site({'moved': {'https://a.example': 'http://b.example'}}), self.s)
        self.assertEqual(self.s.relay, 'https://a.example')

    def test_not_for_this_computer(self):
        site = Site()
        self.store.follow_moves(site, session(2, relay='http://127.0.0.1:1'))
        self.assertEqual(site.asked, 0)

    def test_update(self):
        self.store.save(session(2))
        self.s.device_name = 'Clara'
        self.store.update(self.s)
        self.assertEqual([x.device_name for x in self.store.list()], ['', 'Clara'])
        self.store.forget(self.s)
        self.store.update(self.s)  # stays forgotten
        self.assertEqual(len(self.store.list()), 1)


if __name__ == '__main__':
    unittest.main()
