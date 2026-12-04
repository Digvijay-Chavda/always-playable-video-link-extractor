# Conventions and guardrails

## Code style (inferred from the existing code)
- Python 3.10+, every module starts with `from __future__ import annotations`.
- Type hints on public functions; `Optional[...]` / `X | None` both appear. Dataclasses for models/settings.
- Line length ~120. No formatter or linter is configured; match the surrounding style.
- Small, single-purpose modules. Short docstrings that explain *why*, not *what*.
- No frontend build step. The UI is one self-contained HTML file; keep it dependency-free.

## Adding a site adapter
```python
from linkextractor.extractors.adapters import Adapter, register

@register
class MySite(Adapter):
    name = "mysite"
    hosts = ("videos.example.org",)
    def extract(self, ctx):
        return [self.fmt("https://cdn.example.org/v/720.mp4", kind="direct", container="mp4", height=720)]
```
Adapters may also be published via the `linkextractor.adapters` entry-point group.
Never special-case a site inside the core pipeline; use an adapter.

## Hard rules (product and legal; do not weaken)
- **No DRM circumvention**, paywall/age-gate bypass, credential theft, CAPTCHA solving or fingerprint spoofing.
  DRM media is only *reported*: the manifest is read to detect DRM, its media is never probed or fetched.
- Login-gated sources are reported as `auth_required`. Users may pass their own session
  (`-H "Cookie: ..."`, `-H "Referer: ..."`, `--cookies file`). Credential headers are redacted in reports.
- **SSRF guard stays on by default**: block non-http(s) schemes and loopback/private/link-local targets on
  every redirect hop. `--allow-private` is a local-only override; never enable it in the server.
- Browser mode may press only the page's own player play control (never consent/age/login prompts) and every
  browser request goes through the SSRF guard. A network web-filter block page is reported as such, never evaded.
- The server must never enable browser mode and must only forward `Referer`/`Cookie`/`Authorization`.
- Never report a quality without evidence; a bare `.mp4` URL with no metadata is `unknown`.
- Absence of a DRM marker is not proof of no DRM (`none_detected`, not `clear`). Unknown expiry is
  `unknown`, not "never".
- An extractor/adapter exception must never crash the pipeline (it is caught and reported as `error`).

## Testing
- `pytest` from the repo root. Tests use a local fixture server (`tests/conftest.py`), so they need no internet.
- Because the fixture server is on localhost, tests that hit it need `allow_private=True`.
- Add a test for every new extractor, validation rule or quality-selection change.
- Files: `test_pipeline.py` (end to end), `test_quality.py` (selection), `test_cli_server.py` (CLI + API).

## Git
- Branch `master`. Keep commits focused. `.gitignore` covers `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.venv/`.
