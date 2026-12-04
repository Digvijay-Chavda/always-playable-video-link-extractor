from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36 linkextractor/0.1")


@dataclass
class Settings:
    timeout: float = 12.0
    max_page_bytes: int = 2_000_000
    max_redirects: int = 5
    allow_private: bool = False         # SSRF guard: block loopback/private/link-local targets
    validate: bool = True
    max_validate: int = 16
    max_depth: int = 2                  # embedded-player (iframe) recursion
    max_iframes: int = 5
    strategy: str = "exhaustive"        # exhaustive | first_success
    enable_ytdlp: bool = True
    enable_browser: bool = False        # opt-in; headless Chromium inspection
    browser_wait_s: float = 12.0        # max time to let the page's own player start
    browser_channel: str = ""         # "", "msedge" or "chrome" (uses the installed browser; no download)
    user_agent: str = DEFAULT_UA
    headers: dict = field(default_factory=dict)   # caller-supplied headers (their own session/credentials)
    ca_bundle: str = ""                 # optional PEM path (e.g. corporate root CA); overrides system trust
    cookies_file: str = ""            # Netscape cookie file for the caller's own account (yt-dlp)
