"""Confidence heuristic (documented in README; calibrated by `linkextractor bench`)."""
from __future__ import annotations

from .models import MediaFormat


def score(f: MediaFormat) -> None:
    c = f.reliability
    why = [f"base {c:.2f} from extractor reliability ({', '.join(f.sources) or 'n/a'})"]
    extra = min(0.10, 0.05 * (len(set(f.sources)) - 1))
    if extra:
        c += extra
        why.append(f"+{extra:.2f} confirmed by {len(set(f.sources))} independent extractors")
    v = f.validation
    if v is None:
        c = min(c, 0.6)
        why.append("not validated: capped at 0.60")
    elif v.ok:
        bump = 0.25 if v.signature_match else 0.10
        c += bump
        why.append(f"+{bump:.2f} validated reachable" + (" with matching media signature" if v.signature_match else ""))
        if v.portable is False:
            c -= 0.10
            why.append("-0.10 needs request headers; not portable")
    elif v.accessibility in ("auth_required", "forbidden"):
        c *= 0.3
        why.append("x0.3 access denied (login/entitlement likely required)")
    else:
        c *= 0.1
        why.append("x0.1 failed validation")
    if f.played_in_browser:
        # Strongest evidence there is: a real browser decoded frames from this link without a login.
        c = max(c, 0.6) + 0.15
        why.append("+0.15 played in a real browser (frames decoded)")
    if f.rung is None:
        c -= 0.05
        why.append("-0.05 quality unknown")
    if f.drm == "detected":
        c = min(c, 0.3)
        why.append("capped at 0.30: DRM-protected, not playable without a licence")
    f.confidence = max(0.0, min(1.0, c))
    f.confidence_reasons = why
