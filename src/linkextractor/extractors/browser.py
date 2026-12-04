from __future__ import annotations

import json
import os
import re
import time
from urllib.parse import urlsplit

from ..safety import Blocked, check_url
from . import decode
from .base import Context, Extractor, kind_of, quality_hint

# Segments / init chunks are not links a user can play on their own.
_SEGMENT = re.compile(r"(?:^|[/_.-])(?:seg(?:ment)?|chunk|frag(?:ment)?|init)[-_]?\d*\.(?:mp4|m4s|ts|m4a)$", re.I)
_MEDIA_URL = re.compile(r"https?://[^\s\"'<>\\)]+?\.(?:mp4|webm|m3u8|mpd)(?:\?[^\s\"'<>\\)]*)?", re.I)
_SNIFFABLE = ("application/octet-stream", "binary/octet-stream", "text/plain", "application/json", "text/json",
              "application/x-mpegurl", "")

# The page's OWN player controls only. We never click consent, age or login prompts.
_PLAY_JS = """() => {
  document.querySelectorAll('video').forEach(v => { try { v.muted = true; const p = v.play(); if (p && p.catch) p.catch(()=>{}); } catch (e) {} });
  const sels = ['.vjs-big-play-button', '.jw-icon-display', '.jw-display-icon-container', '.plyr__control--overlaid',
    'button[aria-label="Play"]', 'button[title="Play"]', '.mejs__overlay-play', '.fp-play', '.vjs-play-control.vjs-paused'];
  for (const s of sels) { const e = document.querySelector(s); if (e && e.offsetParent !== null) { try { e.click(); } catch (x) {} break; } }
}"""
_STATE_JS = """() => [...document.querySelectorAll('video')].map(v => ({
  src: v.currentSrc || '', t: v.currentTime, rs: v.readyState, w: v.videoWidth, h: v.videoHeight, paused: v.paused}))"""


class BrowserExtractor(Extractor):
    """Opt-in headless-browser inspection (CLI/library only; the server never enables it).

    Loads the page like an ordinary visitor, lets the page's own player start, and records:
      * media/manifest requests (by content type, not just file extension) incl. extension-less manifests,
      * JSON/XHR player-API responses that contain media URLs,
      * whether a <video> actually decoded frames (`played_in_browser`), which is the strongest proof that the
        link plays without a login.
    It does not click through age/consent gates, log in, solve CAPTCHAs, spoof fingerprints or touch DRM
    licences. All requests the browser makes go through the same SSRF guard as the plain fetcher.
    """
    name = "browser"
    reliability = 0.7

    def applies(self, ctx: Context) -> bool:
        if not ctx.settings.enable_browser or ctx.depth != 0:
            return False
        try:
            import playwright  # noqa: F401
        except ImportError:
            return False
        return True

    # ------------------------------------------------------------------
    def _launch(self, p, channel: str):
        args = ["--autoplay-policy=no-user-gesture-required", "--mute-audio"]
        errs = []
        bundled = "/opt/pw-browsers/chromium"
        cands = [channel] if channel else ([("exe", bundled)] if os.path.isfile(bundled) else []) + [None, "msedge", "chrome"]
        for c in cands:
            try:
                if isinstance(c, tuple):
                    return p.chromium.launch(executable_path=c[1], headless=True, args=args + ["--no-sandbox"])
                return p.chromium.launch(channel=c, headless=True, args=args) if c else p.chromium.launch(headless=True, args=args)
            except Exception as e:  # not installed -> try the next candidate
                errs.append(f"{c or 'chromium'}: {str(e).splitlines()[0][:80]}")
        raise RuntimeError("no browser could be started (" + "; ".join(errs) + "). "
                           "Install Microsoft Edge/Chrome or run `playwright install chromium`.")

    def extract(self, ctx: Context) -> list:
        from playwright.sync_api import sync_playwright
        s = ctx.settings
        seen: dict = {}       # url -> dict(kind, container, ct, headers, how)
        host_ok: dict = {}
        sniffed = [0]

        def note(url, kind, container, ct, req_headers, how):
            if url in seen or _SEGMENT.search(urlsplit(url).path):
                return
            hdr = {k.title(): v for k, v in (req_headers or {}).items() if k.lower() in ("referer", "origin")}
            seen[url] = {"kind": kind, "container": container, "ct": ct, "headers": hdr or {"Referer": ctx.url},
                         "how": how}

        def on_response(resp):
            try:
                url, status = resp.url, resp.status
                if urlsplit(url).scheme not in ("http", "https") or status not in (200, 206):
                    return
                h = resp.headers
                ct = (h.get("content-type") or "").split(";")[0].strip().lower()
                kind, container = kind_of(url, ct)
                req = resp.request
                is_manifest = kind in ("hls", "dash")
                chunk = container in ("ts", "mp2t") or "segment" in ct or ct in ("video/mp2t", "audio/mp4", "audio/aac")
                if chunk:
                    return
                if ct.startswith("video/") or is_manifest or container in ("mp4", "webm"):
                    note(url, kind, container, ct, req.headers, "network")
                    return
                if req.resource_type == "media":
                    # the page's <video> element itself requested this URL, so it is media even without an extension
                    note(url, kind, container, ct, req.headers, "network (video element request)")
                    return
                # Extension-less manifests and player-API JSON: sniff small bodies from XHR/fetch/other requests.
                if req.resource_type in ("xhr", "fetch", "other") and ct in _SNIFFABLE and sniffed[0] < 40:
                    if int(h.get("content-length") or 0) > 2_000_000:
                        return
                    sniffed[0] += 1
                    text = resp.body()[:400_000].decode("utf-8", "ignore")
                    head = text.lstrip()[:2000]
                    if head.startswith("#EXTM3U"):
                        note(url, "hls", "m3u8", ct, req.headers, "network (sniffed manifest)")
                    elif "<MPD" in head:
                        note(url, "dash", "mpd", ct, req.headers, "network (sniffed manifest)")
                    elif head[:1] in ("{", "["):
                        for blob in decode.expand(text, rounds=1):
                            for u in _MEDIA_URL.findall(blob):
                                k2, c2 = kind_of(u)
                                note(u.rstrip(".,;"), k2, c2, "", {"referer": ctx.url}, "player API response")
            except Exception:
                pass

        def guard(route):
            try:
                u = route.request.url
                if urlsplit(u).scheme in ("http", "https"):
                    host = urlsplit(u).hostname
                    if host not in host_ok:
                        check_url(u, s.allow_private)
                        host_ok[host] = True
                route.continue_()
            except Blocked:
                route.abort("blockedbyclient")
            except Exception:
                try:
                    route.continue_()
                except Exception:
                    pass

        played = None   # dict(src, w, h, t)
        title = None
        with sync_playwright() as p:
            browser = self._launch(p, s.browser_channel)
            try:
                kw = {"extra_http_headers": s.headers or None, "locale": "en-US"}
                from ..settings import DEFAULT_UA
                if s.user_agent != DEFAULT_UA:
                    kw["user_agent"] = s.user_agent      # caller's explicit choice; otherwise the browser's own
                context = browser.new_context(**kw)
                context.route("**/*", guard)
                page = context.new_page()
                page.on("popup", lambda pg: pg.close())   # ad/pop-up windows are not the video
                page.on("response", on_response)
                try:
                    page.goto(ctx.url, wait_until="domcontentloaded", timeout=int(s.timeout * 1000))
                except Exception as e:
                    if not seen and "net::ERR" in str(e):
                        raise
                deadline = time.time() + s.browser_wait_s
                tick = 0
                while time.time() < deadline:
                    page.wait_for_timeout(500)
                    tick += 1
                    if tick in (1, 4, 10):              # let the player start; retry a few times
                        for fr in page.frames:
                            try:
                                fr.evaluate(_PLAY_JS)
                            except Exception:
                                pass
                    if tick % 2 == 0:
                        played = self._played(page) or played
                        if played:
                            page.wait_for_timeout(700)  # let late manifest/variant requests land
                            break
                try:
                    title = page.title()
                except Exception:
                    pass
            finally:
                browser.close()

        if title:
            ctx.signal("title", title[:200])
        return self._to_formats(ctx, seen, played)

    @staticmethod
    def _played(page):
        best = None
        for fr in page.frames:
            try:
                for v in fr.evaluate(_STATE_JS):
                    if v["w"] > 0 and v["t"] > 0.3 and v["rs"] >= 2 and (best is None or v["h"] > best["h"]):
                        best = v
            except Exception:
                continue
        return best

    def _to_formats(self, ctx: Context, seen: dict, played) -> list:
        manifests = [u for u, o in seen.items() if o["kind"] in ("hls", "dash")]
        if manifests:
            # fMP4/segment-like direct hits next to a manifest are chunks of that stream, not separate links
            for u in [u for u, o in seen.items() if o["kind"] == "direct"]:
                if any(urlsplit(u).path.rsplit("/", 1)[0] == urlsplit(m).path.rsplit("/", 1)[0] for m in manifests):
                    seen.pop(u)
        out = []
        for url, o in seen.items():
            w, h = quality_hint(url)
            f = self.fmt(url, kind=o["kind"], container=o["container"], width=w, height=h, headers=dict(o["headers"]))
            f.quality_source = "url-hint" if h else "unknown"
            f.note = f"observed in page: {o['how']}"
            out.append(f)
        if played:
            src = played["src"]
            hit = next((f for f in out if f.url == src), None)
            if hit is None and len(out) and src.startswith("blob:"):
                # MSE player (hls.js/dash.js/Shaka): the blob is fed by the manifest(s) we saw
                mf = [f for f in out if f.kind in ("hls", "dash")]
                hit = mf[0] if mf else None     # first manifest requested = the stream's master
            if hit is not None:
                hit.played_in_browser = True
                hit.note += f"; browser decoded {played['w']}x{played['h']} video"
                if hit.kind == "direct":
                    hit.width, hit.height, hit.quality_source = played["w"], played["h"], "browser-playback"
        return out
