"""HTTP fetching with SSRF checks on every redirect hop and bounded reads."""
from __future__ import annotations

import ssl
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter

try:
    import truststore
except ImportError:  # falls back to certifi's bundle
    truststore = None

from .safety import Blocked, check_url
from .settings import Settings

TEXTISH = ("text/", "json", "xml", "mpegurl", "javascript", "dash")


@dataclass
class Fetched:
    url: str                       # final URL after redirects
    status: Optional[int] = None
    headers: dict = field(default_factory=dict)   # lower-cased keys
    body: bytes = b""
    truncated: bool = False
    error: Optional[str] = None
    blocked: bool = False
    ms: int = 0

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def text(self) -> str:
        enc = "utf-8"
        ct = self.headers.get("content-type", "")
        if "charset=" in ct:
            enc = ct.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        return self.body.decode(enc, errors="replace")


class _SystemTrustAdapter(HTTPAdapter):
    """Verify TLS against the OS trust store (Windows/macOS), not just certifi's bundle.

    Fixes "unable to get local issuer certificate" behind corporate proxies / antivirus HTTPS
    scanning and on servers that omit intermediate certs. Verification stays ON.
    """

    def __init__(self, *a, **kw):
        self._ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        super().__init__(*a, **kw)

    def init_poolmanager(self, *a, **kw):
        kw["ssl_context"] = self._ctx
        super().init_poolmanager(*a, **kw)

    def proxy_manager_for(self, *a, **kw):
        kw["ssl_context"] = self._ctx
        return super().proxy_manager_for(*a, **kw)


class Fetcher:
    def __init__(self, settings: Settings):
        self.s = settings
        self.session = requests.Session()
        if settings.ca_bundle:
            self.session.verify = settings.ca_bundle
        elif truststore is not None:
            adapter = _SystemTrustAdapter()
            self.session.mount("https://", adapter)

    def _headers(self, extra: Optional[dict], use_settings: bool = True) -> dict:
        h = {"User-Agent": self.s.user_agent, "Accept": "*/*"}
        if use_settings:
            h.update(self.s.headers)
        if extra:
            h.update(extra)
        return h

    def get(self, url: str, headers: Optional[dict] = None, max_bytes: Optional[int] = None,
            byte_range: Optional[tuple] = None, sniff_only_binary: bool = True,
            use_settings_headers: bool = True) -> Fetched:
        """GET following redirects manually. Binary bodies are only sniffed (first 4 KiB)."""
        t0 = time.time()
        max_bytes = max_bytes or self.s.max_page_bytes
        hdrs = self._headers(headers, use_settings_headers)
        if byte_range:
            hdrs["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
        cur = url
        try:
            for _ in range(self.s.max_redirects + 1):
                check_url(cur, self.s.allow_private)
                r = self.session.get(cur, headers=hdrs, stream=True, allow_redirects=False,
                                     timeout=self.s.timeout)
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    cur = urljoin(cur, r.headers["location"])
                    r.close()
                    continue
                break
            else:
                return Fetched(cur, error="too many redirects", ms=int((time.time() - t0) * 1000))
            h = {k.lower(): v for k, v in r.headers.items()}
            ct = h.get("content-type", "").lower()
            limit = max_bytes if any(t in ct for t in TEXTISH) or not sniff_only_binary else 4096
            body = b""
            truncated = False
            for chunk in r.iter_content(8192):
                body += chunk
                if len(body) >= limit:
                    truncated = True
                    body = body[:limit]
                    break
            r.close()
            return Fetched(cur, r.status_code, h, body, truncated, ms=int((time.time() - t0) * 1000))
        except Blocked as e:
            return Fetched(cur, error=f"blocked: {e}", blocked=True, ms=int((time.time() - t0) * 1000))
        except requests.RequestException as e:
            return Fetched(cur, error=f"{type(e).__name__}: {e}", ms=int((time.time() - t0) * 1000))
