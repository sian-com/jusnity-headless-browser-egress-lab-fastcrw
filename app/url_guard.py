"""宛先の検査。公開サイトの http / https の URL だけを通す。

このラボでは、公開サイトのアドレスは LAB_PUBLIC_NET だけ。それ以外（社内ネットワーク、ループバック、
API や描画の部品、名前を引けない宛先、実際のインターネット）はすべて拒む。
"""
import ipaddress
import os
import socket
from urllib.parse import urlsplit

PUBLIC_NET = ipaddress.ip_network(os.environ["LAB_PUBLIC_NET"])


class BlockedDestination(Exception):
    """公開サイトではない宛先。"""


def check_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise BlockedDestination("invalid url") from exc
    if parts.scheme not in ("http", "https") or not host:
        raise BlockedDestination("only http and https are allowed")
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError) as exc:
        raise BlockedDestination("the host name could not be resolved") from exc
    if not found or not all(ipaddress.ip_address(a) in PUBLIC_NET for a in found):
        raise BlockedDestination("the destination is not a public site")
