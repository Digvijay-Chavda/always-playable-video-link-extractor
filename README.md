# always-playable-video-link-extractor

A general-purpose, modular media-link extraction engine. Give it a page, an embedded player, a direct
media URL or an HLS/DASH manifest; it finds the media links, **validates** that they actually play, and
lets you **choose which quality you copy (480p, 720p, 1080p, 4K, best, lowest)** while showing exactly
which link that is.

It is not tied to a list of websites. Site support comes from generic inspection, yt-dlp's extractor
library, optional browser inspection, and small pluggable adapters.

## Quick start

```bash
pip install -e ".[ytdlp,dev]"        # add ",browser" for headless-browser inspection
linkextractor serve                   # web UI at http://127.0.0.1:8000
linkextractor "https://example.com/watch/123" -q 720p --copy
linkextractor "https://cdn.example.com/master.m3u8" -q 4k      # prints just that link last
linkextractor "https://…" --json                               # full report
```

`-q` accepts `480p`, `720p`, `1080p`, `4k`, `best`, `worst` (aliases `hd`, `fhd`, `uhd`…). If the requested
quality does not exist the nearest lower one is chosen and the reason is printed
(`1080p not available; using 720p`). Links that play on their own (audio + video, validated) are preferred
over video-only or failed ones; DRM-protected links are never auto-selected.

In the web UI the quality chips (unavailable ones are disabled) update a live caption,
**"Copying: 720p · mp4 · direct · ✔ validated"**, with the full URL, expiry and any caveat shown under it.

## Architecture

```
URL → fetch (SSRF-guarded) → stages → expand manifests → validate → score → report
      1 direct media / manifest   (DirectExtractor)
      2 website adapters          (extractors/adapters.py registry + entry points)
      3 generic HTML inspection   (video/source, og:video, JSON-LD, link rel, scripts, iframes)
      4 yt-dlp                    (metadata only; nothing is downloaded)
      5 browser inspection        (opt-in, Playwright: observes the page's own network requests)
      HLS / DASH manifest inspection runs on anything the stages find (variants, DRM markers)
```

Stages run in order and results are merged by URL; a link confirmed by several independent extractors
gets higher confidence. A failing extractor never breaks the run (it is reported as `error`).
`--fast` stops at the first validated result.

### Adding a site adapter

```python
from linkextractor.extractors.adapters import Adapter, register

@register
class MySite(Adapter):
    name = "mysite"
    hosts = ("videos.example.org",)
    def extract(self, ctx):
        return [self.fmt("https://cdn.example.org/v/720.mp4", kind="direct", container="mp4", height=720)]
```

Packages can also publish adapters through the `linkextractor.adapters` entry-point group.

## What is reported (per link, and summarised per source)

| Field | Meaning |
|---|---|
| status | `success` (≥1 validated, non-DRM link), `partial`, `no_media`, `drm_protected`, `auth_required`, `error` |
| container / kind | mp4, webm, m3u8, mpd…; `direct` / `hls` / `dash` |
| quality + quality_source | 4K/1080p/…; evidence: `manifest`, `extractor`, `markup`, `url-hint`, `unknown` (never guessed from nothing) |
| URL accessibility | `public`, `auth_required`, `forbidden`, `not_found`, `unreachable`, `blocked` |
| authentication | `none` (fetched without credentials), `likely`, `required`, `unknown` |
| expiration | epoch + seconds left + source when a signed-URL parameter reveals it (`expires`, `X-Amz-Expires`, Azure `se`, `exp=` tokens…); otherwise `unknown` (not "never") |
| DRM | `detected` (+ systems: widevine/playready/fairplay/…), `none_detected` (absence of a marker is not proof) |
| validation | reachable, content signature matches claimed type (catches HTML error pages served as `video/mp4`), seekable (Range), manifest parses, first HLS segment reachable, **portable** (still works without Referer/Cookie) |
| confidence | 0–1 plus `high`/`medium`/`low` and the reasons |

Confidence = extractor reliability (+0.05 per extra independent extractor, max +0.10) + 0.25 for a validated
link with a matching media signature (0.10 without one); ×0.3 if access is denied, ×0.1 if unreachable;
−0.10 if it only works with special headers; capped at 0.60 if unvalidated and 0.30 if DRM-protected.

### Measuring reliability

```bash
linkextractor bench urls.txt -o report.json
```

Reports success/usable rate, median and p95 latency, per-extractor hit rate and cost, and a
**confidence-calibration table** (share of links in each confidence bucket that actually validated), so
the heuristic can be tuned against a real corpus rather than guessed. `tests/` runs the whole pipeline
against a local fixture server (no internet needed): `pytest`.

## Lawful use, limits and safety

- No DRM circumvention, paywall or age-gate bypass, credential theft, CAPTCHA solving or fingerprint
  spoofing. DRM-protected media is only *reported* (the manifest is read to detect DRM; its media is never probed or fetched); login-gated sources are
  reported as `auth_required`.
- For sources you are legitimately entitled to, pass your own session: `-H "Cookie: …"`, `-H "Referer: …"`
  or `--cookies cookies.txt`. Credential headers are redacted in reports.
- The tool fetches user-supplied URLs, so it blocks non-http(s) schemes and loopback/private/link-local
  targets on every redirect hop (`--allow-private` to override locally). Name resolution is checked before
  connecting; if you expose the server to untrusted users, also run it network-isolated (DNS-rebinding
  races are not fully closed).
- The server never enables browser mode and only forwards `Referer`/`Cookie`/`Authorization` request headers.
- Only use it on content you have the right to access. Adult and other sites are handled by the same generic
  mechanisms; no site is special-cased, and age verification is never bypassed.
- DASH links are the manifest URL (the player chooses the representation); that is flagged on the link.
- Quality is only reported when there is evidence for it. A bare `.mp4` URL with no metadata is `unknown`.
