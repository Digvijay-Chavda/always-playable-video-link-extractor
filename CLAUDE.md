# CLAUDE.md

Python package `linkextractor`: extracts media links from pages/manifests, validates they play, and lets the
user pick a quality. Web UI + CLI + Python API.

Read these first (they hold the project context for future AI sessions):
- [.claude/PROJECT.md](.claude/PROJECT.md): purpose, pipeline, module map, behaviours
- [.claude/CONVENTIONS.md](.claude/CONVENTIONS.md): code style, adapters, **hard legal/safety rules**, testing
- [.claude/COMMANDS.md](.claude/COMMANDS.md): install, run, test, API examples
- [.claude/STATUS.md](.claude/STATUS.md): current state, known issues, next steps (update as you work)

Quick facts:
- Run UI: `linkextractor serve` -> http://127.0.0.1:8000
- Tests: `pytest` (local fixture server, no internet)
- Never add DRM/paywall/age-gate bypass, never weaken the SSRF guard, never enable browser mode on the server.
