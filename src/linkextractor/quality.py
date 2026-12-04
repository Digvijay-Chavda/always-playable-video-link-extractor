"""Quality labelling and selection (480p / 720p / 1080p / 4K ...)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

# (rung height, label). Ordered high -> low.
RUNGS = [(4320, "8K"), (2160, "4K"), (1440, "1440p"), (1080, "1080p"), (720, "720p"),
         (480, "480p"), (360, "360p"), (240, "240p"), (144, "144p")]
LABEL_TO_RUNG = {label: h for h, label in RUNGS}
ALIASES = {"8k": 4320, "4k": 2160, "uhd": 2160, "2160": 2160, "2k": 1440, "qhd": 1440,
           "fhd": 1080, "hd": 720, "sd": 480}


def effective_height(width: Optional[int], height: Optional[int]) -> Optional[int]:
    """Height class of a frame. Uses width*9/16 so letterboxed 1920x800 still counts as 1080p."""
    cands = []
    if height:
        cands.append(int(height))
    if width:
        cands.append(round(int(width) * 9 / 16))
    return max(cands) if cands else None


def rung_for(height: Optional[int]) -> Optional[int]:
    if not height:
        return None
    for rung, _ in RUNGS:
        if height >= rung * 0.95:
            return rung
    return height  # below 144p: keep raw


def label_for_rung(rung: Optional[int]) -> str:
    if rung is None:
        return "unknown"
    return {h: l for h, l in RUNGS}.get(rung, f"{rung}p")


def parse_request(text: str):
    """'720p' / '4k' / '1080' / 'best' / 'worst' -> int rung | 'best' | 'worst'."""
    t = (text or "best").strip().lower()
    if t in ("best", "worst"):
        return t
    if t in ALIASES:
        return ALIASES[t]
    m = re.fullmatch(r"(\d{3,4})p?", t)
    if m:
        return int(m.group(1))
    raise ValueError(f"Unrecognised quality {text!r}; use e.g. 480p, 720p, 1080p, 4k, best, worst")


@dataclass
class Selection:
    index: Optional[int]          # index into the formats list passed in
    format: object                # MediaFormat or None
    requested: str
    exact: bool
    reason: str


def _tier(f) -> int:
    """Lower is better. 1: validated & playable alone, 2: unvalidated & playable alone, 3: rest."""
    played = getattr(f, "played_in_browser", False)
    ok = (f.validation is not None and f.validation.ok) or played
    failed = f.validation is not None and not f.validation.ok and not played
    if f.drm == "detected":
        return 9
    if f.playable_alone and ok:
        return 1
    if f.playable_alone and not failed:
        return 2
    return 3


def select(formats: Iterable, request: str = "best") -> Selection:
    """Pick the link to copy for a requested quality, explaining any fallback.

    Preference: validated + audio/video together > unvalidated > video-only/failed.
    DRM-protected formats are never auto-selected.
    """
    fmts = list(formats)
    target = parse_request(request)
    usable = [(i, f) for i, f in enumerate(fmts) if f.drm != "detected"]
    if not usable:
        return Selection(None, None, str(request), False, "no usable (non-DRM) formats")

    def rank(item):
        i, f = item
        return (f.confidence, f.bitrate_kbps or 0)

    def pick(tier: int, exact_only: bool):
        pool = [(i, f) for i, f in usable if _tier(f) == tier]
        if not pool:
            return None
        known = [(i, f) for i, f in pool if f.rung]
        if target == "best":
            if known:
                top = max(f.rung for _, f in known)
                return max((x for x in known if x[1].rung == top), key=rank), True
            return max(pool, key=rank), True
        if target == "worst":
            if known:
                low = min(f.rung for _, f in known)
                return max((x for x in known if x[1].rung == low), key=rank), True
            return min(pool, key=rank), True
        exact = [x for x in known if x[1].rung == target]
        if exact:
            return max(exact, key=rank), True
        if exact_only:
            return None
        lower = [x for x in known if x[1].rung < target]
        higher = [x for x in known if x[1].rung > target]
        if lower:
            top = max(f.rung for _, f in lower)
            return max((x for x in lower if x[1].rung == top), key=rank), False
        if higher:
            low = min(f.rung for _, f in higher)
            return max((x for x in higher if x[1].rung == low), key=rank), False
        return None

    # Links that play on their own (tiers 1-2) are preferred over video-only/failed ones (tier 3),
    # even when the latter match the requested quality exactly.
    for tiers in ((1, 2), (3,)):
        got = None
        for tier in tiers:                      # exact match first, in tier order
            got = pick(tier, True)
            if got:
                break
        if not got:
            for tier in tiers:                  # then nearest available
                got = pick(tier, False)
                if got:
                    break
        if got:
            (i, f), exact = got
            label = "best" if target == "best" else "worst" if target == "worst" else label_for_rung(rung_for(target))
            reason = _why(_tier(f), f)
            if not exact:
                reason = f"{label} not available; using {f.quality}. " + reason
            elif tiers == (1, 2):
                hidden = [x for x in usable if _tier(x[1]) == 3 and x[1].rung and target not in ("worst",)
                          and x[1].rung > f.rung and target == "best"]
                if hidden:
                    reason += f" (higher {hidden[0][1].quality} exists only as video-only)"
            return Selection(i, f, label, exact, reason)
    i, f = max(usable, key=rank)
    return Selection(i, f, str(request), False, "quality unknown for all formats; using highest-confidence link")


def _why(tier: int, f) -> str:
    if tier == 1:
        return "validated, plays on its own"
    if tier == 2:
        return "not validated"
    return "video-only or failed validation; may not play on its own"
