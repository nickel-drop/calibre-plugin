"""
The client against the real relay code: starts `wrangler dev` on this computer with storage of its
own, plays the Kobo, and stops it again. Needs Node and relay/node_modules.

    python tests/relay_check.py [relay folder, default ../relay]
"""
import contextlib
import hashlib
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import unquote

import load
from nickeldrop import client as c
from nickeldrop import ed25519

failed = 0


def check(name, ok):
    global failed
    failed += not ok
    print('PASS' if ok else 'FAIL', name, flush=True)


def fails(kind, work, status=None):
    try:
        work()
    except kind as e:
        return status is None or e.status == status
    return False


class Kobo:
    """The e-reader's side: signs as "device"."""

    def __init__(self, relay, web):
        self.relay, self.web, self.seed = relay, web, ed25519.new_seed()
        made = self.plain('POST', '/d/new', {'model': 'Kobo Clara Colour'})
        self.id = made['device_id']
        key = c.b64u(ed25519.public_key(self.seed))
        self.plain('POST', f'/d/{self.id}/claim', {'setup_token': made['setup_token'], 'sign_pub': key, 'enc_pub': key})
        self.signer = c.Client(c.Session(relay, self.id, 'device', 'Kobo', self.seed), web)

    def plain(self, method, path, body):
        import json
        status, out = self.web.request(method, self.relay + path, json.dumps(body).encode(), {'Content-Type': 'application/json'})
        assert status == 200, (status, out)
        return out

    def code(self):
        return self.signer.call('POST', '/code')['code']

    def answer(self, session, allow):
        self.signer.call('POST', f'/sessions/{session}/approve', {'allow': allow})

    def list(self):
        return self.signer.call('POST', '/inbox/list', {})['items']

    def take(self, item):
        path, body = f'/d/{self.id}/inbox/take', b'{"id": %d}' % item
        req = urllib.request.Request(self.relay + path, data=body, method='POST', headers={
            'Authorization': c.authorization(self.signer.session, 'POST', path, body), 'User-Agent': c.USER_AGENT})
        with urllib.request.urlopen(req) as res:
            return unquote(res.headers['x-nd-filename']), res.read()


def run(relay):
    web = c.Http()
    info = c.relay_info(web, relay)
    check('relay info has its limits', info['limits']['max_file'] > 0)
    kobo = Kobo(relay, web)

    s = c.request_connection(web, [relay], kobo.code().lower(), 'calibre on Windows')
    cl = c.Client(s, web)
    check('pending until the Kobo allows it', cl.status()['state'] == 'pending')
    check('a pending session cannot send', fails(c.NotConnected, lambda: cl.sent()))
    asked = next(x for x in kobo.signer.call('GET', '/sessions')['sessions'] if x['id'] == s.session_id)
    check('the Kobo sees its name and kind', (asked['name'], asked['kind'], asked['state']) == ('calibre on Windows', 'desktop', 'pending'))
    threading.Timer(1, kobo.answer, (s.session_id, True)).start()
    c.wait_for_kobo(cl, wait=30)
    check('allowed on the Kobo', s.device_model == 'Kobo Clara Colour')
    cl = c.Client(c.Session.from_dict(s.to_dict()), web)
    check('a saved session still works', cl.status()['state'] == 'active')

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'book')
        name = '村上 - Łódź.kepub.epub'
        for size in (0, 1, c.MAX_PART, c.MAX_PART + 1, 3 * c.MAX_PART + 77):
            data = os.urandom(size)
            Path(path).write_bytes(data)
            item = cl.send_file(path, name)
            waiting = [x for x in kobo.list() if x['id'] == item]
            got_name, got = kobo.take(item)
            check(f'{size} bytes arrive as sent', len(waiting) == 1 and waiting[0]['from'] == 'calibre on Windows'
                  and got_name == name and hashlib.sha256(got).digest() == hashlib.sha256(data).digest())
            # The relay marks it taken just after the last byte went out.
            for _ in range(20):
                state = next(x['state'] for x in cl.sent() if x['id'] == item)
                if state == 'received':
                    break
                time.sleep(0.1)
            check('  and the sender sees that', state == 'received')

        stop = []
        Path(path).write_bytes(os.urandom(2 * c.MAX_PART))
        check('cancel', fails(c.Cancelled, lambda: cl.send_file(path, 'cancelled.epub', lambda *a: stop.append(1), lambda: bool(stop))))
        check('  leaves nothing on the relay', kobo.list() == [] and not any(x['name'] == 'cancelled.epub' for x in cl.sent()))

        item = cl.send_file(path, 'removed.epub')
        cl.remove(item)
        check('remove what was sent', kobo.list() == [])

        with open(path, 'wb') as f:
            f.truncate(info['limits']['max_file'] + 1)
        check('too big is refused (413)', fails(c.RelayError, lambda: cl.send_file(path, 'big.epub'), 413))
        Path(path).write_bytes(b'x')
        for n in range(info['limits']['max_items']):
            cl.send_file(path, f'{n}.epub')
        check('too many is refused (409)', fails(c.RelayError, lambda: cl.send_file(path, 'one more.epub'), 409))

    real = time.time
    time.time = lambda: real() - 3600
    try:
        check('a wrong clock is recognised', fails(c.WrongClock, cl.sent))
    finally:
        time.time = real

    refused = c.request_connection(web, [relay], kobo.code(), 'Refused')
    kobo.answer(refused.session_id, False)
    check('refused on the Kobo', fails(c.NotConnected, lambda: c.wait_for_kobo(c.Client(refused, web), wait=30)))
    check('a wrong code', fails(c.WrongCode, lambda: c.request_connection(web, [relay], 'AAAA-AAAA', 'x')))

    cl.disconnect()
    check('disconnected', fails(c.NotConnected, cl.sent))
    cl.disconnect()
    check('disconnecting twice is fine', True)


@contextlib.contextmanager
def local_relay(folder):
    """`wrangler dev` with storage of its own; gives its address."""
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as storage, open(Path(storage) / 'log.txt', 'w+b') as log:
        wrangler = folder / 'node_modules' / 'wrangler' / 'bin' / 'wrangler.js'
        p = subprocess.Popen(['node', str(wrangler), 'dev', '--ip', '127.0.0.1', '--port', str(port),
                              '--persist-to', os.path.join(storage, 'state'), '--show-interactive-dev-session=false'],
                             cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        try:
            relay = f'http://127.0.0.1:{port}'
            for _ in range(90):
                if p.poll() is not None:
                    break
                try:
                    c.relay_info(c.Http(), relay)
                    break
                except c.NickelDropError:
                    time.sleep(1)
            else:
                p.terminate()
                p.wait()
            if p.poll() is not None:
                log.seek(0)
                sys.exit('wrangler did not start:\n' + log.read().decode('utf-8', 'replace'))
            yield relay
        finally:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True)
            else:
                os.killpg(p.pid, 15)
            p.wait()


def main():
    with local_relay(Path(sys.argv[1] if len(sys.argv) > 1 else load.ROOT.parent / 'relay').resolve()) as relay:
        run(relay)
    print('All passed' if not failed else f'{failed} failed')
    sys.exit(bool(failed))


if __name__ == '__main__':
    main()
