import time

from linkextractor.models import Status


def quals(res):
    return sorted({f.quality for f in res.formats})


def test_direct_mp4(pipe, server):
    r = pipe.run(server + "/v/720.mp4")
    assert r.status == Status.SUCCESS
    f = r.formats[0]
    assert f.kind == "direct" and f.container == "mp4"
    assert f.validation.ok and f.validation.seekable and f.validation.signature_match
    assert f.quality == "unknown"   # no resolution evidence in a bare URL: never guessed
    assert f.auth == "none" and f.drm == "none_detected"


def test_direct_after_redirect(pipe, server):
    r = pipe.run(server + "/redirect")
    assert r.status == Status.SUCCESS and r.formats[0].url.endswith("/v/720.mp4")


def test_html_video_tags_quality(pipe, server):
    r = pipe.run(server + "/page/tags")
    assert r.status == Status.SUCCESS
    assert {"720p", "480p"} <= set(quals(r))
    assert r.title == "Tag page"
    assert all("html" in f.sources for f in r.formats)


def test_og_video_with_dimensions(pipe, server):
    r = pipe.run(server + "/page/meta")
    assert r.formats[0].quality == "1080p" and r.formats[0].quality_source == "markup"


def test_script_scan_expands_hls_and_dash(pipe, server):
    r = pipe.run(server + "/page/script")
    kinds = {f.kind for f in r.formats}
    assert kinds == {"hls", "dash"}
    assert {"360p", "720p", "1080p", "4K"} <= set(quals(r))
    hls4k = next(f for f in r.formats if f.kind == "hls" and f.quality == "4K")
    assert hls4k.quality_source == "manifest" and hls4k.validation.ok


def test_jsonld(pipe, server):
    r = pipe.run(server + "/page/jsonld")
    assert r.formats[0].quality == "720p"
    assert "html" in r.formats[0].sources


def test_hls_master_direct(pipe, server):
    r = pipe.run(server + "/hls/master.m3u8")
    assert r.status == Status.SUCCESS
    assert quals(r) == ["1080p", "360p", "4K", "720p"]


def test_hls_drm_detected_not_circumvented(pipe, server):
    r = pipe.run(server + "/hls/drm.m3u8")
    assert r.status == Status.DRM_PROTECTED
    assert r.drm == "detected"
    assert r.formats[0].validation is None      # never probed/downloaded
    assert r.formats[0].confidence <= 0.3
    assert any("circumvent" in n for n in r.notes)


def test_dash_drm(pipe, server):
    r = pipe.run(server + "/dash/drm.mpd")
    assert r.status == Status.DRM_PROTECTED
    assert "widevine" in r.formats[0].drm_systems


def test_dash_representations(pipe, server):
    r = pipe.run(server + "/dash/manifest.mpd")
    assert r.status == Status.SUCCESS
    assert quals(r) == ["1080p", "720p"]
    assert all(f.kind == "dash" and "manifest" in f.note for f in r.formats)


def test_embedded_player_and_portability(pipe, server):
    r = pipe.run(server + "/page/embed")
    assert r.status == Status.SUCCESS
    f = r.formats[0]
    assert f.url.endswith("/v/hotlink.mp4")
    assert f.headers["Referer"].startswith(server)
    assert f.validation.ok and f.validation.portable is False
    assert f.confidence_level != "high"


def test_expiry_detected(pipe, server):
    r = pipe.run(server + "/page/signed")
    f = r.formats[0]
    assert f.expiry_source == "url-param:expires"
    assert 3500 < f.expires_at - time.time() <= 3600


def test_unsigned_expiry_unknown(pipe, server):
    r = pipe.run(server + "/v/720.mp4")
    assert r.formats[0].expires_at is None and r.formats[0].expiry_source == "unknown"


def test_forbidden_media_is_auth(pipe, server):
    r = pipe.run(server + "/page/private")
    assert r.status == Status.AUTH_REQUIRED
    f = r.formats[0]
    assert f.validation.accessibility == "forbidden" and f.auth == "likely"
    assert f.confidence < 0.3


def test_dead_link(pipe, server):
    r = pipe.run(server + "/page/dead")
    assert r.status == Status.PARTIAL
    assert r.formats[0].validation.accessibility == "not_found" and not r.formats[0].validation.ok


def test_html_masquerading_as_video_fails_validation(pipe, server):
    r = pipe.run(server + "/page/fake")
    assert not r.formats[0].validation.ok
    assert r.formats[0].validation.signature_match is False


def test_login_page(pipe, server):
    r = pipe.run(server + "/page/login")
    assert r.status == Status.AUTH_REQUIRED and r.auth in ("likely", "required")


def test_no_media(pipe, server):
    assert pipe.run(server + "/page/empty").status == Status.NO_MEDIA


def test_unreachable(pipe):
    r = pipe.run("http://127.0.0.1:9/x")
    assert r.status == Status.ERROR


def test_ssrf_blocked_by_default(server):
    from linkextractor import Pipeline
    from linkextractor.settings import Settings
    r = Pipeline(Settings(enable_ytdlp=False)).run(server + "/v/720.mp4")
    assert r.status == Status.ERROR and "blocked" in r.notes[0]
    assert Pipeline(Settings(enable_ytdlp=False)).run("file:///etc/passwd").status == Status.ERROR
    assert Pipeline(Settings(enable_ytdlp=False)).run("http://169.254.169.254/latest").status == Status.ERROR


def test_custom_adapter_registry(pipe, server):
    from linkextractor.extractors.adapters import Adapter, register, unregister

    @register
    class Local(Adapter):
        name = "local-test"
        hosts = ("127.0.0.1",)

        def extract(self, ctx):
            return [self.fmt(server + "/v/480.mp4", kind="direct", container="mp4", height=480)]

    try:
        r = pipe.run(server + "/page/empty")
        assert r.status == Status.SUCCESS
        assert r.formats[0].sources == ["local-test"]
    finally:
        unregister(Local)


def test_broken_adapter_does_not_break_pipeline(pipe, server):
    from linkextractor.extractors.adapters import Adapter, register, unregister

    @register
    class Boom(Adapter):
        name = "boom"
        hosts = ("127.0.0.1",)

        def extract(self, ctx):
            raise RuntimeError("kaboom")

    try:
        r = pipe.run(server + "/page/tags")
        assert r.status == Status.SUCCESS
        assert any(x.name == "boom" and x.status == "error" for x in r.reports)
    finally:
        unregister(Boom)


def test_first_success_strategy_stops_early(server):
    from linkextractor import Pipeline
    from linkextractor.settings import Settings
    p = Pipeline(Settings(allow_private=True, enable_ytdlp=False, strategy="first_success"))
    r = p.run(server + "/v/720.mp4")
    assert r.status == Status.SUCCESS
    assert [x.name for x in r.reports if x.status != "skipped"][-1] == "direct"


def test_to_dict_shape_has_every_required_report_field(pipe, server):
    d = pipe.run(server + "/page/script").to_dict()
    assert {"status", "available_qualities", "auth", "drm", "confidence", "extractors", "selections"} <= set(d)
    f = d["formats"][0]
    for k in ("container", "quality", "expiration", "drm", "auth", "validation", "confidence", "confidence_level"):
        assert k in f
    for k in ("accessibility", "ok", "http_status"):
        assert k in f["validation"]
