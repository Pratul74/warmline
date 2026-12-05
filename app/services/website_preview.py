import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

from app.core.config import WEBSITE_URL_MAX_LENGTH

MAX_BYTES = 256 * 1024
MAX_REDIRECTS = 2
FETCH_SECONDS = 5
REDIRECTS = {301, 302, 303, 307, 308}
PUBLIC_IPV6 = ipaddress.IPv6Network("2000::/3")
IPV6_TUNNEL = ipaddress.IPv6Network("2002::/16")


class BlockedWebsiteError(Exception):
    pass


class WebsiteUnavailableError(Exception):
    pass


def _public_url(value: str) -> httpx.URL:
    if len(value) > WEBSITE_URL_MAX_LENGTH or any(ord(c) <= 32 or c == "\\" for c in value):
        raise BlockedWebsiteError
    try:
        parts = urlsplit(value)
        port = {"http": 80, "https": 443}.get(parts.scheme)
        if (
            not port or not parts.hostname or parts.port not in (None, port)
            or "@" in parts.netloc or "%" in parts.hostname
            or parts.hostname.rstrip(".") == "localhost"
        ):
            raise BlockedWebsiteError
        return httpx.URL(value).copy_with(fragment=None)
    except (ValueError, httpx.InvalidURL) as exc:
        raise BlockedWebsiteError from exc


def _public_address(value: str) -> str:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (
        not address.is_global or address.is_multicast or address.is_reserved
        or str(address) == "168.63.129.16"
        or (
            isinstance(address, ipaddress.IPv6Address)
            and (address.scope_id or address not in PUBLIC_IPV6 or address in IPV6_TUNNEL)
        )
    ):
        raise BlockedWebsiteError
    return str(address)


async def _resolve_public_ip(url: httpx.URL) -> str:
    host = url.raw_host.decode("ascii")
    port = 443 if url.scheme == "https" else 80
    records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not records:
        raise WebsiteUnavailableError
    addresses = [_public_address(record[4][0]) for record in records]
    return addresses[0]


async def _get_page(url: httpx.URL, address: str) -> tuple[str | None, str]:
    pinned_url = url.copy_with(host=_public_address(address))
    headers = {
        "Host": url.netloc.decode("ascii"),
        "Accept": "text/html",
        "Accept-Encoding": "identity",
        "User-Agent": "WarmlineColorPreview/1.0",
    }
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        async with client.stream(
            "GET", pinned_url, headers=headers,
            extensions={"sni_hostname": url.raw_host.decode("ascii")},
        ) as response:
            if response.status_code in REDIRECTS and response.headers.get("location"):
                return response.headers["location"], ""
            media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if response.status_code != 200 or media_type != "text/html":
                raise WebsiteUnavailableError
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise WebsiteUnavailableError
            length = response.headers.get("content-length")
            if length is not None and (
                not length.isascii() or not length.isdecimal() or len(length) > 12
                or int(length) > MAX_BYTES
            ):
                raise WebsiteUnavailableError
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > MAX_BYTES:
                    raise WebsiteUnavailableError
                body.extend(chunk)
            return None, body.decode("utf-8", errors="replace")


async def fetch_public_html(value: str) -> str:
    url = _public_url(value)
    try:
        async with asyncio.timeout(FETCH_SECONDS):
            for hop in range(MAX_REDIRECTS + 1):
                address = await _resolve_public_ip(url)
                redirect, page = await _get_page(url, address)
                if redirect is None:
                    return page
                if hop == MAX_REDIRECTS:
                    break
                if any(ord(c) <= 32 or c == "\\" for c in redirect):
                    raise BlockedWebsiteError
                url = _public_url(str(url.join(redirect)))
    except (TimeoutError, OSError, httpx.HTTPError, httpx.InvalidURL) as exc:
        raise WebsiteUnavailableError from exc
    raise WebsiteUnavailableError
