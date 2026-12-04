from __future__ import annotations

import re

from .base import Context, Extractor, Skip, kind_of

AUTH_RX = re.compile(r"sign in|log ?in|login|private video|members[- ]only|age[- ]restrict|confirm your age|"
                     r"subscribers only|premium|account|authentication|cookies", re.I)
DRM_RX = re.compile(r"\bdrm\b|widevine|playready|fairplay|protected by", re.I)


EMBED_HOSTS = re.compile(
    r"^https?://(?:[\w-]+\.)*(?:youtube(?:-nocookie)?\.com/embed|player\.vimeo\.com|dailymotion\.com/embed|"
    r"fast\.wistia\.(?:net|com)|players\.brightcove\.net|cdn\.jwplayer\.com|content\.jwplatform\.com|"
    r"streamable\.com/e|play\.vidyard\.com|player\.twitch\.tv|ok\.ru/videoembed|rutube\.ru/play/embed|"
    r"vk\.com/video_ext|odysee\.com/\$/embed|rumble\.com/embed|bitchute\.com/embed|player\.kaltura|"
    r"video\.ibm\.com|fast\.wistia|loom\.com/embed|vimeo\.com/video|bilibili\.com/blackboard|tiktok\.com/embed)",
    re.I)


class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


class YtdlpExtractor(Extractor):
    """Integration with yt-dlp's 1000+ site extractors. Metadata only: nothing is downloaded."""
    name = "yt-dlp"
    reliability = 0.8

    def applies(self, ctx: Context) -> bool:
        try:
            import yt_dlp  # noqa: F401
        except ImportError:
            return False
        # top-level URL, or an embedded player on a host yt-dlp has a dedicated extractor for
        return ctx.settings.enable_ytdlp and (ctx.depth == 0 or bool(EMBED_HOSTS.search(ctx.url)))

    def extract(self, ctx: Context) -> list:
        import yt_dlp
        from yt_dlp.utils import DownloadError

        if not ctx.settings.ca_bundle:
            try:  # yt-dlp does its own TLS: verify against the OS trust store (verification stays on)
                import truststore
                truststore.inject_into_ssl()
            except ImportError:
                pass
        opts = {"logger": _Quiet(), "quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
                "socket_timeout": ctx.settings.timeout, "extract_flat": False,
                "ignoreerrors": False, "allow_unplayable_formats": False}
        if ctx.settings.ca_bundle:
            opts["ca_certs"] = ctx.settings.ca_bundle
        if ctx.settings.cookies_file:
            opts["cookiefile"] = ctx.settings.cookies_file
        if ctx.settings.headers:
            opts["http_headers"] = {"User-Agent": ctx.settings.user_agent, **ctx.settings.headers}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(ctx.url, download=False)
        except DownloadError as e:
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e))
            if "Unsupported URL" in msg:
                raise Skip("no yt-dlp extractor matches this URL")
            if DRM_RX.search(msg):
                ctx.signal("drm", msg[:200])
            if AUTH_RX.search(msg):
                ctx.signal("auth", msg[:200])
            raise RuntimeError(msg[:300])
        if not info:
            return []
        if info.get("_type") == "playlist" and info.get("entries"):
            info = next((e for e in info["entries"] if e), info)
        if info.get("title"):
            ctx.signal("title", str(info["title"])[:200])
        out = []
        fmts = info.get("formats") or ([info] if info.get("url") else [])
        for yf in fmts:
            url = yf.get("url")
            if not url or yf.get("vcodec") == "none":
                continue
            proto = (yf.get("protocol") or "").lower()
            if proto.startswith("m3u8"):
                kind, container = "hls", "m3u8"
            elif "dash" in proto and not yf.get("fragments"):
                kind, container = "dash", "mpd"
            elif yf.get("fragments") or "dash" in proto or proto in ("ism", "f4m"):
                continue  # fragment lists are not a single shareable link
            else:
                kind, container = kind_of(url)
                container = yf.get("ext") or container
            acodec = yf.get("acodec")
            f = self.fmt(url, kind=kind, container=container, width=yf.get("width"), height=yf.get("height"),
                         bitrate_kbps=yf.get("tbr"), fps=yf.get("fps"),
                         codecs=yf.get("vcodec") if yf.get("vcodec") not in (None, "none") else None,
                         has_audio=(acodec not in (None, "none")) if acodec is not None else None)
            f.quality_source = "extractor" if (yf.get("height") or yf.get("width")) else "unknown"
            f.headers = {k: v for k, v in (yf.get("http_headers") or {}).items()
                         if k.lower() in ("referer", "origin")}
            if yf.get("has_drm") or yf.get("drm"):
                f.drm = "detected"
                f.drm_systems = ["unspecified"]
            if yf.get("format_note"):
                f.note = str(yf["format_note"])
            f.expanded = kind == "hls"   # yt-dlp already lists HLS variants individually
            out.append(f)
        return out

