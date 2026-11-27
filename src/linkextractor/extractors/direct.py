from __future__ import annotations

from .base import Context, Extractor, kind_of, quality_hint


class DirectExtractor(Extractor):
    """The URL itself is a media file or a manifest."""
    name = "direct"
    reliability = 0.85

    def applies(self, ctx: Context) -> bool:
        return ctx.is_media_response

    def extract(self, ctx: Context) -> list:
        kind, container = kind_of(ctx.page.url, ctx.page.content_type)
        w, h = quality_hint(ctx.page.url)
        f = self.fmt(ctx.page.url, kind=kind, container=container, width=w, height=h,
                     has_audio=None if kind == "direct" else None)
        if h:
            f.quality_source = "url-hint"
        if ctx.page.content_type.startswith("audio/"):
            f.has_video = False
        return [f]
