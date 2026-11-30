"""The client against a fake relay on this computer. Run: python -m unittest discover -s tests"""
import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import load  # noqa: F401
from nickeldrop import client as c
from nickeldrop import ed25519

MB = 1024 * 1024
DEVICE, SESSION = 'a' * 32, 'b' * 32
SEED = bytes(range(32))


class FakeRelay:
    """Answers with handler(method, path, body) -> (status, object or bytes), or None to drop the connection."""

    def __init__(self, handler):
        self.requests = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def any(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                fake.requests.append((self.command, self.path, body, dict(self.headers)))
                out = handler(self.command, self.path, body)
                if out is None:
                    self.close_connection = True
                    return
                status, data, *more = out
                data = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for k, v in (more[0] if more else {}).items():
                    self.send_header(k, v)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = any

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def calls(self):
        return [f'{m} {p.replace("/d/" + DEVICE, "")}' for m, p, _, _ in self.requests]


class Inbox:
    """The relay's inbox, with failures to inject: {"METHOD /path": [answers before the real one]}"""

    def __init__(self, fail=None):
        self.fail, self.parts, self.size, self.complete, self.removed = fail or {}, {}, None, False, False

    def __call__(self, method, path, body):
        key = f'{method} {path.replace("/d/" + DEVICE, "")}'
        if self.fail.get(key):
            answer = self.fail[key].pop(0)
            if answer != 'late':  # 'late': it works, but its answer is lost
                return answer
            self.real(key, body)
            return None
        return self.real(key, body)

    def real(self, key, body):
        if key == 'POST /inbox/new':
            self.size = json.loads(body)['size']
            return 200, {'id': 7, 'part_size': MB}
        if key.startswith('PUT /inbox/7/part/'):
            self.parts[int(key.rsplit('/', 1)[1])] = body
            return 200, {'ok': True}
        if key == 'POST /inbox/7/done':
            self.complete = True
            return 200, {'ok': True}
        if key == 'GET /inbox/sent':
            return 200, {'items': [{'id': 7, 'state': 'waiting' if self.complete else 'uploading'}]}
        if key == 'DELETE /inbox/7':
            self.removed = True
            return 200, {'ok': True}
        return 404, {'error': 'Not found'}

    def data(self):
        return b''.join(self.parts[n] for n in sorted(self.parts))


class Base(unittest.TestCase):
    def relay(self, handler):
        r = FakeRelay(handler)
        self.addCleanup(r.close)
        return r

    def client(self, handler):
        self.fake = self.relay(handler)
        self.session = c.Session(self.fake.url, DEVICE, SESSION, 'calibre', SEED)
        self.slept = []
        return c.Client(self.session, c.Http(), sleep=self.slept.append)

    def file(self, data):
        fd, path = tempfile.mkstemp()
        self.addCleanup(os.remove, path)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        return path


class Addresses(unittest.TestCase):
    def test_good(self):
        for given, want in {
            'relay.example.com': 'https://relay.example.com',
            ' https://Relay.Example.com/ ': 'https://relay.example.com',
            'https://relay.example.com:443': 'https://relay.example.com',
            'https://relay.example.com:8443': 'https://relay.example.com:8443',
            'http://localhost:8787': 'http://localhost:8787',
            'http://127.0.0.1:80/': 'http://127.0.0.1',
            'http://[::1]:8787': 'http://[::1]:8787',
            'https://bücher.example': 'https://xn--bcher-kva.example',
        }.items():
            self.assertEqual(c.relay_origin(given), want, given)

    def test_bad(self):
        for given in ('', None, 'http://relay.example.com', 'ftp://relay.example.com', 'https://relay.example.com/x',
                      'https://relay.example.com?x=1', 'https://relay.example.com#x', 'https://me:pw@relay.example.com',
                      'https://a b.example', 'https://relay.example.com:99999', 'https://evil.example\\@good.example',
                      'https://', 'http://localhost.evil.example', 'http://[::2]', 'https://-a.example', 'https://[x'):
            self.assertIsNone(c.relay_origin(given), given)

    def test_relays_json(self):
        self.assertEqual(c.official_relays({'official': {'url': 'https://a.example', 'urls': ['https://b.example', 'http://no.example', 'https://b.example/']}}), ['https://b.example'])
        self.assertEqual(c.official_relays({'official': {'url': 'https://a.example'}}), ['https://a.example'])
        for broken in ({}, None, [], {'official': 1}, {'official': {'urls': [1, None]}}):
            self.assertEqual(c.official_relays(broken), c.OFFICIAL)
        self.assertEqual(c.moved_relay({'moved': {'https://a.example': 'https://b.example'}}, 'https://a.example'), 'https://b.example')
        for broken in ({}, {'moved': []}, {'moved': {'https://a.example': 'http://b.example'}}):
            self.assertEqual(c.moved_relay(broken, 'https://a.example'), 'https://a.example')


class Sessions(unittest.TestCase):
    def test_round_trip(self):
        s = c.Session('https://a.example', DEVICE, SESSION, 'calibre', SEED, 'Mine', 'Kobo Clara', 5.0)
        self.assertEqual(c.Session.from_dict(json.loads(json.dumps(s.to_dict()))), s)

    def test_key_not_shown(self):
        s = c.Session('https://a.example', DEVICE, SESSION, 'calibre', SEED)
        self.assertNotIn('seed', repr(s))

    def test_broken(self):
        good = c.Session('https://a.example', DEVICE, SESSION, 'calibre', SEED).to_dict()
        for change in ({'relay': 'http://a.example'}, {'device_id': '../x'}, {'session_id': None}, {'seed': 'AAAA'}, {'seed': 4}):
            with self.assertRaises(ValueError):
                c.Session.from_dict({**good, **change})
        with self.assertRaises(ValueError):
            c.Session.from_dict('x')


class Signing(Base):
    def test_signed_text(self):
        s = c.Session('https://a.example', DEVICE, SESSION, 'calibre', SEED)
        body = b'{"a": 1}'
        got = c.authorization(s, 'POST', '/d/x/inbox/new', body, seconds=1234567890, nonce='N' * 24)
        want = ed25519.py_sign(SEED, b'ND1\nPOST\n/d/x/inbox/new\n1234567890\n' + b'N' * 24 + b'\n' + hashlib.sha256(body).hexdigest().encode())
        head, sig = got.rsplit('.', 1)
        self.assertEqual(head, f'ND1 {SESSION}.1234567890.' + 'N' * 24)
        self.assertEqual(base64.urlsafe_b64decode(sig + '=='), want)
        # The form the relay checks for (AUTH_RE in relay/src/device.js).
        self.assertRegex(c.authorization(s, 'GET', '/', b''), r'^ND1 [0-9a-f]{32}\.\d{9,11}\.[A-Za-z0-9_-]{16,64}\.[A-Za-z0-9_-]{86}$')

    def test_headers(self):
        cl = self.client(lambda m, p, b: (200, {}))
        cl.call('GET', '/session')
        cl.call('PUT', '/x', b'bytes')
        cl.call('POST', '/x', {'a': 1})
        h = [r[3] for r in self.fake.requests]
        self.assertTrue(all(x['User-Agent'] == c.USER_AGENT for x in h))
        self.assertEqual([x.get('Content-Type') for x in h], [None, 'application/octet-stream', 'application/json'])


class Sending(Base):
    def test_sizes(self):
        for size, parts in ((0, 0), (1, 1), (MB, 1), (MB + 1, 2), (2 * MB, 2), (2 * MB + 5, 3)):
            inbox, seen = Inbox(), []
            data = os.urandom(size)
            self.assertEqual(self.client(inbox).send_file(self.file(data), 'A.epub', lambda *a: seen.append(a)), 7)
            self.assertEqual((inbox.data(), len(inbox.parts), inbox.size, inbox.complete, inbox.removed), (data, parts, size, True, False))
            self.assertEqual(seen[-1:], [(size, size)] if size else [])

    def test_part_retried_with_a_new_signature(self):
        inbox = Inbox({'PUT /inbox/7/part/0': [None, (503, b'<html>')]})
        self.client(inbox).send_file(self.file(b'x' * 10), 'A.epub')
        puts = [r[3]['Authorization'] for r in self.fake.requests if r[0] == 'PUT']
        self.assertEqual((len(puts), len(set(puts)), inbox.complete), (3, 3, True))
        self.assertEqual(len(self.slept), sum(c.RETRY_WAITS))

    def test_part_gives_up_and_cleans_up(self):
        inbox = Inbox({'PUT /inbox/7/part/0': [(500, {'error': 'x'})] * 9})
        with self.assertRaises(c.RelayError):
            self.client(inbox).send_file(self.file(b'x'), 'A.epub')
        self.assertTrue(inbox.removed)
        self.assertEqual(sum(r[0] == 'PUT' for r in self.fake.requests), c.TRIES)

    def test_4xx_not_retried(self):
        inbox = Inbox({'PUT /inbox/7/part/0': [(400, {'error': 'Bad part'})]})
        with self.assertRaisesRegex(c.RelayError, 'Bad part'):
            self.client(inbox).send_file(self.file(b'x'), 'A.epub')
        self.assertTrue(inbox.removed)

    def test_new_not_retried(self):
        with self.assertRaises(c.Unreachable):
            self.client(Inbox({'POST /inbox/new': ['late']})).send_file(self.file(b'x'), 'A.epub')
        self.assertEqual(self.fake.calls(), ['POST /inbox/new'])

    def test_full_relay(self):
        for status in (409, 413):
            with self.assertRaisesRegex(c.RelayError, 'no room') as e:
                self.client(Inbox({'POST /inbox/new': [(status, {'error': 'no room'})]})).send_file(self.file(b'x'), 'A.epub')
            self.assertEqual(e.exception.status, status)

    def test_done_answer_lost(self):
        inbox = Inbox({'POST /inbox/7/done': ['late'] * 3})
        self.assertEqual(self.client(inbox).send_file(self.file(b'x'), 'A.epub'), 7)
        self.assertFalse(inbox.removed)
        self.assertEqual(self.fake.calls()[-1], 'GET /inbox/sent')

    def test_done_really_fails(self):
        inbox = Inbox({'POST /inbox/7/done': [None] * 3})
        with self.assertRaises(c.Unreachable):
            self.client(inbox).send_file(self.file(b'x'), 'A.epub')
        self.assertTrue(inbox.removed)

    def test_cancel(self):
        inbox, stop = Inbox(), []
        with self.assertRaises(c.Cancelled):
            self.client(inbox).send_file(self.file(b'x' * (2 * MB)), 'A.epub', lambda *a: stop.append(1), lambda: bool(stop))
        self.assertEqual((len(inbox.parts), inbox.complete, inbox.removed), (1, False, True))

    def test_cancel_after_the_last_part(self):
        inbox, stop = Inbox(), []
        with self.assertRaises(c.Cancelled):
            self.client(inbox).send_file(self.file(b'x'), 'A.epub', lambda *a: stop.append(1), lambda: bool(stop))
        self.assertEqual((inbox.complete, inbox.removed), (False, True))

    def test_cancel_before_starting(self):
        with self.assertRaises(c.Cancelled):
            self.client(Inbox()).send_file(self.file(b'x'), 'A.epub', stop=lambda: True)
        self.assertEqual(self.fake.requests, [])

    def test_progress_failing_cleans_up(self):
        inbox = Inbox()
        with self.assertRaises(ZeroDivisionError):
            self.client(inbox).send_file(self.file(b'x'), 'A.epub', lambda *a: 1 / 0)
        self.assertTrue(inbox.removed)

    def test_bad_part_size(self):
        for size in (0, -1, 'x', 5 * MB, None, True and 1.5):
            inbox = Inbox({'POST /inbox/new': [(200, {'id': 7, 'part_size': size})]})
            with self.assertRaises(c.Unreachable):
                self.client(inbox).send_file(self.file(b'x'), 'A.epub')
            self.assertTrue(inbox.removed)

    def test_names(self):
        cl = self.client(Inbox())
        cl.send_file(self.file(b'x'), '村上 - Łódź.kepub.epub')
        self.assertEqual(json.loads(self.fake.requests[0][2])['name'], '村上 - Łódź.kepub.epub')


class Answers(Base):
    def error(self, *answer):
        cl = self.client(lambda m, p, b: answer[0] if answer[0] is None else answer)
        with self.assertRaises(c.NickelDropError) as e:
            cl.call('GET', '/session')
        return e.exception

    def test_errors(self):
        self.assertIsInstance(self.error(401, {'error': 'clock', 'clock': True}), c.WrongClock)
        self.assertIsInstance(self.error(401, {'error': 'unauthorised'}), c.NotConnected)
        self.assertIsInstance(self.error(403, b'error code: 1010'), c.Unreachable)
        self.assertIsInstance(self.error(200, b'<html>sign in to the Wi-Fi'), c.Unreachable)
        self.assertIsInstance(self.error(200, b'[1]'), c.Unreachable)
        self.assertIsInstance(self.error(None), c.Unreachable)
        self.assertEqual(str(self.error(409, {'error': 'full'})), 'full')

    def test_not_redirected(self):
        other = self.relay(lambda m, p, b: (200, {}))
        for status in (301, 302, 303, 307, 308):
            self.assertIsInstance(self.error(status, b'', {'Location': other.url + '/x'}), c.Unreachable)
        self.assertEqual(other.requests, [])

    def test_nobody_there(self):
        r = FakeRelay(lambda m, p, b: (200, {}))
        r.close()
        with self.assertRaises(c.Unreachable):
            c.Http().request('GET', r.url + '/d/info')

    def test_status_keeps_the_name(self):
        cl = self.client(lambda m, p, b: (200, {'state': 'active', 'device_name': 'Mine', 'device_model': 'Kobo Clara'}))
        cl.status()
        self.assertEqual((self.session.title, self.session.device_model), ('Mine', 'Kobo Clara'))

    def test_disconnect(self):
        for status in (200, 401, 404):
            self.client(lambda m, p, b, s=status: (s, {})).disconnect()
        with self.assertRaises(c.RelayError):
            self.client(lambda m, p, b: (500, {})).disconnect()

    def test_info(self):
        good = {'app': 'nickeldrop-relay', 'api': 1}
        for answer, fails in ((good, False), ({**good, 'api': 2}, True), ({'app': 'x'}, True)):
            r = self.relay(lambda m, p, b, a=answer: (200, a))
            if fails:
                with self.assertRaises(c.NickelDropError):
                    c.relay_info(c.Http(), r.url)
            else:
                self.assertEqual(c.relay_info(c.Http(), r.url), good)

    def test_relays_unavailable(self):
        r = self.relay(lambda m, p, b: (404, b'no'))
        self.assertEqual(c.fetch_relays(c.Http(), r.url), {})


class Connecting(Base):
    OK = (200, {'device_id': DEVICE, 'session_id': SESSION, 'state': 'pending'})

    def ask(self, *answers, code='k7qm-2xpa'):
        self.fakes = [self.relay(lambda m, p, b, a=a: a) for a in answers]
        return c.request_connection(c.Http(), [f.url for f in self.fakes], code, 'calibre on Windows')

    def test_second_relay(self):
        s = self.ask((404, {'error': 'no'}), self.OK)
        self.assertEqual((s.relay, s.device_id, s.session_id), (self.fakes[1].url, DEVICE, SESSION))
        sent = json.loads(self.fakes[1].requests[0][2])
        self.assertEqual(sent, {'code': 'K7QM2XPA', 'pub': c.b64u(ed25519.py_public_key(s.seed)), 'name': 'calibre on Windows', 'kind': 'desktop'})

    def test_first_relay_only(self):
        self.ask(self.OK, self.OK)
        self.assertEqual(self.fakes[1].requests, [])

    def test_failures(self):
        with self.assertRaises(c.WrongCode):
            self.ask((404, {}), (404, {}))
        with self.assertRaisesRegex(c.RelayError, 'slow down'):
            self.ask((429, {'error': 'slow down'}), (404, {}))
        with self.assertRaises(c.Unreachable):
            self.ask((404, {}), None)
        with self.assertRaisesRegex(c.RelayError, 'waiting'):
            self.ask((409, {'error': 'waiting'}), self.OK)
        with self.assertRaises(c.Unreachable):
            self.ask((200, {'device_id': '../../x', 'session_id': SESSION}))
        with self.assertRaises(c.NickelDropError):
            self.ask()

    def test_short_code_not_sent(self):
        with self.assertRaises(c.WrongCode):
            self.ask(self.OK, code='K7QM')
        self.assertEqual(self.fakes[0].requests, [])

    def wait(self, answers, **kw):
        left = list(answers)
        return c.wait_for_kobo(self.client(lambda m, p, b: left.pop(0)), **kw)

    def test_wait(self):
        self.wait([(200, {'state': 'pending'}), None, (502, b'x'), (500, {}), (200, {'state': 'active'})])
        self.assertEqual(len(self.slept), 4 * c.POLL_SECONDS)

    def test_wait_refused(self):
        for status in (401, 404):
            with self.assertRaisesRegex(c.NotConnected, 'refused'):
                self.wait([(status, {})])
        with self.assertRaises(c.WrongClock):
            self.wait([(401, {'clock': True})])
        with self.assertRaises(c.RelayError):
            self.wait([(429, {})])

    def test_wait_ends(self):
        times = iter([0, 1, 700])
        with self.assertRaisesRegex(c.NickelDropError, 'in time'):
            self.wait([(200, {'state': 'pending'})], clock=lambda: next(times))
        with self.assertRaises(c.Cancelled):
            self.wait([], stop=lambda: True)


if __name__ == '__main__':
    unittest.main()
