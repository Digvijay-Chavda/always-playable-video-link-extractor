"""Website-specific adapter registry.

Add support for a site without touching the core:

    from linkextractor.extractors.adapters import Adapter, register

    @register
    class MySite(Adapter):
        name = "mysite"
        hosts = ("videos.example.org",)          # or override matches()
        def extract(self, ctx):
            return [self.fmt("https://cdn.example.org/v/720.mp4", height=720, kind="direct", container="mp4")]

Third-party packages can also expose adapters through the `linkextractor.adapters`
entry-point group (each entry point must load an Adapter subclass).
"""
from __future__ import annotations

from importlib import metadata
from urllib.parse import urlsplit

from .base import Context, Extractor

_REGISTRY: list = []


class Adapter(Extractor):
    reliability = 0.9
    hosts: tuple = ()

    def matches(self, ctx: Context) -> bool:
        host = (urlsplit(ctx.url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in self.hosts)

    def applies(self, ctx: Context) -> bool:
        return self.matches(ctx)


def register(cls):
    if cls not in _REGISTRY:
        _REGISTRY.append(cls)
    return cls


def unregister(cls) -> None:
    if cls in _REGISTRY:
        _REGISTRY.remove(cls)


def load_adapters() -> list:
    try:
        eps = metadata.entry_points(group="linkextractor.adapters")
    except Exception:
        eps = []
    for ep in eps:
        try:
            register(ep.load())
        except Exception:
            continue
    return [cls() for cls in _REGISTRY]
