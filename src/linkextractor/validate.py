"""Validation: is the link reachable, does the content match its claimed type, is it seekable,
and does it work without special headers (portable)?"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from .fetch import Fetcher, Fetched
from .manifests import parse_dash, parse_hls
from .models import Check, MediaFormat, Validation

PORTABLE_BLOCKERS = {"referer", "origin", "cookie", "authorization"}


def _sniff(body: bytes) -> Optional[str]:
    if len(body) >= 8 and body[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"styp"):
        return "mp4"
    if body.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm/mkv"
    if body.lstrip()[:7] == b"#EXTM3U":
        return "hls"
    head = body.lstrip()[:400]
    if head.startswith(b"<?xml") or head.startswith(b"<MPD"):
        return "dash" if b"<MPD" in body[:2000] else "xml"
    if body[:3] == b"ID3" or body[:4] == b"OggS" or body[:3] == b"FLV":
        return "other-media"
    if body[:1] == b"\x47" and len(body) > 188 and body[188:189] == b"\x47":
        return "mpegts"
    if head[:15].lower().startswith((b"<!doctype html", b"<html")):
        return "html"
    return None


def _expected(f: MediaFormat) -> set:
    if f.kind == "hls":
        return {"hls"}
    if f.kind == "dash":
        return {"dash"}
    c = (f.container or "").lower()
    if c in ("mp4", "m4v", "mov", "m4a"):
        return {"mp4"}
    if c in ("webm", "mkv"):
        return {"webm/mkv"}
    if c == "ts":
        return {"mpegts"}
    return {"mp4", "webm/mkv", "other-media", "mpegts"}


def _accessibility(status: Optional[int], err: Optional[str], blocked: bool) -> str:
    if blocked:
        return "blocked"
    if status is None:
        return "unreachable"
    if status in (200, 206):
        return "public"
    if status == 401:
        return "auth_required"
    if status == 403:
        return "forbidden"
    if status in (404, 410):
        return "not_found"
    return "unreachable"


def _probe(fetcher: Fetcher, f: MediaFormat, headers: dict) -> Fetched:
    return fetcher.get(f.url, headers=headers, max_bytes=4096, byte_range=(0, 4095), sniff_only_binary=True)


def validate_format(fetcher: Fetcher, f: MediaFormat) -> Validation:
    t0 = time.time()
    r = _probe(fetcher, f, f.headers)
    status = r.status
    acc = _accessibility(status, r.error, r.blocked)
    v = Validation(ok=False, accessibility=acc, http_status=status, content_type=r.content_type or None,
                   error=r.error)
    reachable = status in (200, 206)
    v.checks.append(Check("reachable", reachable, f"HTTP {status}" if status else (r.error or "no response")))
    if not reachable:
        v.latency_ms = int((time.time() - t0) * 1000)
        if acc in ("auth_required", "forbidden"):
            f.auth = "required" if acc == "auth_required" else "likely"
            f.auth_detail = f"HTTP {status} when fetching media"
        return v
    # content verification
    sig = _sniff(r.body)
    expected = _expected(f)
    if sig == "html":
        v.signature_match = False
        v.checks.append(Check("content_type", False, "server returned an HTML page, not media"))
    elif sig is None:
        v.signature_match = None
        v.checks.append(Check("content_type", True, f"unrecognised signature; Content-Type={r.content_type}"))
    else:
        v.signature_match = sig in expected
        v.checks.append(Check("content_type", bool(v.signature_match), f"detected {sig}, expected {sorted(expected)}"))
    # seekability / size
    cr = r.headers.get("content-range", "")
    m = re.search(r"/(\d+)$", cr)
    if m:
        v.size_bytes = int(m.group(1))
    elif r.headers.get("content-length", "").isdigit() and status == 200 and not r.truncated:
        v.size_bytes = int(r.headers["content-length"])
    elif r.headers.get("content-length", "").isdigit() and status == 200:
        v.size_bytes = int(r.headers["content-length"])
    v.seekable = status == 206 or r.headers.get("accept-ranges", "").lower() == "bytes"
    v.checks.append(Check("seekable", bool(v.seekable), "Range requests honoured" if v.seekable else "no Range support"))
    # manifest deep check
    manifest_ok = True
    if f.kind in ("hls", "dash"):
        full = fetcher.get(f.url, headers=f.headers, max_bytes=500_000)
        text = full.text if full.status == 200 else ""
        info = parse_hls(text, f.url) if f.kind == "hls" else parse_dash(text, f.url)
        manifest_ok = info.valid
        v.checks.append(Check("manifest_parses", info.valid, f"{len(info.variants)} variants"))
        if info.valid and f.kind == "hls" and not info.variants:
            seg = next((l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")), None)
            if seg:
                from urllib.parse import urljoin
                s = fetcher.get(urljoin(f.url, seg), headers=f.headers, max_bytes=4096, byte_range=(0, 1023))
                seg_ok = s.status in (200, 206)
                v.checks.append(Check("first_segment_reachable", seg_ok, f"HTTP {s.status}"))
                manifest_ok = manifest_ok and seg_ok
    v.ok = bool(reachable and v.signature_match is not False and manifest_ok)
    # portability: does it still work without Referer/Cookie/etc.?
    needs = {k: val for k, val in f.headers.items() if k.lower() in PORTABLE_BLOCKERS}
    if v.ok and needs:
        bare = {k: val for k, val in f.headers.items() if k.lower() not in PORTABLE_BLOCKERS}
        r2 = fetcher.get(f.url, headers=bare, max_bytes=4096, byte_range=(0, 1023), use_settings_headers=False)
        v.portable = r2.status in (200, 206) and _sniff(r2.body) != "html"
        v.checks.append(Check("portable", bool(v.portable),
                              "works without Referer/Cookie headers" if v.portable else
                              "needs the page's Referer/Cookie headers; link may 403 when opened elsewhere"))
    elif v.ok:
        v.portable = True
    v.latency_ms = int((time.time() - t0) * 1000)
    return v


def validate_all(fetcher: Fetcher, formats: list, limit: int) -> None:
    todo = [f for f in formats if f.validation is None and f.drm != "detected"][:limit]
    if not todo:
        return
    with ThreadPoolExecutor(max_workers=min(8, len(todo))) as ex:
        for f, v in zip(todo, ex.map(lambda x: validate_format(fetcher, x), todo)):
            f.validation = v
