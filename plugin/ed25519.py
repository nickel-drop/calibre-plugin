"""Ed25519 signatures (RFC 8032), for the relay's signed requests.

calibre's own builds come with pycryptodome, which is used when it's there. Some distribution
builds may not have it: then the Python version below signs. It isn't constant-time, which would
matter if someone else could time the signing closely on this computer.
"""
import hashlib
import os

try:
    from Crypto.Signature import eddsa as _eddsa
except ImportError:
    _eddsa = None

SEED_SIZE = 32

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P


def new_seed():
    return os.urandom(SEED_SIZE)


def public_key(seed):
    """The 32-byte public key of a private key (a 32-byte seed)."""
    _check(seed)
    if _eddsa is not None:
        return _eddsa.import_private_key(seed).public_key().export_key(format='raw')
    return py_public_key(seed)


def sign(seed, message):
    """The 64-byte signature."""
    _check(seed)
    if _eddsa is not None:
        return _eddsa.new(_eddsa.import_private_key(seed), 'rfc8032').sign(message)
    return py_sign(seed, message)


def _check(seed):
    if not isinstance(seed, bytes) or len(seed) != SEED_SIZE:
        raise ValueError('The key must be 32 bytes')


# ------------------------------------------------------------------ in Python

def py_public_key(seed):
    return _compress(_base_times(_expand(seed)[0]))


def py_sign(seed, message):
    a, prefix = _expand(seed)
    pub = _compress(_base_times(a))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), 'little') % _L
    big_r = _compress(_base_times(r))
    k = int.from_bytes(hashlib.sha512(big_r + pub + message).digest(), 'little') % _L
    return big_r + ((r + k * a) % _L).to_bytes(32, 'little')


def _expand(seed):
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], 'little')
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def _recover_x(y):  # the even x for this y
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * pow(2, (_P - 1) // 4, _P) % _P
    return _P - x if x & 1 else x


# Points are (X, Y, Z, T): x = X/Z, y = Y/Z, xy = T/Z.
_BY = 4 * pow(5, _P - 2, _P) % _P
_BX = _recover_x(_BY)
_BASE = (_BX, _BY, 1, _BX * _BY % _P)


def _add(p, q):
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _base_times(n):
    out, p = (0, 1, 1, 0), _BASE
    while n:
        if n & 1:
            out = _add(out, p)
        p = _add(p, p)
        n >>= 1
    return out


def _compress(p):
    zinv = pow(p[2], _P - 2, _P)
    x, y = p[0] * zinv % _P, p[1] * zinv % _P
    return (y | (x & 1) << 255).to_bytes(32, 'little')
