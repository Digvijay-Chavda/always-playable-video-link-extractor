# Status (update this file as work progresses)

Last updated: 2026-11-27

## Current state
- Core engine, CLI, web UI/API and tests are all committed (`e4c8a2f`). Working tree was clean at session start.
- Environment on this machine: Python 3.14.6, installed with `pip install -e ".[ytdlp,dev]"`.
- Dev server was started with `python -m linkextractor.cli serve --port 8000` (http://127.0.0.1:8000).

## Done in the 2026-11-27 session (uncommitted)
- **TLS**: `fetch.py` verifies HTTPS against the OS trust store via `truststore` (fixes "unable to get local issuer
  certificate" behind corporate proxies); yt-dlp gets the same via `truststore.inject_into_ssl()`. `Settings.ca_bundle`
  overrides. Verification stays ON.
- **Hidden bug fixed**: `html.py` used the `lxml` parser, which was never a declared dependency, so the HTML stage
  silently failed on a fresh install (this was the cause of 11 failing pipeline tests). Now uses `html.parser`.
- **Network web-filter detection** (`pipeline.FILTER_RX`): a FortiGuard/Zscaler/etc. block page is reported as a
  network block, not "auth required".
- **HTML stage widened**: player configs (jwplayer/video.js/`file:`/`hlsUrl`), `data-*` attributes, packed
  (p.a.c.k.e.r.) and `atob()` scripts (`extractors/decode.py`), oEmbed discovery, lazy iframes.
- **Embeds -> yt-dlp**: iframes on known embed hosts (`ytdlp.EMBED_HOSTS`) are handed to yt-dlp.
- **Browser stage rebuilt** (`extractors/browser.py`, CLI/library only): observes media by content type, sniffs
  extension-less manifests and player-API JSON, presses only the player's own play control, and records
  `MediaFormat.played_in_browser` when a `<video>` actually decoded frames. Uses installed Edge/Chrome (no download).
  Browser requests go through the SSRF guard. A played-in-browser link counts as valid even if a plain HTTP
  validation fails (CDNs that reject non-browser clients).
- **UI**: test player (native / hls.js / dash.js on demand) and a "played in browser" badge.
- 65 tests pass (`pytest`), including real-browser tests that skip themselves if no browser is installed.

## Known issues
- Server never enables browser mode (hard rule), so the web UI cannot use the browser stage; use the CLI
  (`linkextractor extract URL --browser`) or the Python API. Decide before changing this rule.
- Sites blocked by a corporate web filter (e.g. FortiGuard category blocks) are blocked for the browser stage too;
  nothing here evades network controls.
- No linter/formatter/CI configured. No remote repository configured.

## Possible next steps
- Fix the dev-extra dependency above and confirm `pytest` is green.
- Run `linkextractor bench` over a real URL corpus to calibrate confidence scoring.
- Add site adapters for specific hosts as needed (via the adapter registry, never in core).
