from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

from . import quality as q
from .bench import dump, run_bench
from .pipeline import Pipeline
from .settings import Settings


def _copy(text: str) -> bool:
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"], ["clip"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode(), check=True, timeout=5)
                return True
            except Exception:
                continue
    return False


def _fmt_exp(f) -> str:
    if f.expires_at is None:
        return "unknown"
    import time
    s = int(f.expires_at - time.time())
    return "expired" if s <= 0 else f"{s // 3600}h{(s % 3600) // 60:02d}m"


def build_settings(a) -> Settings:
    headers = {}
    for h in a.header or []:
        k, _, v = h.partition(":")
        headers[k.strip()] = v.strip()
    return Settings(allow_private=a.allow_private, validate=not a.no_validate, enable_ytdlp=not a.no_ytdlp,
                    enable_browser=a.browser, strategy="first_success" if a.fast else "exhaustive",
                    timeout=a.timeout, headers=headers, cookies_file=a.cookies or "",
                    browser_channel=a.browser_channel or "", browser_wait_s=a.browser_wait)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="linkextractor", description="Extract, validate and pick media links.")
    sub = ap.add_subparsers(dest="cmd")
    ex = sub.add_parser("extract", help="extract links from a URL (default command)")
    ex.add_argument("url")
    ex.add_argument("-q", "--quality", help="480p | 720p | 1080p | 4k | best | worst: choose the link to copy")
    ex.add_argument("-c", "--copy", action="store_true", help="copy the selected link to the clipboard")
    ex.add_argument("--json", action="store_true", help="full machine-readable report")
    bn = sub.add_parser("bench", help="measure reliability over a file of URLs (one per line)")
    bn.add_argument("file")
    bn.add_argument("-o", "--out")
    srv = sub.add_parser("serve", help="run the web UI / API")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)
    for p in (ex, bn):
        p.add_argument("--no-validate", action="store_true")
        p.add_argument("--no-ytdlp", action="store_true")
        p.add_argument("--browser", action="store_true", help="enable headless-browser inspection (needs playwright)")
        p.add_argument("--browser-channel", choices=["msedge", "chrome"],
                       help="use the installed Edge/Chrome for --browser (default: auto-detect, no download needed)")
        p.add_argument("--browser-wait", type=float, default=12.0,
                       help="max seconds to let the page's own player start (default 12)")
        p.add_argument("--fast", action="store_true", help="stop at the first validated result")
        p.add_argument("--allow-private", action="store_true", help="allow localhost/private-network targets")
        p.add_argument("--timeout", type=float, default=12.0)
        p.add_argument("-H", "--header", action="append", help="extra request header, e.g. 'Referer: https://…' "
                       "(your own authorised session only)")
        p.add_argument("--cookies", help="Netscape cookies file for your own account (yt-dlp)")

    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] not in ("extract", "bench", "serve", "-h", "--help"):
        args.insert(0, "extract")
    a = ap.parse_args(args)
    if a.cmd is None:
        ap.print_help()
        return 2

    if a.cmd == "serve":
        import uvicorn
        from .server import create_app
        uvicorn.run(create_app(), host=a.host, port=a.port)
        return 0

    pipe = Pipeline(build_settings(a))
    if a.cmd == "bench":
        urls = [l.strip() for l in open(a.file) if l.strip() and not l.startswith("#")]
        rep = dump(run_bench(urls, pipe))
        if a.out:
            open(a.out, "w").write(rep)
        print(rep)
        return 0

    try:
        if a.quality:
            q.parse_request(a.quality)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    res = pipe.run(a.url)
    sel = q.select(res.formats, a.quality) if a.quality else None
    if a.json:
        d = res.to_dict()
        if sel:
            d["selected"] = {"index": sel.index, "url": sel.format.url if sel.format else None,
                             "quality": sel.format.quality if sel.format else None,
                             "exact": sel.exact, "reason": sel.reason}
        print(json.dumps(d, indent=2))
    else:
        print(f"Status: {res.status.value}   Auth: {res.auth}   DRM: {res.drm}   "
              f"Confidence: {res.confidence:.2f}   Qualities: {', '.join(res.available_qualities()) or '-'}")
        for n in res.notes:
            print(f"  note: {n}")
        for i, f in enumerate(res.formats):
            v = f.validation
            val = "not-run" if v is None else ("OK" if v.ok else f"FAIL({v.accessibility})")
            if f.played_in_browser:
                val = "PLAYED" + ("+OK" if v is not None and v.ok else "")
            mark = "*" if sel and sel.index == i else " "
            print(f"{mark}[{i}] {f.quality:>7} {f.kind:<6} {(f.container or '?'):<5} valid={val:<18} "
                  f"auth={f.auth:<8} drm={f.drm:<13} exp={_fmt_exp(f):<8} conf={f.confidence:.2f}({f.confidence_level})")
            print(f"       {f.url}")
        for r in res.reports:
            print(f"  extractor {r.name:<8} {r.status:<9} found={r.found} {r.ms}ms {r.detail}")
    if sel:
        if sel.format is None:
            print(f"No copyable link: {sel.reason}", file=sys.stderr)
            return 1
        f = sel.format
        print(f"\nSelected {sel.requested} -> {f.quality} {f.container or f.kind} "
              f"[{f.kind}, conf {f.confidence:.2f}] {sel.reason}", file=sys.stderr)
        if a.copy:
            print("Copied to clipboard." if _copy(f.url) else "No clipboard tool found; link printed below.",
                  file=sys.stderr)
        if not a.json:
            print(f.url)
    return 0 if res.status.value in ("success", "partial") else 1


if __name__ == "__main__":
    sys.exit(main())
