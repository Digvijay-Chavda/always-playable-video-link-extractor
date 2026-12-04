"""Turn obfuscated-but-public page scripts back into scannable text.

Many players ship their config as packed JavaScript (Dean Edwards' p.a.c.k.e.r.), base64 (`atob("...")`) or
with escaped slashes. This is plain decoding of what the page already sends to every visitor; it never
touches DRM, tokens or access checks.
"""
from __future__ import annotations

import base64
import re

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_PACKED = re.compile(
    r"\}\s*\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*'((?:[^'\\]|\\.)*)'\s*\.split\(\s*'\|'\s*\)", re.S)
_ATOB = re.compile(r"""atob\(\s*["']([A-Za-z0-9+/=_-]{16,})["']\s*\)""")
_ESC = re.compile(r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))")


def _to_base(n: int, radix: int) -> str:
    if n == 0:
        return "0"
    s = ""
    while n:
        s = _DIGITS[n % radix] + s
        n //= radix
    return s


def unpack_packer(js: str) -> list:
    """Decode every p.a.c.k.e.r. payload found in `js`."""
    out = []
    for m in _PACKED.finditer(js):
        payload, radix, count, symtab = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4).split("|")
        if not 2 <= radix <= 62:
            continue
        table = {}
        for i in range(min(count, len(symtab))):
            table[_to_base(i, radix)] = symtab[i] or _to_base(i, radix)
        text = re.sub(r"\b\w+\b", lambda w: table.get(w.group(0), w.group(0)), payload)
        out.append(text.replace("\\'", "'").replace("\\\\", "\\"))
    return out


def decode_atob(js: str) -> list:
    out = []
    for m in _ATOB.finditer(js):
        raw = m.group(1).replace("-", "+").replace("_", "/")
        try:
            out.append(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "replace"))
        except Exception:
            continue
    return out


def unescape(text: str) -> str:
    """Undo JSON/JS string escaping so URLs inside script blobs become matchable."""
    text = text.replace("\\/", "/").replace("&amp;", "&")
    return _ESC.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), text)


def expand(text: str, rounds: int = 2) -> list:
    """The text plus everything decodable from it (packed JS, atob), unescaped. Bounded to avoid bombs."""
    blobs, frontier = [unescape(text)], [text]
    for _ in range(rounds):
        nxt = []
        for t in frontier:
            for d in unpack_packer(t) + decode_atob(t):
                if len(d) < 2_000_000:
                    blobs.append(unescape(d))
                    nxt.append(d)
        frontier = nxt[:20]
        if not frontier:
            break
    return blobs
