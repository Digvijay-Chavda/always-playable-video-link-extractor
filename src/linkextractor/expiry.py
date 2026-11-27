"""Best-effort expiration detection from signed-URL parameters."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Optional, Tuple
from urllib.parse import parse_qs, urlsplit, unquote

EPOCH_PARAMS = ("expires", "expire", "exp", "expiry", "e", "validto", "st_exp", "ttl_at", "expires_at", "deadline")


def _plausible(ts: float) -> bool:
    now = time.time()
    return now - 5 * 365 * 86400 < ts < now + 20 * 365 * 86400


def detect_expiry(url: str) -> Tuple[Optional[float], str]:
    """Return (epoch_seconds | None, source). None means 'no expiry signal found' (unknown, not 'never')."""
    parts = urlsplit(url)
    qs = {k.lower(): v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
    # AWS SigV4 / CloudFront-style
    if "x-amz-expires" in qs and "x-amz-date" in qs:
        try:
            d = datetime.strptime(qs["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return d.timestamp() + int(qs["x-amz-expires"]), "url-param:X-Amz-Expires"
        except ValueError:
            pass
    for key in EPOCH_PARAMS:
        v = qs.get(key)
        if v and re.fullmatch(r"\d{10}(\.\d+)?", v) and _plausible(float(v)):
            return float(v), f"url-param:{key}"
        if v and re.fullmatch(r"\d{13}", v) and _plausible(int(v) / 1000):
            return int(v) / 1000, f"url-param:{key}"
    # Azure SAS: se=2026-12-01T00:00:00Z
    se = qs.get("se")
    if se:
        try:
            return datetime.fromisoformat(unquote(se).replace("Z", "+00:00")).timestamp(), "url-param:se"
        except ValueError:
            pass
    # Akamai-style hdnts / token containing exp=...
    for v in qs.values():
        m = re.search(r"(?:^|[~&])exp=(\d{10})", unquote(v))
        if m and _plausible(int(m.group(1))):
            return float(m.group(1)), "url-token:exp"
    m = re.search(r"/(?:exp|expires)/(\d{10})(?:/|$)", parts.path)
    if m and _plausible(int(m.group(1))):
        return float(m.group(1)), "url-path:expires"
    return None, "unknown"
