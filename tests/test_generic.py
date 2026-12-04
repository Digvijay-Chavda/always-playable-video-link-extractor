"""Generic extraction: player configs, packed/base64 scripts, data-* attributes, oEmbed, filter pages,
and (when a browser is installed) real-browser network observation + playback evidence."""
import pytest

from linkextractor import Pipeline
from linkextractor.extractors import decode
from linkextractor.extractors.browser import BrowserExtractor
from linkextractor.models import Status
from linkextractor.settings import Settings

from conftest import pack


def urls(r):
    return {f.url for f in r.formats}


def test_jwplayer_style_config_with_labels(pipe, server):
    r = pipe.run(server + "/page/jwplayer")
    assert r.status == Status.SUCCESS
    by = {f.url.rsplit("/", 1)[-1]: f for f in r.formats}
    assert by["720.mp4"].height == 720 and by["480.mp4"].height == 480


def test_packed_javascript_is_unpacked(pipe, server):
    r = pipe.run(server + "/page/packed")
    assert any("/hls/" in u for u in urls(r))   # master is expanded into its per-quality playlists
    assert {"360p", "720p", "1080p"} <= set(r.available_qualities())
    assert r.status == Status.SUCCESS


def test_packer_roundtrip():
    js = 'var a={file:"https://cdn.example.org/v/1080.mp4"};'
    assert js in decode.unpack_packer(pack(js))[0]


def test_atob_payload_is_decoded(pipe, server):
    r = pipe.run(server + "/page/atob")
    assert any(u.endswith("/dash/manifest.mpd") for u in urls(r))


def test_data_attributes(pipe, server):
    r = pipe.run(server + "/page/datasrc")
    assert any(u.endswith("/hls/master.m3u8") or "/hls/" in u for u in urls(r))
    assert any(u.endswith("/v/clip.webm") for u in urls(r))


def test_oembed_discovery_follows_embedded_player(pipe, server):
    r = pipe.run(server + "/page/oembed")
    assert any(u.endswith("/v/hotlink.mp4") for u in urls(r))
    assert r.title == "Oembed clip" or r.title is None or "Oembed" in (r.title or "")


def test_network_filter_page_is_not_reported_as_login(pipe, server):
    r = pipe.run(server + "/page/filtered")
    assert r.status == Status.ERROR
    assert any("web filter" in n.lower() for n in r.notes)
    assert r.auth != "required"


# ---------------------------------------------------------------- real browser (skipped if none installed)
@pytest.fixture(scope="module")
def browser_pipe():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        with pw.sync_playwright() as p:
            BrowserExtractor()._launch(p, "").close()
    except Exception as e:  # no Edge/Chrome/Chromium available on this machine
        pytest.skip(f"no browser available: {e}")
    return Pipeline(Settings(allow_private=True, enable_ytdlp=False, enable_browser=True,
                             browser_wait_s=8, timeout=8))


def test_browser_finds_link_that_only_exists_after_javascript(browser_pipe, server):
    # Plain HTTP sees an empty page; the browser sees the player call /api/video then fetch an
    # extension-less manifest served as text/plain.
    plain = Pipeline(Settings(allow_private=True, enable_ytdlp=False)).run(server + "/page/spa")
    assert plain.status == Status.NO_MEDIA
    r = browser_pipe.run(server + "/page/spa")
    assert r.status == Status.SUCCESS
    assert any(f.url.endswith("/stream/abc") or f.url.endswith("/index.m3u8") for f in r.formats)
    assert {"360p", "720p", "1080p"} <= set(r.available_qualities())


def test_browser_playback_is_recorded_as_evidence(browser_pipe, server):
    r = browser_pipe.run(server + "/page/play")
    assert r.status == Status.SUCCESS
    played = [f for f in r.formats if f.played_in_browser]
    assert played, "the page's <video> decoded frames, so its stream must be flagged as played"
    assert all(f.auth == "none" for f in played)
    assert any("played in a real browser" in " ".join(f.confidence_reasons) for f in played)


def test_browser_requests_still_go_through_the_ssrf_guard(server):
    pytest.importorskip("playwright.sync_api")
    # allow_private=False: the browser must not be able to reach the loopback fixture server.
    p = Pipeline(Settings(allow_private=False, enable_ytdlp=False, enable_browser=True, browser_wait_s=2, timeout=4))
    r = p.run(server + "/page/spa")
    assert r.status != Status.SUCCESS
