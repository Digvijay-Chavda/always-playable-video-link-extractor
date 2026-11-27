from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

import warnings

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from .base import Context, Extractor, kind_of, quality_hint, MEDIA_EXT

SCAN_RX = re.compile(
    r"https?://[^\s\"'<>\\)]+?\.(?:mp4|webm|m3u8|mpd|mov|m4v|mkv)(?:\?[^\s\"'<>\\)]*)?", re.I)


class HtmlExtractor(Extractor):
    """Generic HTML inspection: <video>/<source>, OpenGraph/Twitter tags, JSON-LD VideoObject,
    <link rel=alternate>, embedded players (iframes), and absolute media URLs inside scripts."""
    name = "html"
    reliability = 0.6

    def applies(self, ctx: Context) -> bool:
        p = ctx.page
        return p is not None and p.status in (200, 206) and ("html" in p.content_type
                                                                or p.content_type.startswith("text/"))

    def extract(self, ctx: Context) -> list:
        page = ctx.page
        html = page.text
        base = page.url
        soup = BeautifulSoup(html, "lxml")
        found = {}   # url -> format

        hdrs = {"Referer": base}

        def add(url, how, reliability=None, **kw):
            if not url or url.startswith(("blob:", "data:", "javascript:")):
                return
            url = urljoin(base, url.strip())
            if urlsplit(url).scheme not in ("http", "https"):
                return
            kind, container = kind_of(url)
            if kind == "direct" and container is None and how != "tag":
                return  # extension-less URLs are only trusted when they come from a media tag
            if url in found:
                return
            w, h = kw.pop("width", None), kw.pop("height", None)
            qs = "markup" if (w or h) else "unknown"
            if not (w or h):
                w, h = quality_hint(url)
                qs = "url-hint" if (w or h) else "unknown"
            f = self.fmt(url, kind=kind, container=container, width=w, height=h, headers=dict(hdrs))
            f.quality_source = qs
            f.note = f"found via {how}"
            if reliability:
                f.reliability = reliability
            found[url] = f

        if soup.title and soup.title.string:
            ctx.signal("title", soup.title.string.strip()[:200])
        og = soup.find("meta", property="og:title")
        if og and og.get("content"):
            ctx.signal("title", og["content"].strip()[:200])

        # <video>/<audio> + <source>
        for vid in soup.find_all(["video", "audio"]):
            vw, vh = _int(vid.get("width")), _int(vid.get("height"))
            sources = [vid] + vid.find_all("source")
            n_src = sum(1 for s in sources if s.get("src"))
            for s in sources:
                src = s.get("src")
                if not src:
                    continue
                w = h = None
                for attr in ("res", "size", "data-res", "data-height", "height"):
                    if _int(s.get(attr)) and s is not vid:
                        h = _int(s.get(attr))
                        break
                if not h:
                    for attr in ("label", "title", "data-quality"):
                        w2, h2 = quality_hint(str(s.get(attr) or ""))
                        if h2:
                            w, h = w2, h2
                            break
                if not h and n_src == 1 and vh:
                    w, h = vw, vh
                add(src, "tag", reliability=0.7, width=w, height=h)

        # meta tags
        for prop in ("og:video", "og:video:url", "og:video:secure_url", "twitter:player:stream",
                     "og:video:src"):
            for m in soup.find_all("meta", attrs={"property": prop}) + soup.find_all("meta", attrs={"name": prop}):
                c = m.get("content")
                if c and (kind_of(c)[1] or "stream" in prop):
                    add(c, f"meta {prop}", reliability=0.65)
        ogw = soup.find("meta", property="og:video:width")
        ogh = soup.find("meta", property="og:video:height")
        if ogh and _int(ogh.get("content")) and len(found) == 1:
            f = next(iter(found.values()))
            f.height, f.width, f.quality_source = _int(ogh["content"]), _int(ogw.get("content")) if ogw else None, "markup"

        # <link rel=alternate type=...>
        for l in soup.find_all("link", href=True):
            t = (l.get("type") or "").lower()
            if "mpegurl" in t or "dash" in t or t.startswith("video/"):
                add(l["href"], "link", reliability=0.6)

        # JSON-LD VideoObject
        for sc in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(sc.string or "")
            except (ValueError, TypeError):
                continue
            for node in _walk(data):
                if isinstance(node, dict) and str(node.get("@type", "")).lower().endswith("videoobject"):
                    for key in ("contentUrl", "embedUrl"):
                        u = node.get(key)
                        if isinstance(u, str) and kind_of(u)[1]:
                            add(u, "JSON-LD VideoObject", reliability=0.7,
                                width=_int(node.get("width")), height=_int(node.get("height")))

        # absolute media URLs in scripts / raw markup
        blob = html.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
        for u in SCAN_RX.findall(blob):
            add(u.rstrip(".,;"), "script/markup scan", reliability=0.4)

        out = list(found.values())

        # embedded players
        if ctx.recurse and ctx.depth < ctx.settings.max_depth:
            seen = 0
            for fr in soup.find_all("iframe", src=True):
                src = urljoin(base, fr["src"])
                if urlsplit(src).scheme not in ("http", "https") or src == base:
                    continue
                seen += 1
                if seen > ctx.settings.max_iframes:
                    break
                for f in ctx.recurse(src, base):
                    f.note = (f.note + " " if f.note else "") + f"inside embedded player {urlsplit(src).netloc}"
                    f.reliability = min(f.reliability, 0.55)
                    out.append(f)
        return out


def _int(v):
    try:
        n = int(str(v).strip().rstrip("p"))
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _walk(d):
    if isinstance(d, dict):
        yield d
        for v in d.values():
            yield from _walk(v)
    elif isinstance(d, list):
        for v in d:
            yield from _walk(v)
