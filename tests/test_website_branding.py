import asyncio
import socket
from unittest.mock import AsyncMock

import httpx
import pytest

from app.db.session import get_session
from app.main import app
from app.services import website_branding, website_preview
from app.services.integrations import create_integration
from tests.factories import auth_headers, new_account

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("html", "color"),
    [
        ('<meta name="theme-color" content="#70e"><style>button {background: #008844}</style>', "#7700ee"),
        ('<style>/* button {background:#fa0} */ .btn-primary {background: rgb(124, 58, 237)}</style>', "#7c3aed"),
        ('<nav style="background-color: #005aaa"></nav><main style="background:#a00"></main>', "#005aaa"),
        ('<style>button{background:#a00} nav{background:#00a}</style>', None),
        ('<style>nav{background:var(--brand)} button{background:#333}</style>', None),
        ('<script>const a = "<meta name=theme-color content=#fa0>"</script>', None),
        ('<meta media="(prefers-color-scheme: dark)" name="theme-color" content="#111">'
         '<meta media="(prefers-color-scheme: light)" name="theme-color" content="#eee">', None),
        ('<meta name="theme-color" content="rgb(256, 0, 0)">', None),
    ],
)
async def test_only_confident_valid_colors_are_suggested(html, color):
    assert website_branding.suggest_from_html(html) == color


@pytest.mark.parametrize("url", ["file:///tmp/site", "https://localhost", "https://example.test:8080",
                                 "https://owner@example.test", "http://[fe80::1%25eth0]"])
async def test_invalid_destinations_never_resolve(monkeypatch, url):
    resolve = AsyncMock()
    monkeypatch.setattr(website_preview, "_resolve_public_ip", resolve)
    with pytest.raises(website_preview.BlockedWebsiteError):
        await website_preview.fetch_public_html(url)
    resolve.assert_not_awaited()


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.0.2", "169.254.169.254", "100.100.100.200", "168.63.129.16",
    "224.0.0.1", "::1", "fc00::1", "fe80::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1",
])
async def test_mixed_dns_results_are_blocked_before_connecting(monkeypatch, address):
    loop = asyncio.get_running_loop()
    records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))
               for ip in ("93.184.216.34", address)]
    monkeypatch.setattr(loop, "getaddrinfo", AsyncMock(return_value=records))
    fetch = AsyncMock()
    monkeypatch.setattr(website_preview, "_get_page", fetch)
    with pytest.raises(website_preview.BlockedWebsiteError):
        await website_preview.fetch_public_html("https://www.example.test")
    fetch.assert_not_awaited()


async def test_each_redirect_is_resolved_again_and_blocked_before_fetch(monkeypatch):
    loop = asyncio.get_running_loop()
    dns = AsyncMock(side_effect=[
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))],
    ])
    monkeypatch.setattr(loop, "getaddrinfo", dns)
    fetch = AsyncMock(return_value=("/redirected", ""))
    monkeypatch.setattr(website_preview, "_get_page", fetch)
    with pytest.raises(website_preview.BlockedWebsiteError):
        await website_preview.fetch_public_html("https://www.example.test")
    assert dns.await_count == 2
    fetch.assert_awaited_once_with(httpx.URL("https://www.example.test"), "93.184.216.34")


async def test_redirect_count_and_total_deadline_are_bounded(monkeypatch):
    resolve = AsyncMock(return_value="93.184.216.34")
    fetch = AsyncMock(return_value=("/next", ""))
    monkeypatch.setattr(website_preview, "_resolve_public_ip", resolve)
    monkeypatch.setattr(website_preview, "_get_page", fetch)
    with pytest.raises(website_preview.WebsiteUnavailableError):
        await website_preview.fetch_public_html("https://www.example.test")
    assert resolve.await_count == fetch.await_count == website_preview.MAX_REDIRECTS + 1

    async def stalled(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr(website_preview, "_resolve_public_ip", stalled)
    monkeypatch.setattr(website_preview, "FETCH_SECONDS", 0.01)
    with pytest.raises(website_preview.WebsiteUnavailableError):
        await website_preview.fetch_public_html("https://www.example.test")


class PageStream(httpx.AsyncByteStream):
    def __init__(self, size):
        self.size = size

    async def __aiter__(self):
        yield b"x" * self.size
        yield b"x"


async def test_transport_uses_pinned_address_and_original_host_and_caps_stream(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200, headers={"Content-Type": "text/html"},
            stream=PageStream(website_preview.MAX_BYTES),
        )

    real_client = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs == {"trust_env": False, "follow_redirects": False}
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(website_preview.httpx, "AsyncClient", client)
    url = httpx.URL("https://www.example.test/home")
    with pytest.raises(website_preview.WebsiteUnavailableError):
        await website_preview._get_page(url, "93.184.216.34")
    with pytest.raises(website_preview.BlockedWebsiteError):
        await website_preview._get_page(url, "10.0.0.1")
    (request,) = requests
    assert str(request.url) == "https://93.184.216.34/home"
    assert request.headers["host"] == request.extensions["sni_hostname"] == "www.example.test"
    assert request.headers["accept-encoding"] == "identity"


async def test_suggestions_are_owner_scoped_rate_limited_and_never_publish(session, monkeypatch):
    owner = await new_account(session)
    other = await new_account(session)
    first = await create_integration(session, account_id=owner.id, name="Website")
    second = await create_integration(session, account_id=owner.id, name="Social")
    other_link = await create_integration(session, account_id=other.id, name="Other")
    first.primary_color = "#aabbcc"
    await session.commit()
    scanner = AsyncMock(side_effect=[
        '<meta name="theme-color" content="#7c3aed">',
        "<html><title>No theme</title></html>",
        website_preview.WebsiteUnavailableError,
        website_preview.BlockedWebsiteError,
    ])
    monkeypatch.setattr(website_branding, "fetch_public_html", scanner)
    monkeypatch.setattr(website_branding, "SCANS_PER_WINDOW", 2)
    owner_headers = auth_headers(owner)
    other_headers = auth_headers(other)
    other_path = f"/integrations/{other_link.id}/suggest-color"

    async def test_session():
        yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = f"/integrations/{first.id}/suggest-color"
        body = {"url": "https://example.test"}
        assert (await client.post(path, json=body)).status_code == 401
        assert (await client.post(path, json=body, headers=other_headers)).status_code == 404
        assert scanner.await_count == 0

        result = await client.post(path, json=body, headers=owner_headers)
        assert result.status_code == 200 and result.json() == {"primary_color": "#7c3aed"}
        unclear = await client.post(path, json=body, headers=owner_headers)
        assert unclear.status_code == 200 and unclear.json() == {"primary_color": None}
        limited = await client.post(
            f"/integrations/{second.id}/suggest-color", json=body, headers=owner_headers,
        )
        assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
        unavailable = await client.post(other_path, json=body, headers=other_headers)
        assert unavailable.status_code == 422 and "manual picker" in unavailable.json()["detail"]
        blocked = await client.post(other_path, json=body, headers=other_headers)
        assert blocked.status_code == 422 and "public HTTP or HTTPS" in blocked.json()["detail"]
        assert scanner.await_count == 4

        await session.refresh(first)
        profile = await client.get(f"/public/c/{first.public_id}")
        assert profile.json()["primary_color"] == first.primary_color == "#aabbcc"
