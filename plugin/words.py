"""How things are put to the person, as on the website. No Qt and no calibre in here."""
import html


def plain(text):
    """For calibre's message windows and tooltips, which show HTML: titles and the relay's words are just text."""
    return ''.join(f'<p>{html.escape(part, quote=False)}</p>' for part in text.split('\n\n'))


def labels(sessions):
    """{session id: what to call that Kobo}, each different."""
    out, used = {}, set()
    for s in sorted(sessions, key=lambda s: s.created):
        name, n = s.title, 1
        while name in used:
            n += 1
            name = f'{s.title} ({n})'
        used.add(name)
        out[s.session_id] = name
    return out


def ago(ms, now):
    m = max(0, round((now - ms) / 60_000))
    if m < 1:
        return 'just now'
    if m < 60:
        return f'{m} min ago'
    h = round(m / 60)
    if h < 24:
        return f'{h} h ago'
    d = round(h / 24)
    return 'yesterday' if d == 1 else f'{d} days ago'


def time_left(ms, now):
    m = max(0, round((ms - now) / 60_000))
    if m < 1:
        return 'less than a minute left'
    if m < 60:
        return f'{m} min left'
    h, r = divmod(m, 60)
    return f'{h} h {r} min left' if h < 3 and r else f'{round(m / 60)} h left'


def kept_for(limits):
    h = limits.get('keep_hours')
    h = h if isinstance(h, int) and h > 0 else 24
    return f'{h // 24} days' if h >= 48 and h % 24 == 0 else f'{h} hours'


def _time(v):
    return v if isinstance(v, (int, float)) else None


def item_status(item, now, limits, sending=False):
    """(text, 'ok', 'warn', 'bad' or '', more, whether it can be removed) for a thing that was sent."""
    state, expires, received = item.get('state'), _time(item.get('expires')), _time(item.get('received'))
    if state == 'received':
        return 'On your Kobo', 'ok', f'Arrived {ago(received, now)}' if received else '', False
    if state == 'expired' or (state == 'waiting' and expires and expires <= now):
        return ('Ran out', 'bad', f"The Kobo didn't collect it within {kept_for(limits)}, so the relay removed it. "
                "Send it again when the Kobo's Wi-Fi is on.", True)
    if state == 'waiting':
        soon = expires and expires - now < 3_600_000
        return ('Waiting for Kobo' + (f', {time_left(expires, now)}' if expires else ''), 'warn' if soon else '',
                f"If the Kobo doesn't collect it within {kept_for(limits)} of sending, it's removed.", True)
    if sending:
        return 'Uploading', '', '', False
    return "Didn't finish", 'bad', 'The upload stopped. Remove it, and send the book again.', True
