"""Orchestrator: inspect -> extract (modular stages) -> expand manifests -> validate -> score."""
from __future__ import annotations

import re
import time
from typing import Optional
from urllib.parse import urlsplit

from . import confidence
from .expiry import detect_expiry
from .extractors.adapters import load_adapters
from .extractors.base import Context, Skip
from .extractors.browser import BrowserExtractor
from .extractors.direct import DirectExtractor
from .extractors.html import HtmlExtractor
from .extractors.ytdlp import YtdlpExtractor
from .fetch import Fetcher
from .manifests import parse_dash, parse_hls
from .models import ExtractionResult, ExtractorReport, MediaFormat, Status
from .settings import Settings
from .validate import validate_all


FILTER_RX = re.compile(r"web ?filter|fortiguard|forcepoint|websense|zscaler|sonicwall|palo alto.{0,40}block|"
                       r"blocked by (?:your )?(?:network|organi[sz]ation|administrator)", re.I)


def _is_ok(f) -> bool:
    """Validated by fetching, or proven by a real browser decoding frames from it."""
    return bool((f.validation and f.validation.ok) or f.played_in_browser)


class Pipeline:
    """Stages run in order. Add your own via `extra_extractors` or the adapter registry."""

    def __init__(self, settings: Optional[Settings] = None, extra_extractors: Optional[list] = None):
        self.s = settings or Settings()
        self.fetcher = Fetcher(self.s)
        self.extra = list(extra_extractors or [])

    def stages(self) -> list:
        return [DirectExtractor(), *load_adapters(), *self.extra, HtmlExtractor(),
                YtdlpExtractor(), BrowserExtractor()]

    # ------------------------------------------------------------------
    def run(self, url: str, quality: Optional[str] = None) -> ExtractionResult:
        t0 = time.time()
        url = url.strip()
        res = ExtractionResult(source_url=url, status=Status.NO_MEDIA)
        page = self.fetcher.get(url)
        if page.blocked:
            res.status = Status.ERROR
            res.notes.append(page.error)
            res.elapsed_ms = int((time.time() - t0) * 1000)
            return res
        filtered = page.status in (401, 403, 451) and bool(FILTER_RX.search(page.text[:200_000]))
        if filtered:
            # Not the site: a corporate/ISP web filter answered instead. Not a login problem.
            res.notes.append("The plain HTTP request was blocked by a network web filter (firewall/proxy block "
                             "page), not by the site. This tool does not evade network controls.")
            if not self.s.enable_browser:
                res.status = Status.ERROR
                res.notes.append("Run from a network that allows this site (or enable browser mode, which loads "
                                 "the page the way your own browser does).")
                res.elapsed_ms = int((time.time() - t0) * 1000)
                return res
        ctx = Context(url=url, settings=self.s, fetcher=self.fetcher, page=page, depth=0)
        ctx.recurse = lambda u, ref: self._recurse(u, ref, 1)
        if page.error:
            res.notes.append(f"page fetch failed: {page.error}")
        elif filtered:
            pass
        elif page.status in (401, 403):
            ctx.signal("auth", f"page returned HTTP {page.status}")
        elif page.status and page.status >= 400:
            res.notes.append(f"page returned HTTP {page.status}")

        formats: list = []
        for ex in self.stages():
            t1 = time.time()
            rep = ExtractorReport(ex.name, "skipped")
            try:
                if not ex.applies(ctx):
                    rep.detail = "not applicable"
                    res.reports.append(rep)
                    continue
                found = ex.extract(ctx)
                rep.status, rep.found = ("ok" if found else "no_media"), len(found)
                formats = self._merge(formats, found)
            except Skip as e:
                rep.status, rep.detail = "skipped", str(e)
            except Exception as e:  # an adapter must never take the pipeline down
                rep.status, rep.detail = "error", f"{type(e).__name__}: {e}"[:300]
            rep.ms = int((time.time() - t1) * 1000)
            res.reports.append(rep)
            if rep.found:
                self._post(formats)
                if self.s.strategy == "first_success" and any(
                        _is_ok(f) and f.drm != "detected" for f in formats):
                    break
        self._post(formats)
        self._finish(res, formats, ctx, page)
        if filtered and not res.formats:
            res.status = Status.ERROR
        res.elapsed_ms = int((time.time() - t0) * 1000)
        return res

    # ------------------------------------------------------------------
    def _recurse(self, url: str, referer: str, depth: int) -> list:
        sub = Context(url=url, settings=self.s, fetcher=self.fetcher, depth=depth, referer=referer)
        sub.page = self.fetcher.get(url, headers={"Referer": referer})
        if sub.page.error or sub.page.status not in (200, 206):
            return []
        sub.recurse = lambda u, ref: self._recurse(u, ref, depth + 1)
        out = []
        for ex in (DirectExtractor(), HtmlExtractor(), YtdlpExtractor()):   # yt-dlp only for known embed hosts
            try:
                if ex.applies(sub):
                    out += ex.extract(sub)
            except Exception:
                continue
        for f in out:
            f.headers.setdefault("Referer", referer if f.url != url else url)
        return out

    def _merge(self, current: list, new: list) -> list:
        index = {f.key(): f for f in current}
        for f in new:
            ex = index.get(f.key())
            if ex is None:
                current.append(f)
                index[f.key()] = f
                continue
            for s in f.sources:
                if s not in ex.sources:
                    ex.sources.append(s)
            ex.reliability = max(ex.reliability, f.reliability)
            ex.played_in_browser = ex.played_in_browser or f.played_in_browser
            if f.quality_source == "browser-playback" or (not ex.height and f.height):
                ex.width, ex.height, ex.quality_source = f.width, f.height, f.quality_source
            for k, v in f.headers.items():
                ex.headers.setdefault(k, v)
        return current

    def _post(self, formats: list) -> None:
        self._expand_manifests(formats)
        for f in formats:
            if f.expires_at is None:
                f.expires_at, f.expiry_source = detect_expiry(f.url)
        if self.s.validate:
            validate_all(self.fetcher, formats, self.s.max_validate)

    def _expand_manifests(self, formats: list) -> None:
        for f in list(formats):
            if f.kind not in ("hls", "dash") or f.expanded:
                continue
            f.expanded = True
            r = self.fetcher.get(f.url, headers=f.headers, max_bytes=500_000)
            if r.status in (401, 403):
                f.auth, f.auth_detail = ("required" if r.status == 401 else "likely"), f"manifest HTTP {r.status}"
                continue
            if r.status != 200:
                continue
            info = parse_hls(r.text, r.url) if f.kind == "hls" else parse_dash(r.text, r.url)
            if not info.valid:
                f.note = (f.note + "; " if f.note else "") + "manifest did not parse"
                continue
            if f.kind == "hls" and info.variants and not info.drm_systems:
                # Encryption is declared per media playlist: inspect one variant playlist.
                vr = self.fetcher.get(info.variants[0].url, headers=f.headers, max_bytes=300_000)
                if vr.status == 200:
                    sub = parse_hls(vr.text, vr.url)
                    if sub.valid:
                        info.drm_systems, info.encrypted_clear_key = sub.drm_systems, sub.encrypted_clear_key
            if info.drm_systems:
                f.drm, f.drm_systems = "detected", info.drm_systems
            elif info.encrypted_clear_key:
                f.note = (f.note + "; " if f.note else "") + "AES-128 encrypted HLS (key served openly; not DRM)"
            if info.live:
                f.note = (f.note + "; " if f.note else "") + "live stream"
            if not info.variants:
                continue
            formats.remove(f)
            for v in info.variants:
                nf = MediaFormat(
                    url=v.url, kind=f.kind, container=f.container, width=v.width, height=v.height,
                    bitrate_kbps=v.bandwidth_kbps, fps=v.fps, codecs=v.codecs,
                    has_audio=(None if f.kind == "hls" and v.has_audio is None else
                               (False if f.kind == "dash" else v.has_audio)),
                    headers=dict(f.headers), sources=list(f.sources), reliability=f.reliability,
                    quality_source="manifest" if (v.height or v.width) else "unknown",
                    representation_id=v.rep_id, drm=f.drm, drm_systems=list(f.drm_systems),
                    note=f.note, expanded=True, played_in_browser=f.played_in_browser)
                if f.kind == "dash":
                    nf.note = (nf.note + "; " if nf.note else "") + \
                        "link is the DASH manifest; the player picks the representation"
                    nf.has_audio = None  # manifest also carries audio adaptation sets
                    nf.has_video = True
                if f.expires_at is not None:
                    nf.expires_at, nf.expiry_source = f.expires_at, f.expiry_source
                dup = next((x for x in formats if x.key() == nf.key()), None)
                if dup is None:
                    formats.append(nf)
                else:   # the same variant was also observed directly: keep that entry, add the manifest's facts
                    if not dup.height:
                        dup.width, dup.height, dup.quality_source = nf.width, nf.height, nf.quality_source
                    dup.bitrate_kbps = dup.bitrate_kbps or nf.bitrate_kbps
                    dup.codecs = dup.codecs or nf.codecs
                    dup.fps = dup.fps or nf.fps
                    dup.played_in_browser = dup.played_in_browser or nf.played_in_browser
                    for s in nf.sources:
                        if s not in dup.sources:
                            dup.sources.append(s)

    def _finish(self, res: ExtractionResult, formats: list, ctx: Context, page) -> None:
        for kind, detail in ctx.signals:
            if kind == "title" and not res.title:
                res.title = detail
        auth_signals = [d for k, d in ctx.signals if k == "auth"]
        drm_signals = [d for k, d in ctx.signals if k == "drm"]
        for f in formats:
            if f.played_in_browser:
                f.auth, f.auth_detail = "none", "played in a real browser without logging in"
            elif f.auth == "unknown" and f.validation and f.validation.ok:
                f.auth, f.auth_detail = "none", "media fetched without credentials"
            elif f.auth == "unknown" and auth_signals and not (f.validation and f.validation.ok):
                f.auth, f.auth_detail = "likely", auth_signals[0]
            confidence.score(f)
        formats.sort(key=lambda f: (-(f.rung or 0), -f.confidence, f.kind))
        res.formats = formats
        res.drm = ("detected" if any(f.drm == "detected" for f in formats) or drm_signals
                   else "none_detected")
        ok_formats = [f for f in formats if _is_ok(f) and f.drm != "detected"]
        if ok_formats:
            res.status = Status.SUCCESS
            res.auth = "none"
        elif formats and all(f.drm == "detected" for f in formats):
            res.status = Status.DRM_PROTECTED
        elif drm_signals and not formats:
            res.status = Status.DRM_PROTECTED
        elif auth_signals or any(f.auth in ("required", "likely") for f in formats):
            res.status = Status.AUTH_REQUIRED
            res.auth = "required" if any(f.auth == "required" for f in formats) else "likely"
            res.notes.append("Access appears to need a login or entitlement. This tool does not bypass "
                             "paywalls, age gates or access controls; supply your own authorised session "
                             "(headers/cookies) if you have legitimate access.")
        elif formats:
            res.status = Status.PARTIAL if self.s.validate else Status.PARTIAL
        elif page.error and not page.status:
            res.status = Status.ERROR
        else:
            res.status = Status.NO_MEDIA
        if res.status == Status.DRM_PROTECTED:
            res.notes.append("DRM detected. Links are reported for information only; this tool does not "
                             "circumvent DRM and the media will not play without a licence.")
        if res.auth == "unknown" and formats:
            res.auth = "likely" if auth_signals else "unknown"


def extract(url: str, quality: Optional[str] = None, **settings) -> ExtractionResult:
    return Pipeline(Settings(**settings)).run(url, quality)
