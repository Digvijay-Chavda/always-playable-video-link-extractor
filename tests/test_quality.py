import pytest

from linkextractor.models import MediaFormat, Validation
from linkextractor import quality as q


def mk(h, w=None, ok=True, audio=True, drm="none_detected", conf=0.8):
    f = MediaFormat(url=f"http://x/{h}", height=h, width=w, has_audio=audio, drm=drm)
    f.validation = Validation(ok=ok) if ok is not None else None
    f.confidence = conf
    return f


@pytest.mark.parametrize("w,h,label", [(1920, 1080, "1080p"), (1920, 800, "1080p"), (1280, 720, "720p"),
                                       (854, 480, "480p"), (3840, 2160, "4K"), (4096, 2160, "4K"),
                                       (640, 360, "360p"), (7680, 4320, "8K"), (2560, 1440, "1440p"),
                                       (None, None, "unknown")])
def test_labels(w, h, label):
    assert q.label_for_rung(q.rung_for(q.effective_height(w, h))) == label


@pytest.mark.parametrize("text,expected", [("4k", 2160), ("4K", 2160), ("1080p", 1080), ("720", 720),
                                           ("best", "best"), ("worst", "worst"), ("hd", 720)])
def test_parse(text, expected):
    assert q.parse_request(text) == expected


def test_parse_invalid():
    with pytest.raises(ValueError):
        q.parse_request("potato")


def test_exact_selection():
    fs = [mk(480), mk(720), mk(1080), mk(2160)]
    s = q.select(fs, "720p")
    assert s.index == 1 and s.exact
    assert q.select(fs, "4k").format.height == 2160
    assert q.select(fs, "best").format.height == 2160
    assert q.select(fs, "worst").format.height == 480


def test_fallback_is_explained():
    fs = [mk(480), mk(1080)]
    s = q.select(fs, "720p")
    assert not s.exact and s.format.height == 480 and "720p not available" in s.reason


def test_prefers_playable_validated_over_video_only_higher():
    fs = [mk(720, audio=True), mk(2160, audio=False)]
    assert q.select(fs, "best").format.height == 720
    assert q.select(fs, "4k").format.height == 720          # falls back, doesn't hand out silent video


def test_failed_validation_not_chosen_when_alternative_exists():
    fs = [mk(720, ok=False), mk(720, ok=True)]
    assert q.select(fs, "720p").index == 1


def test_drm_never_selected():
    fs = [mk(1080, drm="detected")]
    s = q.select(fs, "best")
    assert s.format is None
    assert q.select([mk(1080, drm="detected"), mk(480)], "1080p").format.height == 480
