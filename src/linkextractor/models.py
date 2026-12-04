"""Data model: every format carries the full per-source report."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from . import quality as q

SENSITIVE_HEADERS = {"cookie", "authorization", "proxy-authorization"}


class Status(str, Enum):
    SUCCESS = "success"            # >=1 validated, non-DRM format
    PARTIAL = "partial"            # formats found but none validated as playable
    NO_MEDIA = "no_media"          # nothing found
    DRM_PROTECTED = "drm_protected"  # only DRM-protected media found
    AUTH_REQUIRED = "auth_required"  # access needs login/entitlement; nothing accessible
    ERROR = "error"                # fetch failed / blocked


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class Validation:
    ok: bool
    accessibility: str = "unknown"   # public | auth_required | forbidden | not_found | unreachable | blocked | unknown
    http_status: Optional[int] = None
    content_type: Optional[str] = None
    signature_match: Optional[bool] = None   # magic bytes agree with claimed container
    seekable: Optional[bool] = None          # Range requests honoured
    size_bytes: Optional[int] = None
    latency_ms: Optional[int] = None
    portable: Optional[bool] = None          # works without Referer/Cookie headers
    checks: list = field(default_factory=list)
    error: Optional[str] = None


@dataclass
class MediaFormat:
    url: str
    kind: str = "direct"                 # direct | hls | dash
    container: Optional[str] = None      # mp4, webm, m3u8, mpd ...
    width: Optional[int] = None
    height: Optional[int] = None
    bitrate_kbps: Optional[float] = None
    fps: Optional[float] = None
    codecs: Optional[str] = None
    has_video: bool = True
    has_audio: Optional[bool] = None     # None = unknown
    headers: dict = field(default_factory=dict)
    sources: list = field(default_factory=list)       # extractor names that found it
    quality_source: str = "unknown"      # manifest | extractor | markup | url-hint | unknown
    note: str = ""
    representation_id: Optional[str] = None   # DASH representation inside the manifest
    drm: str = "none_detected"           # none_detected | detected | unknown
    drm_systems: list = field(default_factory=list)
    auth: str = "unknown"                # none | required | likely | unknown
    auth_detail: str = ""
    expires_at: Optional[float] = None
    expiry_source: str = "unknown"
    validation: Optional[Validation] = None
    confidence: float = 0.0
    confidence_reasons: list = field(default_factory=list)
    played_in_browser: bool = False      # a real browser actually decoded frames from this link
    reliability: float = 0.5             # base reliability from the extractor (internal)
    expanded: bool = False               # manifest already expanded (internal)

    # ---- derived -------------------------------------------------------
    @property
    def rung(self) -> Optional[int]:
        return q.rung_for(q.effective_height(self.width, self.height))

    @property
    def quality(self) -> str:
        return q.label_for_rung(self.rung)

    @property
    def playable_alone(self) -> bool:
        return self.has_video and self.has_audio is not False

    @property
    def confidence_level(self) -> str:
        return "high" if self.confidence >= 0.8 else "medium" if self.confidence >= 0.5 else "low"

    def key(self) -> tuple:
        return (self.url, self.representation_id)

    def to_dict(self) -> dict:
        v = self.validation
        exp = self.expires_at
        return {
            "url": self.url,
            "kind": self.kind,
            "container": self.container,
            "quality": self.quality,
            "quality_source": self.quality_source,
            "width": self.width, "height": self.height,
            "bitrate_kbps": self.bitrate_kbps, "fps": self.fps, "codecs": self.codecs,
            "has_video": self.has_video, "has_audio": self.has_audio,
            "playable_alone": self.playable_alone,
            "representation_id": self.representation_id,
            "required_headers": {k: ("<redacted>" if k.lower() in SENSITIVE_HEADERS else val)
                                 for k, val in self.headers.items()
                                 if k.lower() in ("referer", "origin") or k.lower() in SENSITIVE_HEADERS},
            "sources": self.sources,
            "played_in_browser": self.played_in_browser,
            "note": self.note,
            "drm": self.drm, "drm_systems": self.drm_systems,
            "auth": {"required": self.auth, "detail": self.auth_detail},
            "expiration": {
                "expires_at": exp,
                "expires_in_s": None if exp is None else int(exp - time.time()),
                "source": self.expiry_source,
            },
            "validation": None if v is None else {
                "ok": v.ok, "accessibility": v.accessibility, "http_status": v.http_status,
                "content_type": v.content_type, "signature_match": v.signature_match,
                "seekable": v.seekable, "size_bytes": v.size_bytes, "latency_ms": v.latency_ms,
                "portable": v.portable, "error": v.error,
                "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in v.checks],
            },
            "confidence": round(self.confidence, 3),
            "confidence_level": self.confidence_level,
            "confidence_reasons": self.confidence_reasons,
        }


@dataclass
class ExtractorReport:
    name: str
    status: str            # ok | no_media | skipped | error
    found: int = 0
    ms: int = 0
    detail: str = ""


@dataclass
class ExtractionResult:
    source_url: str
    status: Status
    formats: list = field(default_factory=list)
    title: Optional[str] = None
    reports: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    auth: str = "unknown"
    drm: str = "none_detected"
    elapsed_ms: int = 0

    @property
    def confidence(self) -> float:
        return max((f.confidence for f in self.formats if f.drm != "detected"), default=0.0)

    def available_qualities(self) -> list:
        seen = []
        for f in sorted(self.formats, key=lambda f: -(f.rung or 0)):
            if f.quality not in seen:
                seen.append(f.quality)
        return seen

    def selections(self) -> dict:
        """Which link would be copied for each quality choice (drives the UI picker)."""
        out = {}
        for req in ["best", "4K", "1080p", "720p", "480p", "360p", "worst"]:
            s = q.select(self.formats, req)
            out[req] = {"index": s.index, "exact": s.exact, "reason": s.reason}
        return out

    def to_dict(self) -> dict:
        return {
            "source_url": self.source_url,
            "status": self.status.value,
            "title": self.title,
            "auth": self.auth,
            "drm": self.drm,
            "available_qualities": self.available_qualities(),
            "confidence": round(self.confidence, 3),
            "formats": [f.to_dict() for f in self.formats],
            "selections": self.selections(),
            "extractors": [r.__dict__ for r in self.reports],
            "notes": self.notes,
            "elapsed_ms": self.elapsed_ms,
        }
