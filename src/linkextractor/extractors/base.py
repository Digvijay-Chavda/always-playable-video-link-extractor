from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urlsplit

from ..fetch import Fetched, Fetcher
from ..models import MediaFormat
from ..settings import Settings

MEDIA_EXT = {"mp4": "mp4", "m4v": "mp4", "mov": "mp4", "webm": "webm", "mkv": "mkv", "ts": "ts",
             "m3u8": "m3u8", "mpd": "mpd", "ogv": "ogv", "flv": "flv", "avi": "avi"}


class Skip(Exception):
    """Raised by an extractor that does not apply to this URL (not a failure)."""


@dataclass
class Context:
    url: str
    settings: Settings
    fetcher: Fetcher
    page: Optional[Fetched] = None
    depth: int = 0
    referer: Optional[str] = None
    signals: list = field(default_factory=list)       # (kind, detail): auth | drm | geo | title
    recurse: Optional[Callable] = None                # (url, referer) -> list[MediaFormat]

    def signal(self, kind: str, detail: str = "") -> None:
        self.signals.append((kind, detail))

    @property
    def is_media_response(self) -> bool:
        p = self.page
        if p is None or p.status not in (200, 206):
            return False
        ct = p.content_type
        return (ct.startswith(("video/", "audio/")) or "mpegurl" in ct or "dash+xml" in ct
                or (ct in ("application/octet-stream", "binary/octet-stream") and ext_of(p.url) in MEDIA_EXT))


def ext_of(url: str) -> Optional[str]:
    m = re.search(r"\.([A-Za-z0-9]{2,4})$", urlsplit(url).path)
    return m.group(1).lower() if m else None


def kind_of(url: str, content_type: str = "") -> tuple:
    """(kind, container) from URL extension / content type."""
    e = ext_of(url)
    ct = (content_type or "").lower()
    if e == "m3u8" or "mpegurl" in ct:
        return "hls", "m3u8"
    if e == "mpd" or "dash+xml" in ct:
        return "dash", "mpd"
    if e in MEDIA_EXT:
        return "direct", MEDIA_EXT[e]
    if ct.startswith("video/"):
        return "direct", ct.split("/")[1].split(";")[0].replace("x-", "")
    return "direct", None


_URL_HINT = [
    (re.compile(r"(?<![0-9])(\d{3,4})[x×](\d{3,4})(?![0-9])"), "wxh"),
    (re.compile(r"(?<![0-9a-z])(2160|1440|1080|720|480|360|240|144)p(?![0-9a-z])", re.I), "p"),
    (re.compile(r"(?<![0-9a-z])(4k|uhd)(?![0-9a-z])", re.I), "4k"),
]


def quality_hint(text: str) -> tuple:
    """(width, height) guess from a label/URL such as 'video_720p.mp4' or '1280x720'. Weak evidence."""
    for rx, kind in _URL_HINT:
        m = rx.search(text or "")
        if not m:
            continue
        if kind == "wxh":
            w, h = int(m.group(1)), int(m.group(2))
            if 100 <= w <= 8192 and 100 <= h <= 4400:
                return w, h
        elif kind == "p":
            return None, int(m.group(1))
        else:
            return None, 2160
    return None, None


class Extractor:
    name = "base"
    reliability = 0.5

    def applies(self, ctx: Context) -> bool:
        return True

    def extract(self, ctx: Context) -> list:
        raise NotImplementedError

    def fmt(self, url: str, **kw) -> MediaFormat:
        f = MediaFormat(url=url, **kw)
        f.sources = [self.name]
        f.reliability = self.reliability
        return f
