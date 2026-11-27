import json

from starlette.testclient import TestClient

from linkextractor.cli import main
from linkextractor.server import create_app
from linkextractor.settings import Settings


def test_cli_quality_prints_selected_link(server, capsys):
    rc = main(["extract", server + "/hls/master.m3u8", "-q", "720p", "--no-ytdlp", "--allow-private"])
    out = capsys.readouterr()
    assert rc == 0
    assert out.out.strip().splitlines()[-1].endswith("/hls/720/index.m3u8")
    assert "Selected 720p -> 720p" in out.err


def test_cli_4k_and_fallback(server, capsys):
    main([server + "/hls/master.m3u8", "-q", "4k", "--no-ytdlp", "--allow-private"])
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith("/hls/2160/index.m3u8")
    main([server + "/page/tags", "-q", "1080p", "--no-ytdlp", "--allow-private"])
    cap = capsys.readouterr()
    assert "1080p not available" in cap.err and cap.out.strip().splitlines()[-1].endswith("/v/720.mp4")


def test_cli_json(server, capsys):
    main(["extract", server + "/page/tags", "--json", "-q", "480p", "--no-ytdlp", "--allow-private"])
    d = json.loads(capsys.readouterr().out)
    assert d["selected"]["quality"] == "480p"


def test_cli_bad_quality(capsys):
    assert main(["extract", "http://x", "-q", "potato"]) == 2


def test_bench(server, tmp_path, capsys):
    f = tmp_path / "urls.txt"
    f.write_text("\n".join(server + p for p in ["/page/tags", "/hls/master.m3u8", "/page/dead", "/page/empty"]))
    out = tmp_path / "r.json"
    assert main(["bench", str(f), "-o", str(out), "--no-ytdlp", "--allow-private"]) == 0
    rep = json.loads(out.read_text())
    assert rep["urls"] == 4 and rep["success_rate"] == 0.5 and rep["status_counts"]["no_media"] == 1
    assert "html" in rep["per_extractor"] and rep["confidence_calibration"]


def test_server_api_and_selection_map(server):
    c = TestClient(create_app(Settings(allow_private=True, enable_ytdlp=False)))
    assert c.get("/").status_code == 200 and "Quality to copy" in c.get("/").text
    r = c.post("/api/extract", json={"url": server + "/hls/master.m3u8"})
    d = r.json()
    assert r.status_code == 200 and d["status"] == "success"
    idx = d["selections"]["720p"]["index"]
    assert d["formats"][idx]["quality"] == "720p"
    assert d["selections"]["4K"]["exact"] is True


def test_server_rejects_bad_input_and_ssrf(server):
    c = TestClient(create_app(Settings(enable_ytdlp=False)))   # allow_private False
    assert c.post("/api/extract", json={}).status_code == 400
    d = c.post("/api/extract", json={"url": server + "/v/720.mp4"}).json()
    assert d["status"] == "error"


def test_server_redacts_credentials(server):
    c = TestClient(create_app(Settings(allow_private=True, enable_ytdlp=False)))
    d = c.post("/api/extract", json={"url": server + "/page/tags",
                                     "headers": {"Cookie": "s=secret", "X-Evil": "1"}}).json()
    assert "secret" not in json.dumps(d)
