"""SSRF guard: the engine fetches arbitrary user-supplied URLs, so refuse internal targets.

Limitation: resolution is checked before connecting, so a DNS-rebinding attacker with a
very short TTL could still race the check. Run the server in a network-isolated sandbox
if it is exposed to untrusted users.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit


class Blocked(Exception):
    pass


def _bad(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified)


def check_url(url: str, allow_private: bool = False) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise Blocked(f"unsupported scheme {parts.scheme!r}")
    host = parts.hostname
    if not host:
        raise Blocked("missing host")
    if allow_private:
        return
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise Blocked(f"cannot resolve {host}: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _bad(ip):
            raise Blocked(f"{host} resolves to non-public address {ip}")
