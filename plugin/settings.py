"""What the person can set, read from a dict that may hold anything. No Qt and no calibre in here."""

# What Nickel can read, best first.
FORMATS = ('KEPUB', 'EPUB', 'PDF', 'CBZ', 'CBR', 'MOBI', 'TXT', 'HTML', 'RTF')

DEFAULTS = {'kepub': True, 'order': list(FORMATS), 'off': [], 'default_kobo': ''}


def _known(value):
    return [f for f in FORMATS if f in value] if isinstance(value, (list, tuple)) else []


def all_formats(prefs):
    """Every format in the person's order; ones added since they chose come last."""
    order = prefs.get('order')
    order = [f for f in order if f in FORMATS] if isinstance(order, (list, tuple)) else []
    return list(dict.fromkeys(order + list(FORMATS)))


def formats_off(prefs):
    off = _known(prefs.get('off'))
    return off if len(off) < len(FORMATS) else []


def formats(prefs):
    """The formats to send, the one to prefer first."""
    off = formats_off(prefs)
    return tuple(f for f in all_formats(prefs) if f not in off)


def kepub(prefs):
    return prefs.get('kepub') is not False


def default_kobo(prefs, sessions):
    """The Kobo the button sends to: the one chosen, else the one connected first; None if there's none."""
    wanted = prefs.get('default_kobo')
    return next((s for s in sessions if s.device_id == wanted), None) or min(sessions, key=lambda s: s.created, default=None)
