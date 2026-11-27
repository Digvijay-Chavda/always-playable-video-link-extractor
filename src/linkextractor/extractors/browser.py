from __future__ import annotations

from urllib.parse import urlsplit

from .base import Context, Extractor, kind_of, quality_hint


class BrowserExtractor(Extractor):
    """Opt-in headless-Chromium inspection of network requests made by a page's own player.

    It loads the page as an ordinary visitor and observes media requests. It does not click
    through age/consent gates, log in, solve CAPTCHAs, spoof fingerprints or touch DRM licences.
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

    def extract(self, ctx: Context) -> list:
        from playwright.sync_api import sync_playwright
        seen = {}

        def on_response(resp):
            try:
                ct = (resp.headers.get("content-type") or "").lower()
                url = resp.url
                kind, container = kind_of(url, ct)
                if (ct.startswith("video/") or "mpegurl" in ct or "dash+xml" in ct
                        or (container and kind != "direct") or (container in ("mp4", "webm") and resp.status in (200, 206))):
                    if urlsplit(url).scheme in ("http", "https") and url not in seen:
                        seen[url] = (kind, container, ct)
            except Exception:
                pass

        import os
        exe = "/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-sandbox"]}
            browser = p.chromium.launch(**kwargs) if not exe or not os.path.isfile(exe) else p.chromium.launch(executable_path=exe, **kwargs)
            try:
                context = browser.new_context(user_agent=ctx.settings.user_agent,
                                              extra_http_headers=ctx.settings.headers or None)
                page = context.new_page()
                page.on("response", on_response)
                page.goto(ctx.url, wait_until="domcontentloaded", timeout=int(ctx.settings.timeout * 1000))
                page.wait_for_timeout(int(ctx.settings.browser_wait_s * 1000))
            finally:
                browser.close()
        out = []
        for url, (kind, container, ct) in seen.items():
            w, h = quality_hint(url)
            f = self.fmt(url, kind=kind, container=container, width=w, height=h,
                         headers={"Referer": ctx.url})
            f.quality_source = "url-hint" if h else "unknown"
            f.note = "observed in page network traffic"
            out.append(f)
        return out
