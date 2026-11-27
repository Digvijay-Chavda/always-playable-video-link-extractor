"""HLS and DASH manifest inspection, including DRM detection (detection only)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin

DRM_UUIDS = {
    "edef8ba9-79d6-4ace-a3c8-27dcd51d21ed": "widevine",
    "9a04f079-9840-4286-ab92-e65be0885f95": "playready",
    "94ce86fb-07ff-4f43-adb8-93d2fa968ca2": "fairplay",
    "1077efec-c0b2-4d02-ace3-3c1e52e2fb4b": "clearkey",
    "e2719d58-a985-b3c9-781a-b030af78d30e": "clearkey",
}


@dataclass
class Variant:
    url: str
    width: Optional[int] = None
    height: Optional[int] = None
    bandwidth_kbps: Optional[float] = None
    fps: Optional[float] = None
    codecs: Optional[str] = None
    has_audio: Optional[bool] = None
    rep_id: Optional[str] = None


@dataclass
class ManifestInfo:
    kind: str                                   # hls | dash
    variants: list = field(default_factory=list)
    drm_systems: list = field(default_factory=list)
    encrypted_clear_key: bool = False           # HLS AES-128 (key is fetchable; not DRM)
    live: bool = False
    valid: bool = True


def _attrs(line: str) -> dict:
    return {m.group(1).upper(): m.group(2).strip('"')
            for m in re.finditer(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line)}


def parse_hls(text: str, base_url: str) -> ManifestInfo:
    info = ManifestInfo("hls")
    if not text.lstrip().startswith("#EXTM3U"):
        info.valid = False
        return info
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    drm = set()
    for l in lines:
        if l.startswith("#EXT-X-KEY") or l.startswith("#EXT-X-SESSION-KEY"):
            a = _attrs(l.split(":", 1)[1] if ":" in l else "")
            method = a.get("METHOD", "NONE").upper()
            fmt = a.get("KEYFORMAT", "identity").lower()
            if method == "AES-128" and fmt == "identity":
                info.encrypted_clear_key = True
            elif method == "SAMPLE-AES-CTR" or method == "SAMPLE-AES" or fmt != "identity":
                if "widevine" in fmt or "edef8ba9" in fmt:
                    drm.add("widevine")
                elif "playready" in fmt or "microsoft" in fmt:
                    drm.add("playready")
                elif "streamingkeydelivery" in fmt or "fairplay" in fmt:
                    drm.add("fairplay")
                elif method != "NONE":
                    drm.add("sample-aes")
    info.drm_systems = sorted(drm)
    info.live = "#EXT-X-ENDLIST" not in text and "#EXT-X-STREAM-INF" not in text and "#EXTINF" in text
    i = 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("#EXT-X-STREAM-INF"):
            a = _attrs(l.split(":", 1)[1])
            uri = next((x for x in lines[i + 1:i + 3] if not x.startswith("#")), None)
            if uri:
                w = h = None
                if "RESOLUTION" in a and "x" in a["RESOLUTION"].lower():
                    try:
                        w, h = [int(x) for x in a["RESOLUTION"].lower().split("x")]
                    except ValueError:
                        pass
                bw = a.get("AVERAGE-BANDWIDTH") or a.get("BANDWIDTH")
                codecs = a.get("CODECS")
                audio = None
                if codecs:
                    audio = bool(re.search(r"mp4a|ac-3|ec-3|opus|flac|vorbis", codecs)) or ("AUDIO" in a)
                info.variants.append(Variant(
                    url=urljoin(base_url, uri), width=w, height=h,
                    bandwidth_kbps=round(int(bw) / 1000, 1) if bw and bw.isdigit() else None,
                    fps=float(a["FRAME-RATE"]) if a.get("FRAME-RATE", "").replace(".", "", 1).isdigit() else None,
                    codecs=codecs, has_audio=audio))
        i += 1
    return info


def parse_dash(text: str, base_url: str) -> ManifestInfo:
    info = ManifestInfo("dash")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        info.valid = False
        return info
    if not root.tag.endswith("MPD"):
        info.valid = False
        return info
    info.live = root.get("type") == "dynamic"
    drm = set()
    has_cenc = False

    def local(t):
        return t.rsplit("}", 1)[-1]

    def scan_protection(el):
        nonlocal has_cenc
        for cp in el:
            if local(cp.tag) != "ContentProtection":
                continue
            scheme = (cp.get("schemeIdUri") or "").lower()
            uuid = scheme.replace("urn:uuid:", "")
            if uuid in DRM_UUIDS:
                drm.add(DRM_UUIDS[uuid])
            elif "mp4protection" in scheme:
                has_cenc = True

    base = base_url
    for el in root.iter():
        if local(el.tag) == "BaseURL" and el.text and el.text.strip():
            base = urljoin(base_url, el.text.strip())
            break
    for aset in (e for e in root.iter() if local(e.tag) == "AdaptationSet"):
        scan_protection(aset)
        a_mime = aset.get("mimeType") or ""
        a_ct = aset.get("contentType") or ""
        for rep in (e for e in aset if local(e.tag) == "Representation"):
            scan_protection(rep)
            mime = rep.get("mimeType") or a_mime
            ctype = a_ct or mime.split("/")[0]
            if ctype != "video" and not mime.startswith("video"):
                continue
            h = rep.get("height") or aset.get("height")
            w = rep.get("width") or aset.get("width")
            bw = rep.get("bandwidth")
            fr = rep.get("frameRate") or aset.get("frameRate")
            fps = None
            if fr:
                try:
                    n, _, d = fr.partition("/")
                    fps = round(float(n) / float(d or 1), 2)
                except ValueError:
                    pass
            info.variants.append(Variant(
                url=base_url, width=int(w) if w and w.isdigit() else None,
                height=int(h) if h and h.isdigit() else None,
                bandwidth_kbps=round(int(bw) / 1000, 1) if bw and bw.isdigit() else None,
                fps=fps, codecs=rep.get("codecs") or aset.get("codecs"),
                has_audio=False, rep_id=rep.get("id")))
    info.drm_systems = sorted(drm)
    if has_cenc and not drm:
        info.drm_systems = ["cenc-unspecified"]
    return info
