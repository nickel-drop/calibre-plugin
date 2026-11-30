import json
import os
import queue
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import load
from nickeldrop import client as c
from nickeldrop.send import Book, Prepared, Result, file_name, send_books, summary
from nickeldrop.store import Store


class Log:
    def __call__(self, *a):
        pass

    exception = __call__


class FakeClient:
    def __init__(self, *outcomes, limits=None, waiting=()):
        self.outcomes, self.sent_files, self.the_limits, self.waiting = list(outcomes), [], limits or {}, list(waiting)

    def status(self):
        pass

    def limits(self):
        if isinstance(self.the_limits, Exception):
            raise self.the_limits
        return self.the_limits

    def sent(self):
        return self.waiting

    def send_file(self, path, name, progress, stop):
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome:
            raise outcome
        progress(1, 2)
        self.sent_files.append((name, Path(path).read_bytes()))


def books(n, size=1):
    return [Book(i, f'T{i}', 'A', 'EPUB', size) for i in range(n)]


def item(name, size, state='waiting'):
    return {'name': name, 'size': size, 'state': state}


def make(book, folder, log, ext='epub', note=''):
    path = os.path.join(folder, 'f')
    Path(path).write_bytes(b'%d' % book.id)
    return Prepared(path, ext, note)


class Sending(unittest.TestCase):
    def run_it(self, client, bs, prepare=make, abort=None, **kw):
        self.notes = queue.Queue()
        return send_books(client, bs, prepare, abort=abort or threading.Event(), notifications=self.notes, log=Log(), **kw)

    def test_all(self):
        cl = FakeClient()
        r = self.run_it(cl, books(2))
        self.assertEqual((r.sent, r.failed, r.cancelled), (['T0', 'T1'], [], False))
        self.assertEqual(cl.sent_files, [('T0 - A.epub', b'0'), ('T1 - A.epub', b'1')])
        self.assertEqual([f for f, _ in self.notes.queue], [0, 0.25, 0.5, 0.75])

    def test_goes_on(self):
        for e in (c.RelayError('too big', 413), c.NickelDropError('x')):
            r = self.run_it(FakeClient(e), books(2))
            self.assertEqual((r.sent, r.failed), (['T1'], [('T0', str(e))]))

    def test_stops(self):
        for e in (c.Unreachable('x'), c.NotConnected('x', 401), c.WrongClock('x', 401), c.RelayError('full', 409)):
            r = self.run_it(FakeClient(None, e), books(4))
            self.assertEqual((r.sent, [t for t, _ in r.failed]), (['T0'], ['T1', 'T2', 'T3']))
            self.assertEqual(r.disconnected, isinstance(e, c.NotConnected))
            again = isinstance(e, (c.Unreachable, c.WrongClock))
            self.assertEqual([b.title for b in r.retry], ['T1', 'T2', 'T3'] if again else [])

    def test_no_limits_to_be_had(self):
        for e in (c.Unreachable('x'), c.RelayError('x', 500), c.NotConnected('x', 401)):
            cl = FakeClient(limits=e)
            r = self.run_it(cl, books(3))
            self.assertEqual((cl.sent_files, [t for t, _ in r.failed], r.disconnected),
                             ([], ['T0', 'T1', 'T2'], isinstance(e, c.NotConnected)))

    def test_prepare_fails(self):
        def prepare(b, folder, log):
            if b.id == 0:
                raise OSError('gone')
            return make(b, folder, log)
        r = self.run_it(FakeClient(), books(2), prepare)
        self.assertEqual((r.sent, r.failed[0][0]), (['T1'], 'T0'))

    def test_no_format(self):
        cl = FakeClient()
        r = self.run_it(cl, [Book(1, 'T', 'A')])
        self.assertEqual((cl.sent_files, r.failed), ([], [('T', 'It has no file the Kobo can read.')]))

    def test_cancel(self):
        abort = threading.Event()
        abort.set()
        self.assertTrue(self.run_it(FakeClient(), books(1), abort=abort).cancelled)
        r = self.run_it(FakeClient(None, c.Cancelled()), books(3))
        self.assertEqual((r.sent, r.failed, r.cancelled), (['T0'], [], True))

    def test_files_removed(self):
        folders = []

        def prepare(b, folder, log):
            folders.append(folder)
            self.assertEqual(os.listdir(os.path.dirname(folder)), [str(b.id)])  # only this one's
            return make(b, folder, log)
        self.run_it(FakeClient(c.NickelDropError('x')), books(2), prepare)
        self.assertEqual(len(folders), 2)
        self.assertFalse(any(os.path.exists(os.path.dirname(f)) for f in folders))

    def test_notes(self):
        r = self.run_it(FakeClient(), books(1), lambda *a: make(*a, note='As EPUB.'))
        self.assertEqual(r.notes, [('T0', 'As EPUB.')])

    def test_too_big(self):
        made = []
        bs = [Book(0, 'Big', 'A', 'EPUB', 11), Book(1, 'Small', 'A', 'EPUB', 1)]
        r = self.run_it(FakeClient(limits={'max_file': 10}), bs, lambda b, *a: (made.append(b.id), make(b, *a))[1])
        self.assertEqual((r.sent, [t for t, _ in r.failed], made), (['Small'], ['Big'], [1]))

    def test_too_big_once_made(self):
        def prepare(b, folder, log):
            p = make(b, folder, log)
            Path(p.path).write_bytes(b'x' * 11)
            return p
        cl = FakeClient(limits={'max_file': 10})
        r = self.run_it(cl, books(1), prepare)
        self.assertTrue('too big' in r.failed[0][1] and not cl.sent_files)

    def test_room(self):
        # Taken and expired things don't count; unfinished uploads do.
        waiting = [item('a', 5), item('b', 5, 'uploading'), item('c', 5, 'received'), item('d', 5, 'expired')]
        r = self.run_it(FakeClient(limits={'max_items': 4}, waiting=waiting), books(3))
        self.assertEqual((r.sent, [t for t, _ in r.failed]), (['T0', 'T1'], ['T2']))
        r = self.run_it(FakeClient(limits={'max_total': 12}, waiting=waiting), books(3))
        self.assertEqual((r.sent, [t for t, _ in r.failed]), (['T0', 'T1'], ['T2']))
        # A smaller one still fits after one that doesn't.
        bs = [Book(0, 'Big', 'A', 'EPUB', 9), Book(1, 'Small', 'A', 'EPUB', 1)]
        self.assertEqual(self.run_it(FakeClient(limits={'max_total': 12}, waiting=waiting), bs).sent, ['Small'])

    def test_odd_limits(self):
        r = self.run_it(FakeClient(limits={'max_file': 'x', 'max_total': None, 'max_items': 0}, waiting=[{}, item('a', 'x')]), books(2))
        self.assertEqual(r.sent, ['T0', 'T1'])

    def test_waiting_already(self):
        waiting = [item('T0 - A.epub', 1), item('T1 - A.epub', 99), item('T2 - A.epub', 1, 'received')]
        r = self.run_it(FakeClient(waiting=waiting), books(3))
        self.assertEqual(([b.title for b in r.already], r.sent), (['T0'], ['T1', 'T2']))
        self.assertEqual(self.run_it(FakeClient(waiting=waiting), books(3), again=True).sent, ['T0', 'T1', 'T2'])


class Names(unittest.TestCase):
    def test_names(self):
        for title, author, want in (
            ('A', 'B', 'A - B.epub'), ('A/B: C?', 'D', 'A_B_ C_ - D.epub'), ('A', '', 'A.epub'), ('', '', 'Book.epub'),
            ('..', '', 'Book.epub'), ('村上', 'Łódź', '村上 - Łódź.epub'), ('a\nb', '', 'a_b.epub'),
        ):
            self.assertEqual(file_name(Book(1, title, author), 'epub'), want)

    def test_long(self):
        name = file_name(Book(1, 'x' * 400, 'y'), 'kepub.epub')
        self.assertTrue(len(name) == 120 and name.endswith('x.kepub.epub'))

    def test_summary(self):
        self.assertEqual(summary(Result(['T']), 'K'), 'Sent “T” to K. It collects it when its Wi-Fi is on.')
        self.assertEqual(summary(Result(['T', 'U']), 'K'), 'Sent 2 books to K. It collects them when its Wi-Fi is on.')
        self.assertEqual(summary(Result([], [('T', 'x')]), 'K'), 'Nothing was sent')
        self.assertEqual(summary(Result(already=[1]), 'K'), 'Nothing new was sent')
        self.assertTrue(summary(Result(['T'], notes=[('T', 'As EPUB.')]), 'K').endswith('is on. As EPUB.'))
        self.assertTrue(summary(Result(['T', 'U'], notes=[('U', 'As EPUB.')]), 'K').endswith('“U”: As EPUB.'))

    def test_versions_agree(self):
        text = (load.ROOT / 'plugin' / '__init__.py').read_text('utf-8')
        self.assertEqual('.'.join(re.search(r'version = \((.+?)\)', text)[1].split(', ')), c.VERSION)


class Stored(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = os.path.join(t.name, 'plugins', 's.json')
        self.store = Store(self.path)

    def session(self, n, device=None, created=0):
        return c.Session('https://a.example', str(device or n) * 32, str(n) * 32, 'calibre', bytes(32), created=created or n)

    def test_save_and_forget(self):
        self.assertEqual(self.store.list(), [])
        for n in (1, 2, 3):
            self.store.save(self.session(n))
        self.assertEqual([s.session_id[0] for s in Store(self.path).list()], ['3', '2', '1'])
        self.store.save(self.session(4, device=2))  # connected again
        self.assertEqual([s.session_id[0] for s in self.store.list()], ['4', '3', '1'])
        self.store.forget(self.session(3))
        self.store.forget(self.session(3))
        self.assertEqual([s.session_id[0] for s in self.store.list()], ['4', '1'])
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['s.json'])

    def test_forgetting_an_old_session_keeps_the_new_one(self):
        self.store.save(self.session(4, device=2))
        self.store.forget(self.session(2))
        self.assertEqual(len(self.store.list()), 1)

    def test_broken_file_kept_aside(self):
        os.makedirs(os.path.dirname(self.path))
        for text in ('{', '[]', '{"sessions": 1}'):
            Path(self.path).write_text(text)
            self.assertEqual(self.store.list(), [])
            self.assertEqual(Path(self.path + '.broken').read_text(), text)

    def test_unknown_entries_kept(self):
        os.makedirs(os.path.dirname(self.path))
        Path(self.path).write_text('{"sessions": [{"new": "kind"}, 5]}')
        self.store.save(self.session(1))
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(len(json.loads(Path(self.path).read_text())['sessions']), 3)

    @unittest.skipIf(sys.platform == 'win32', 'no file modes on Windows')
    def test_private(self):
        self.store.save(self.session(1))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()
