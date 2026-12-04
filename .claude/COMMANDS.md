# Commands (Windows / PowerShell or Git Bash)

```bash
# install (editable) with yt-dlp + pytest; add ",browser" for Playwright, then: playwright install chromium
pip install -e ".[ytdlp,dev]"

# run the web UI / API  -> http://127.0.0.1:8000
linkextractor serve                     # or: python -m linkextractor.cli serve --port 8000
linkextractor serve --host 0.0.0.0 --port 9000

# CLI extraction
linkextractor "https://example.com/watch/123" -q 720p --copy
linkextractor "https://cdn.example.com/master.m3u8" -q 4k
linkextractor "https://..." --json
linkextractor "https://..." --fast --no-ytdlp --timeout 20 -H "Referer: https://site/"

# reliability benchmark (one URL per line; '#' comments allowed)
linkextractor bench urls.txt -o report.json

# tests
pytest
pytest tests/test_quality.py -q
```

## API
```bash
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/extract -H "Content-Type: application/json" \
     -d '{"url":"https://example.com/video.mp4","fast":true}'
```

## Notes
- `linkextractor` is the console script defined in `pyproject.toml` (`linkextractor.cli:main`).
- The server defaults to `127.0.0.1:8000`. If port 8000 is busy, pass `--port`.
- On Windows the CLI `--copy` falls back to `clip`.
