import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 4000
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 4000

MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.4d401e,mp4a.40.2"
360/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1280x720,CODECS="avc1.4d401f,mp4a.40.2"
720/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,CODECS="avc1.640028,mp4a.40.2"
1080/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=15000000,RESOLUTION=3840x2160,CODECS="hvc1.2.4.L150,mp4a.40.2"
2160/index.m3u8
"""
MEDIA_PL = "#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nseg0.ts\n#EXT-X-ENDLIST\n"
DRM_MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1280x720
drm/index.m3u8
"""
DRM_PL = ('#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://x",KEYFORMAT="com.apple.streamingkeydelivery",'
          'KEYFORMATVERSIONS="1"\n#EXTINF:4,\nseg0.ts\n#EXT-X-ENDLIST\n')
MPD = """<?xml version="1.0"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static"><Period>
<AdaptationSet mimeType="video/mp4"><Representation id="v1" bandwidth="1000000" width="1280" height="720" codecs="avc1"/>
<Representation id="v2" bandwidth="4000000" width="1920" height="1080" codecs="avc1"/></AdaptationSet>
<AdaptationSet mimeType="audio/mp4"><Representation id="a1" bandwidth="128000"/></AdaptationSet>
</Period></MPD>"""
MPD_DRM = MPD.replace('<AdaptationSet mimeType="video/mp4">',
    '<AdaptationSet mimeType="video/mp4"><ContentProtection schemeIdUri="urn:uuid:EDEF8BA9-79D6-4ACE-A3C8-27DCD51D21ED"/>')


def pack(js: str) -> str:
    """Minimal Dean Edwards p.a.c.k.e.r. so we can test the unpacker against real packed output."""
    import re
    from linkextractor.extractors.decode import _to_base
    words = list(dict.fromkeys(re.findall(r"\b\w+\b", js)))
    table = {w: _to_base(i, 62) for i, w in enumerate(words)}
    payload = re.sub(r"\b\w+\b", lambda m: table[m.group(0)], js).replace("\\", "\\\\").replace("'", "\\'")
    return ("eval(function(p,a,c,k,e,d){while(c--)if(k[c])p=p.replace(new RegExp('\\\\b'+c.toString(a)+'\\\\b','g'),k[c]);"
            f"return p}}('{payload}',62,{len(words)},'{'|'.join(words)}'.split('|'),0,{{}}))")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, status, body=b"", ctype="text/html", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _media(self, data, ctype):
        rng = self.headers.get("Range")
        if rng:
            a, _, b = rng.replace("bytes=", "").partition("-")
            a, b = int(a), min(int(b or len(data) - 1), len(data) - 1)
            self._send(206, data[a:b + 1], ctype, {"Content-Range": f"bytes {a}-{b}/{len(data)}", "Accept-Ranges": "bytes"})
        else:
            self._send(200, data, ctype, {"Accept-Ranges": "bytes"})

    def do_GET(self):
        p = self.path.split("?")[0]
        base = f"http://{self.headers['Host']}"
        if p in ("/v/720.mp4", "/v/1080.mp4", "/v/480.mp4"):
            return self._media(MP4, "video/mp4")
        if p == "/v/clip.webm":
            return self._media(WEBM, "video/webm")
        if p == "/v/fake.mp4":     # claims mp4, serves an HTML error page
            return self._send(200, b"<!doctype html><html>nope</html>", "video/mp4")
        if p == "/v/private.mp4":
            return self._send(403, b"forbidden", "text/plain")
        if p == "/v/gone.mp4":
            return self._send(404, b"gone", "text/plain")
        if p == "/v/hotlink.mp4":
            if self.headers.get("Referer", "").startswith(base):
                return self._media(MP4, "video/mp4")
            return self._send(403, b"hotlink", "text/plain")
        if p == "/hls/master.m3u8":
            return self._send(200, MASTER.encode(), "application/vnd.apple.mpegurl")
        if p == "/hls/media.m3u8":
            return self._send(200, MEDIA_PL.encode(), "application/vnd.apple.mpegurl")
        if p.startswith("/hls/") and p.endswith("index.m3u8"):
            if "drm" in p:
                return self._send(200, DRM_PL.encode(), "application/vnd.apple.mpegurl")
            return self._send(200, MEDIA_PL.encode(), "application/vnd.apple.mpegurl")
        if p == "/hls/seg0.ts":
            return self._media(b"\x47" + b"\x00" * 187 + b"\x47" + b"\x00" * 400, "video/mp2t")
        if p.startswith("/hls/") and p.endswith("seg0.ts"):
            return self._media(b"\x47" + b"\x00" * 187 + b"\x47" + b"\x00" * 400, "video/mp2t")
        if p == "/hls/drm.m3u8":
            return self._send(200, DRM_MASTER.encode(), "application/vnd.apple.mpegurl")
        if p == "/dash/manifest.mpd":
            return self._send(200, MPD.encode(), "application/dash+xml")
        if p == "/dash/drm.mpd":
            return self._send(200, MPD_DRM.encode(), "application/dash+xml")
        if p == "/page/tags":
            html = f"""<html><head><title>Tag page</title></head><body>
            <video><source src="/v/720.mp4" type="video/mp4" res="720">
            <source src="/v/480.mp4" type="video/mp4" label="480p"></video></body></html>"""
            return self._send(200, html.encode())
        if p == "/page/meta":
            html = f"""<html><head><meta property="og:video" content="{base}/v/1080.mp4">
            <meta property="og:video:width" content="1920"><meta property="og:video:height" content="1080"></head></html>"""
            return self._send(200, html.encode())
        if p == "/page/script":
            html = f"""<html><script>var cfg={{"hls":"{base}\\/hls\\/master.m3u8","dash":"{base}\\/dash\\/manifest.mpd"}};</script></html>"""
            return self._send(200, html.encode())
        if p == "/page/jsonld":
            d = {"@context": "https://schema.org", "@type": "VideoObject", "contentUrl": f"{base}/v/720.mp4", "height": 720}
            return self._send(200, f'<html><script type="application/ld+json">{json.dumps(d)}</script></html>'.encode())
        if p == "/page/embed":
            return self._send(200, f'<html><iframe src="{base}/player/embed"></iframe></html>'.encode())
        if p == "/player/embed":
            return self._send(200, f'<html><video src="{base}/v/hotlink.mp4"></video></html>'.encode())
        if p == "/page/signed":
            exp = int(time.time()) + 3600
            return self._send(200, f'<html><video src="{base}/v/720.mp4?expires={exp}&sig=abc"></video></html>'.encode())
        if p == "/page/login":
            return self._send(401, b"login required", "text/html")
        if p == "/page/empty":
            return self._send(200, b"<html><p>No video here</p></html>")
        if p == "/page/dead":
            return self._send(200, f'<html><video src="{base}/v/gone.mp4"></video></html>'.encode())
        if p == "/page/private":
            return self._send(200, f'<html><video src="{base}/v/private.mp4"></video></html>'.encode())
        if p == "/page/fake":
            return self._send(200, f'<html><video src="{base}/v/fake.mp4"></video></html>'.encode())
        if p == "/page/jwplayer":
            html = ('<html><script>jwplayer("p").setup({sources:[{file:"/v/720.mp4",label:"720p"},'
                    '{file:"/v/480.mp4",label:"480"}]});</script></html>')
            return self._send(200, html.encode())
        if p == "/page/packed":
            return self._send(200, f"<html><script>{pack(f'var cfg={{file:\"{base}/hls/master.m3u8\"}};')}</script></html>".encode())
        if p == "/page/atob":
            import base64
            b = base64.b64encode(f"{base}/dash/manifest.mpd".encode()).decode()
            return self._send(200, f'<html><script>var u=atob("{b}");</script></html>'.encode())
        if p == "/page/datasrc":
            html = ("<html><div data-setup='{\"sources\":[{\"src\":\"/hls/master.m3u8\"}]}'></div>"
                    "<div data-video=\"/v/clip.webm\"></div></html>")
            return self._send(200, html.encode())
        if p == "/page/oembed":
            return self._send(200, (f'<html><head><link rel="alternate" type="application/json+oembed" '
                                    f'href="/oembed.json"></head></html>').encode())
        if p == "/oembed.json":
            d = {"type": "video", "title": "Oembed clip", "html": f'<iframe src="{base}/player/embed"></iframe>'}
            return self._send(200, json.dumps(d).encode(), "application/json")
        if p == "/page/filtered":
            return self._send(403, (b"<html><head><title>Web Filter Violation</title></head><body>"
                                    b"<h1>FortiGuard Intrusion Prevention - Access Blocked</h1></body></html>"))
        # --- pages that need a real browser: the link only exists after JavaScript runs ---
        if p == "/page/spa":
            html = """<html><body><script>
            fetch('/api/video').then(r => r.json()).then(j => fetch(j.stream));
            </script></body></html>"""
            return self._send(200, html.encode())
        if p == "/api/video":
            return self._send(200, json.dumps({"stream": f"{base}/stream/abc"}).encode(), "application/json")
        if p == "/stream/abc":   # extension-less HLS manifest served as text/plain
            absolute = MASTER.replace("\n3", "\n/hls/3").replace("\n7", "\n/hls/7").replace("\n1", "\n/hls/1") \
                             .replace("\n2", "\n/hls/2")
            return self._send(200, absolute.encode(), "text/plain")
        if p == "/page/play":
            html = """<html><body><video id="v" muted playsinline></video><script>
            fetch('/hls/master.m3u8');
            const c = document.createElement('canvas'); c.width = 320; c.height = 180;
            const x = c.getContext('2d'); let n = 0;
            const iv = setInterval(() => { x.fillStyle = 'hsl(' + (n++ * 9 % 360) + ',80%,50%)'; x.fillRect(0, 0, 320, 180); }, 40);
            const rec = new MediaRecorder(c.captureStream(25), {mimeType: 'video/webm'});
            const parts = []; rec.ondataavailable = e => parts.push(e.data);
            rec.onstop = () => { clearInterval(iv);
              const v = document.getElementById('v'); v.loop = true;
              v.src = URL.createObjectURL(new Blob(parts, {type: 'video/webm'})); v.play(); };
            rec.start(); setTimeout(() => rec.stop(), 1500);
            </script></body></html>"""
            return self._send(200, html.encode())
        if p == "/redirect":
            return self._send(302, b"", "text/plain", {"Location": "/v/720.mp4"})
        return self._send(404, b"not found", "text/plain")

    do_HEAD = do_GET


@pytest.fixture(scope="session")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def pipe():
    from linkextractor import Pipeline
    from linkextractor.settings import Settings
    return Pipeline(Settings(allow_private=True, enable_ytdlp=False, timeout=5))
