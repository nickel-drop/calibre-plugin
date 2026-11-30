"""NickelDrop relay calls, as one sender ("session"). No Qt and no calibre in here.

Requests are signed with the session's key: Authorization: ND1 <session>.<seconds>.<nonce>.<signature>,
over method, path, time, nonce and the body's SHA-256 (docs/nickeldrop-design.md, "Signed requests").
"""
import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from . import ed25519

VERSION = '0.1.0'
# Cloudflare answers Python's own User-Agent with 403 (error 1010).
USER_AGENT = f'NickelDrop-calibre/{VERSION}'

SITE = 'https://nickel-drop.github.io'
# Used when the site's relays.json can't be had.
OFFICIAL = ['https://nickeldrop-relay.blobcat.workers.dev', 'https://relay.mafurufa.workers.dev']

TIMEOUT = 60
LIST_TIMEOUT = 10  # for the site's list of relays, which isn't needed to send
MAX_ANSWER = 4 * 1024 * 1024
MAX_PART = 1024 * 1024  # the relay takes no bigger parts
TRIES = 3
RETRY_WAITS = (1, 4)
WAIT_SECONDS = 10 * 60  # the relay drops a request the Kobo hasn't answered after this
POLL_SECONDS = 3

_ID = re.compile(r'[0-9a-f]{32}')
_HOST = re.compile(r'[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?(\.[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?)*\.?')


# ------------------------------------------------------------------ what can go wrong

class NickelDropError(Exception):
    """Its text can be shown to the person."""


class Unreachable(NickelDropError):
    """No usable answer from the relay: the network, or something in between."""


class RelayError(NickelDropError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class WrongClock(RelayError):
    """This computer's clock is off by more than five minutes."""


class NotConnected(RelayError):
    """The Kobo no longer accepts this session (or refused it)."""


class WrongCode(NickelDropError):
    pass


class Cancelled(NickelDropError):
    def __init__(self):
        super().__init__('Cancelled')


# ------------------------------------------------------------------ relay addresses

def relay_origin(text):
    """'https://host[:port]', or None: https only (http on this computer, for testing), no path."""
    t = str(text or '').strip()
    if not re.match(r'[a-z][a-z0-9+.-]*://', t, re.I):
        t = 'https://' + t
    if re.search(r'[\s\\?#@%]', t):
        return None
    try:
        u = urlsplit(t)
        host, port = u.hostname, u.port
    except ValueError:
        return None
    if not host or u.path not in ('', '/'):
        return None
    if ':' in host:
        if host != '::1':
            return None
        host = '[::1]'
    else:
        if not host.isascii():
            try:
                host = host.encode('idna').decode('ascii').lower()
            except UnicodeError:
                return None
        if not _HOST.fullmatch(host):
            return None
    local = host in ('localhost', '127.0.0.1', '[::1]')
    if u.scheme != 'https' and not (u.scheme == 'http' and local):
        return None
    default = 443 if u.scheme == 'https' else 80
    return f'{u.scheme}://{host}' + (f':{port}' if port is not None and port != default else '')


def host_of(url):
    return urlsplit(url).netloc


def official_relays(relays):
    """The official relays in a relays.json (older ones had a single url)."""
    o = relays.get('official') if isinstance(relays, dict) else None
    o = o if isinstance(o, dict) else {}
    urls = o.get('urls') if isinstance(o.get('urls'), list) else [o.get('url')]
    found = [relay_origin(u) for u in urls if isinstance(u, str) and u]
    return list(dict.fromkeys(r for r in found if r)) or list(OFFICIAL)


def moved_relay(relays, relay):
    """Where a relay moved to (it keeps its data), else the relay itself."""
    moved = relays.get('moved') if isinstance(relays, dict) else None
    to = moved.get(relay) if isinstance(moved, dict) else None
    return (relay_origin(to) if isinstance(to, str) and to else None) or relay


# ------------------------------------------------------------------ requests

class _NoRedirects(urllib.request.HTTPRedirectHandler):
    # The relay never redirects these calls, and a signed request must not go elsewhere.
    def redirect_request(self, *args, **kwargs):
        return None


def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


class Http:
    """Sends requests. Follows the system's proxy settings; always checks certificates."""

    def __init__(self, ssl_context=None):
        context = ssl_context or ssl.create_default_context()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context), _NoRedirects())

    def request(self, method, url, body=None, headers=None, timeout=TIMEOUT):
        """(status, the answer's JSON object, or None if it isn't one)"""
        h = {'User-Agent': USER_AGENT, 'Accept': 'application/json', **(headers or {})}
        if body is not None:
            h.setdefault('Content-Type', 'application/octet-stream')
        req = urllib.request.Request(url, data=body, method=method, headers=h)
        try:
            try:
                with self.opener.open(req, timeout=timeout) as res:
                    status, data = res.status, res.read(MAX_ANSWER + 1)
            except urllib.error.HTTPError as e:
                with e:
                    status, data = e.code, e.read(MAX_ANSWER + 1)
        except (OSError, http.client.HTTPException) as e:
            why = str(getattr(e, 'reason', '') or e) or type(e).__name__
            raise Unreachable(f"Couldn't reach {host_of(url)}. Check the internet connection. ({why})") from e
        if len(data) > MAX_ANSWER:
            return status, None
        try:
            out = json.loads(data)
        except (ValueError, RecursionError):
            return status, None
        return status, out if isinstance(out, dict) else None


def _answer(relay, status, out):
    """The answer's JSON, or the error it means."""
    if out is None:
        raise Unreachable(f"{host_of(relay)} didn't answer as a NickelDrop relay ({status}).")
    if 200 <= status < 300:
        return out
    message = str(out.get('error') or f'The relay answered {status}.')
    if status == 401 and out.get('clock'):
        raise WrongClock(message, status)
    if status == 401:
        raise NotConnected("The Kobo doesn't accept calibre anymore. It was removed on the Kobo, "
                           'or the Kobo was set up again.', status)
    raise RelayError(message, status)


def _bad_answer(relay):
    return Unreachable(f"{host_of(relay)} gave an answer this plugin doesn't understand.")


def fetch_relays(web, site=SITE):
    """The site's relays.json; {} if it can't be had (official_relays then uses the built-in list)."""
    try:
        status, out = web.request('GET', site + '/relays.json', timeout=LIST_TIMEOUT)
    except Unreachable:
        return {}
    return out if status == 200 and out else {}


def relay_info(web, relay):
    """GET /d/info: name, limits and so on."""
    out = _answer(relay, *web.request('GET', relay + '/d/info'))
    if out.get('app') != 'nickeldrop-relay':
        raise Unreachable(f"{host_of(relay)} didn't answer as a NickelDrop relay.")
    if out.get('api') != 1:
        raise NickelDropError(f"{host_of(relay)} runs a version of NickelDrop this plugin doesn't know.")
    return out


# ------------------------------------------------------------------ a connected Kobo

@dataclass
class Session:
    relay: str
    device_id: str
    session_id: str
    name: str                           # what the Kobo calls this sender
    seed: bytes = field(repr=False)     # the private key
    device_name: str = ''
    device_model: str = ''
    created: float = 0

    def to_dict(self):
        return {**asdict(self), 'seed': b64u(self.seed)}

    @classmethod
    def from_dict(cls, d):
        """ValueError if it isn't a usable session."""
        try:
            s = cls(relay_origin(d['relay']), d['device_id'], d['session_id'], str(d['name']),
                    base64.urlsafe_b64decode(d['seed'] + '=='), str(d.get('device_name') or ''),
                    str(d.get('device_model') or ''), float(d.get('created') or 0))
            good = s.relay and _ID.fullmatch(s.device_id) and _ID.fullmatch(s.session_id)
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ValueError('Not a NickelDrop session') from e
        if not good or len(s.seed) != ed25519.SEED_SIZE:
            raise ValueError('Not a NickelDrop session')
        return s

    @property
    def title(self):
        return self.device_name or f"your {self.device_model or 'Kobo'}"


def authorization(session, method, path, body, seconds=None, nonce=None):
    seconds = int(time.time()) if seconds is None else seconds
    nonce = nonce or b64u(os.urandom(18))
    message = '\n'.join(['ND1', method, path, str(seconds), nonce, hashlib.sha256(body).hexdigest()])
    signature = ed25519.sign(session.seed, message.encode('utf-8'))
    return f'ND1 {session.session_id}.{seconds}.{nonce}.{b64u(signature)}'


class Client:
    """Calls for one session. `sleep` is replaced in tests."""

    def __init__(self, session, web=None, sleep=time.sleep):
        self.session = session
        self.web = web or Http()
        self.sleep = sleep

    def call(self, method, path, body=None, tries=1, stop=None):
        """
        A signed call below /d/<device>. `body`: None, bytes, or an object sent as JSON.
        With `tries`, network failures and 5xx are tried again, each with a new signature: only for
        calls that may happen twice.
        """
        full = f'/d/{self.session.device_id}{path}'
        headers = {}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        for n in range(tries):
            _check_stop(stop)
            headers['Authorization'] = authorization(self.session, method, full, body or b'')
            try:
                return _answer(self.session.relay, *self.web.request(method, self.session.relay + full, body, headers))
            except (Unreachable, RelayError) as e:
                if n + 1 >= tries or (isinstance(e, RelayError) and e.status < 500):
                    raise
            self.pause(RETRY_WAITS[min(n, len(RETRY_WAITS) - 1)], stop)

    def pause(self, seconds, stop):
        for _ in range(seconds):
            _check_stop(stop)
            self.sleep(1)

    def status(self):
        """This session's state, and the Kobo's name and model (kept in the session)."""
        out = self.call('GET', '/session')
        if 'device_name' in out:
            self.session.device_name = str(out.get('device_name') or '')
            self.session.device_model = str(out.get('device_model') or self.session.device_model)
        return out

    def limits(self):
        """The relay's limits: {max_file, max_total, max_items, keep_hours}; {} if it doesn't say."""
        out = relay_info(self.web, self.session.relay).get('limits')
        return out if isinstance(out, dict) else {}

    def sent(self):
        """What this session sent: [{id, kind, name, size, state, added, received, expires}]"""
        items = self.call('GET', '/inbox/sent').get('items')
        if not isinstance(items, list):
            raise _bad_answer(self.session.relay)
        return [i for i in items if isinstance(i, dict)]

    def remove(self, item):
        self.call('DELETE', f'/inbox/{int(item)}')

    def disconnect(self):
        """Removes this session on the relay. Fine if it's gone already."""
        try:
            self.call('DELETE', f'/sessions/{self.session.session_id}')
        except NotConnected:
            pass
        except RelayError as e:
            if e.status != 404:
                raise

    def send_file(self, path, name, progress=None, stop=None):
        """
        Uploads a file and returns its item id. progress(sent, size) is called after each part;
        stop() returning True cancels. An upload that fails is removed from the relay again.
        """
        with open(path, 'rb') as f:
            size = os.fstat(f.fileno()).st_size
            _check_stop(stop)
            # Not tried again: if only the answer got lost, that would make a second item.
            out = self.call('POST', '/inbox/new', {'kind': 'file', 'name': name, 'size': size})
            item, part_size = out.get('id'), out.get('part_size')
            if type(item) is not int:
                raise _bad_answer(self.session.relay)
            try:
                if type(part_size) is not int or not 0 < part_size <= MAX_PART:
                    raise _bad_answer(self.session.relay)
                self._upload(f, item, size, part_size, progress, stop)
                _check_stop(stop)
            except BaseException:
                self._clean_up(item)
                raise
        self._finish(item, stop)
        return item

    def _upload(self, f, item, size, part_size, progress, stop):
        done = n = 0
        while done < size:
            data = f.read(min(part_size, size - done))
            if not data:
                raise NickelDropError('The file changed while it was being sent.')
            self.call('PUT', f'/inbox/{item}/part/{n}', data, tries=TRIES, stop=stop)
            done += len(data)
            n += 1
            if progress:
                progress(done, size)

    def _finish(self, item, stop):
        try:
            self.call('POST', f'/inbox/{item}/done', {}, tries=TRIES, stop=stop)  # may happen twice
        except BaseException as e:
            # An earlier try may have worked, with only its answer lost. Cancelling still removes it.
            if isinstance(e, NickelDropError) and not isinstance(e, Cancelled) and self._arrived(item):
                return
            self._clean_up(item)
            raise

    def _arrived(self, item):
        try:
            return any(i.get('id') == item and i.get('state') in ('waiting', 'received') for i in self.sent())
        except NickelDropError:
            return False

    def _clean_up(self, item):
        try:
            self.remove(item)
        except NickelDropError:
            pass  # unfinished uploads go away by themselves when their time is up


def _check_stop(stop):
    if stop and stop():
        raise Cancelled()


# ------------------------------------------------------------------ connecting

def normalise_code(text):
    return re.sub(r'[^A-Z0-9]', '', str(text or '').upper())


def request_connection(web, relays, code, name):
    """
    Asks to connect with the code on the Kobo: tries each relay (a code only works on its own),
    and returns the Session, which wait_for_kobo then waits for. Don't save it before that.
    """
    code = normalise_code(code)
    if len(code) != 8:
        raise WrongCode('The code has 8 letters and numbers, like K7QM-2XPA.')
    seed = ed25519.new_seed()
    body = json.dumps({'code': code, 'pub': b64u(ed25519.public_key(seed)), 'name': name, 'kind': 'desktop'}).encode('utf-8')
    wrong = limited = unreachable = None
    for relay in relays:
        try:
            out = _answer(relay, *web.request('POST', relay + '/d/connect', body, {'Content-Type': 'application/json'}))
        except Unreachable as e:
            unreachable = e
            continue
        except RelayError as e:
            if e.status == 404:
                wrong = e
            elif e.status == 429:
                limited = e
            else:
                raise
            continue
        device, sid = out.get('device_id'), out.get('session_id')
        if not (isinstance(device, str) and _ID.fullmatch(device) and isinstance(sid, str) and _ID.fullmatch(sid)):
            raise _bad_answer(relay)
        return Session(relay, device, sid, name, seed, created=time.time())
    if limited:
        raise limited
    if unreachable:  # the code may belong to the relay that didn't answer
        raise unreachable
    if wrong:
        raise WrongCode("That code isn't right, or it has run out. Make a new one on the Kobo.")
    raise NickelDropError('There is no relay to try.')


def wait_for_kobo(client, stop=None, wait=WAIT_SECONDS, clock=time.monotonic):
    """Waits until the Kobo allows the session. Keeps trying while the relay can't be reached."""
    until = clock() + wait
    while clock() < until:
        _check_stop(stop)
        try:
            if client.status().get('state') == 'active':
                return
        except Unreachable:
            pass
        except WrongClock:
            raise
        except RelayError as e:
            if e.status in (401, 404):
                raise NotConnected('The Kobo refused it, or the request ran out. Make a new code on the Kobo '
                                   'to try again.', e.status) from e
            if e.status < 500:
                raise
        client.pause(POLL_SECONDS, stop)
    raise NickelDropError("The Kobo didn't answer in time. Make a new code on it and try again.")
