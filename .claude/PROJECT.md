# Project overview: always-playable-video-link-extractor

**Package:** `linkextractor` v0.1.0 (Python >= 3.10, src layout, setuptools).
**Purpose:** general-purpose, modular media-link extraction engine. Given a page, embedded player, direct
media URL or HLS/DASH manifest, it finds media links, **validates** that they actually play, and lets the
user pick a quality (480p / 720p / 1080p / 4K / best / worst) while showing exactly which link that is.
It is not tied to a list of sites: support comes from generic inspection, yt-dlp, optional browser
inspection and small pluggable adapters.

**Interfaces:** CLI (`linkextractor`), web UI + JSON API (Starlette/uvicorn), Python API (`linkextractor.pipeline.extract`).

## Stack
- Runtime deps: `requests`, `beautifulsoup4`, `starlette`, `uvicorn`
- Optional extras: `ytdlp` (yt-dlp), `browser` (Playwright), `dev` (pytest)
- Frontend: a single static file `src/linkextractor/web/index.html` (no build step, no npm)
- Tests: pytest, run against a local fixture server (no internet needed)

## Pipeline (see `src/linkextractor/pipeline.py`)
```
URL -> fetch (SSRF-guarded) -> stages -> expand manifests -> validate -> score -> report
  1 DirectExtractor     direct media / manifest URL
  2 adapters            extractors/adapters.py registry + `linkextractor.adapters` entry points
  3 HtmlExtractor       video/source, og:video, JSON-LD, link rel, scripts, iframes (recursion)
  4 YtdlpExtractor      metadata only, nothing downloaded
  5 BrowserExtractor    opt-in (Playwright + installed Edge/Chrome): network observation, player-API JSON,
                        extension-less manifests, and `played_in_browser` playback evidence (CLI/library only)
```
- Stages run in order; results are merged by `MediaFormat.key()`. A link found by several independent
  extractors gets higher confidence.
- A failing extractor never breaks the run; it is reported with status `error`.
- `strategy="first_success"` (`--fast`) stops at the first validated, non-DRM result.
- HLS/DASH manifests are expanded into per-variant formats (`Pipeline._expand_manifests`), and DRM markers
  are detected there.

## Module map (`src/linkextractor/`)
| File | Role |
|---|---|
| `pipeline.py` | Orchestrator `Pipeline.run(url)`; `extract()` convenience wrapper |
| `models.py` | `MediaFormat`, `ExtractionResult`, `ExtractorReport`, `Status`, validation dataclasses |
| `settings.py` | `Settings` dataclass (timeouts, SSRF flag, strategy, browser/ytdlp toggles, headers, cookies) |
| `fetch.py` | `Fetcher`: HTTP with redirect hop checks, size caps |
| `safety.py` | SSRF guard: blocks non-http(s) and loopback/private/link-local targets |
| `validate.py` | Per-link validation: reachable, content signature, Range/seekable, manifest parses, first segment, portability |
| `confidence.py` | Confidence score + level + reasons |
| `quality.py` | Rungs, aliases, `parse_request`, `select` (picks link to copy, explains fallback) |
| `manifests.py` | `parse_hls`, `parse_dash` |
| `expiry.py` | Detects signed-URL expiry (`expires`, `X-Amz-Expires`, Azure `se`, `exp=`...) |
| `bench.py` | Reliability benchmark + confidence calibration table |
| `cli.py` | argparse CLI: `extract` (default), `bench`, `serve` |
| `server.py` | Starlette app: `GET /`, `GET /api/health`, `POST /api/extract` |
| `extractors/` | `base.py` (Context, Skip, Extractor), `direct.py`, `html.py`, `ytdlp.py`, `browser.py`, `adapters.py` |
| `web/index.html` | Web UI (quality chips + live "Copying: ..." caption) |

## Result statuses
`success` (>=1 validated non-DRM link), `partial`, `no_media`, `drm_protected`, `auth_required`, `error`.

## Quality selection rules (`quality.select`)
1. Prefer tier 1 (validated, audio+video together) > tier 2 (unvalidated, playable alone) > tier 3 (video-only/failed).
2. Exact rung match first; otherwise nearest **lower**, then nearest higher; the reason string explains it.
3. DRM-protected formats are never auto-selected.
4. Quality is only reported when there is evidence (`manifest`, `extractor`, `markup`, `url-hint`); otherwise `unknown`.

## Server behaviour
- `POST /api/extract` body: `{"url": "...", "fast": bool, "headers": {...}}`.
- Only `Referer`, `Cookie`, `Authorization` request headers are forwarded (`ALLOWED_HEADERS`).
- Browser mode is **always disabled** on the server (CLI-only).
- Concurrency limited by an `asyncio.Semaphore(4)`; the blocking pipeline runs in a threadpool.

## Status / history
- Git: branch `master`; commits: `Initial commit`, `Add modular media link extraction engine with validation and quality picker`.
- No remote, CI, linter or formatter configured yet.
- Roadmap ideas are not recorded anywhere; add them here when decided.
