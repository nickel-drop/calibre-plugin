"""The connected Kobos, with their keys, in one JSON file. No Qt and no calibre in here."""
import json
import os
import threading

from .client import Session, fetch_relays, moved_relay


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.relays = None  # the site's relays.json, once it's needed

    def _read(self):
        try:
            with open(self.path, 'rb') as f:
                data = json.load(f)
        except FileNotFoundError:
            return []
        except ValueError:
            data = None
        entries = data.get('sessions') if isinstance(data, dict) else None
        if not isinstance(entries, list):
            os.replace(self.path, self.path + '.broken')  # kept, but out of the way
            return []
        return entries

    def _write(self, entries):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + '.tmp'
        try:
            os.remove(tmp)  # an old one could be readable by others
        except FileNotFoundError:
            pass
        # 0o600: only for this user, where the system knows that.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'sessions': entries}, f, indent=1)
        os.replace(tmp, self.path)

    def list(self):
        """Newest first. Entries this version can't read are left alone."""
        with self.lock:
            out = []
            for entry in self._read():
                try:
                    out.append(Session.from_dict(entry))
                except ValueError:
                    pass
            return sorted(out, key=lambda s: -s.created)

    def save(self, session):
        """Adds it, in place of an older one for the same Kobo."""
        with self.lock:
            self._write(self._others('device_id', session.device_id) + [session.to_dict()])

    def update(self, session):
        """Writes what changed in a session that's still here: one that was forgotten stays forgotten."""
        with self.lock:
            entries, new = self._read(), session.to_dict()
            old = next((e for e in entries if isinstance(e, dict) and e.get('session_id') == session.session_id), None)
            if old is not None and any(old.get(k) != v for k, v in new.items()):
                self._write([{**e, **new} if e is old else e for e in entries])

    def follow_moves(self, web, session):
        """A relay that moved to a new address keeps its data. Asks the site once, not for each send."""
        if session.relay.startswith('http:'):  # this computer
            return
        if not self.relays:
            self.relays = fetch_relays(web)
        relay = moved_relay(self.relays, session.relay)
        if relay != session.relay:
            session.relay = relay
            self.update(session)

    def forget(self, session):
        with self.lock:
            self._write(self._others('session_id', session.session_id))

    def _others(self, key, value):
        return [e for e in self._read() if not (isinstance(e, dict) and e.get(key) == value)]
