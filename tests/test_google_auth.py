import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.google_auth import get_google_provider, get_google_sender
from app.core.config import get_settings
from app.db.models import Account, GoogleAuthFlow
from app.db.session import get_session
from app.main import app
from app.services.accounts import register_account
from app.services.google_identity import GoogleCredentialError, GoogleIdentity
from app.services.google_signin import (
    GoogleConflictError, claim_callback, complete_google, start_google, store_identity,
)
from app.services.signup import hash_signup_token
from tests.factories import auth_headers, new_account

ORIGIN = "http://localhost:5173"
HEADERS = {"Origin": ORIGIN}
BASE = "/auth/google"


@pytest.fixture
def google_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "google_client_id", "fake-client")
    monkeypatch.setattr(settings, "google_client_secret", SecretStr("fake-secret"))
    monkeypatch.setattr(settings, "google_redirect_uri", "http://localhost:8000/auth/google/callback")
    monkeypatch.setattr(settings, "public_chat_base_url", ORIGIN)
    return settings


@pytest_asyncio.fixture
async def client(session, google_settings):
    identities = {}
    exchanges = []
    mail = []

    async def db():
        yield session

    def fake_provider(code, nonce, verifier):
        exchanges.append((code, nonce, verifier))
        if code not in identities:
            raise GoogleCredentialError
        return identities[code]

    app.dependency_overrides[get_session] = db
    app.dependency_overrides[get_google_provider] = lambda: fake_provider
    app.dependency_overrides[get_google_sender] = lambda: lambda email, token: mail.append((email, token))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8000") as client:
            client.identities, client.exchanges, client.mail = identities, exchanges, mail
            yield client
    finally:
        app.dependency_overrides.clear()


async def start(client):
    response = await client.post(f"{BASE}/start", headers=HEADERS)
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=lax" in response.headers["set-cookie"]
    assert "fake-secret" not in response.text
    return parse_qs(urlsplit(response.json()["url"]).query)


async def callback(client, state, code):
    return await client.get(f"{BASE}/callback?{urlencode({'code': code, 'state': state})}")


async def sign_in(client, *, code="good", subject="google-1", email="owner@gmail.com", mailbox=True):
    client.identities[code] = GoogleIdentity(subject, email, mailbox)
    request = await start(client)
    response = await callback(client, request["state"][0], code)
    assert response.status_code == 303
    assert response.headers["location"] == f"{ORIGIN}/auth/google"
    assert response.headers["cache-control"] == "no-store"
    return (await client.get(f"{BASE}/pending")).json()


async def complete(client, business_name=None):
    return await client.post(f"{BASE}/complete", headers=HEADERS, json={"business_name": business_name})


async def test_google_signup_and_repeat_login_use_same_owner_even_if_google_email_changes(client, session):
    assert await sign_in(client) == {"mode": "create", "email": "owner@gmail.com"}
    assert (await complete(client, " ")).status_code == 422
    created = await complete(client, "Fake Bikes")
    assert created.status_code == 200
    account = await session.scalar(select(Account).where(Account.google_sub == "google-1"))
    assert account.business_name == "Fake Bikes" and account.password_hash is None
    assert account.email_verified_at is not None
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {created.json()['access_token']}"})
    assert me.json() == {"id": account.id, "email": "owner@gmail.com", "business_name": "Fake Bikes"}
    assert (await complete(client)).status_code == 400
    assert (await sign_in(client, email="changed@example.test", mailbox=False))["mode"] == "login"
    returning = await complete(client)
    assert returning.status_code == 200
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {returning.json()['access_token']}"})
    assert me.json()["id"] == account.id
    assert me.json()["email"] == "owner@gmail.com"


async def test_untrusted_email_uses_separate_explicit_proof_and_same_browser(client, session):
    assert (await sign_in(client, email="outside@example.test", mailbox=False))["mode"] == "email"
    assert (await complete(client, "Fake Bikes")).status_code == 400
    assert (await client.post(f"{BASE}/email", headers=HEADERS)).status_code == 202
    email, first = client.mail[-1]
    assert email == "outside@example.test"
    assert (await client.post("/auth/register/complete", json={
        "token": first, "password": "long fake password", "business_name": "Fake",
    })).status_code == 400
    await session.execute(update(GoogleAuthFlow).values(email_code_expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await session.commit()
    async def verify(token):
        return await client.post(f"{BASE}/verify-email", headers=HEADERS, json={"token": token})

    assert (await verify(first)).status_code == 400
    assert (await client.post(f"{BASE}/email", headers=HEADERS)).status_code == 202
    replacement = client.mail[-1][1]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8000") as other:
        assert (await other.post(f"{BASE}/verify-email", headers=HEADERS, json={"token": replacement})).status_code == 400
    assert (await verify(replacement)).status_code == 200
    assert (await verify(replacement)).status_code == 400
    assert (await complete(client, "Fake Bikes")).status_code == 200


async def test_matching_email_requires_sign_in_and_explicit_link(client, session):
    password = "long fake owner password"
    owner = await register_account(
        session, email="OWNER@gmail.com", password=password, business_name="Original Business",
        email_verified_at=datetime.now(UTC),
    )
    other = await new_account(session)
    await session.commit()
    assert (await sign_in(client))["mode"] == "link"
    assert (await complete(client, "Another business")).status_code == 409
    assert (await client.post(f"{BASE}/link", headers=HEADERS)).status_code == 401
    assert (await client.post(f"{BASE}/link", headers={**HEADERS, **auth_headers(other)})).status_code == 409
    assert owner.google_sub is None
    authenticated = await client.post("/auth/login", json={"email": "owner@gmail.com", "password": password})
    linked = await client.post(f"{BASE}/link", headers={
        **HEADERS, "Authorization": f"Bearer {authenticated.json()['access_token']}",
    })
    assert linked.status_code == 200
    assert owner.google_sub == "google-1"
    assert owner.business_name == "Original Business"
    assert (await sign_in(client, code="different", subject="other-google"))["mode"] == "link"
    assert (await client.post(f"{BASE}/link", headers={**HEADERS, **auth_headers(owner)})).status_code == 409
    assert (await sign_in(client))["mode"] == "login"
    returning = await complete(client)
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {returning.json()['access_token']}"})
    assert me.json()["id"] == owner.id


async def test_state_same_browser_origin_and_callback_replay(client):
    forged = await client.post(f"{BASE}/start", headers={"Origin": "https://other.example.test"})
    assert forged.status_code == 403
    request = await start(client)
    state = request["state"][0]
    assert request["code_challenge_method"] == ["S256"]
    assert (await callback(client, "x" * 43, "good")).headers["location"].endswith("?error=google")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8000") as other:
        assert (await callback(other, state, "good")).headers["location"].endswith("?error=google")
    assert client.exchanges == []
    bad = await callback(client, state, "fake-invalid-credential")
    assert bad.headers["location"] == f"{ORIGIN}/auth/google?error=google"
    assert "fake-invalid-credential" not in bad.text
    assert (await callback(client, state, "fake-invalid-credential")).headers["location"].endswith("?error=google")
    assert len(client.exchanges) == 1
    assert (await client.get(f"{BASE}/pending")).status_code == 400


async def test_concurrent_google_signups_for_same_address_get_one_account(engine, google_settings):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    identity = GoogleIdentity("race-subject", "concurrent-google@gmail.com", True)
    browsers = []
    try:
        for _ in range(2):
            async with sessions() as session:
                browser, url = await start_google(session, "", "198.51.100.8")
                browsers.append(browser)
                state = parse_qs(urlsplit(url).query)["state"][0]
                await claim_callback(session, browser, state)
                await store_identity(session, browser, identity)

        async def create(browser):
            async with sessions() as session:
                try:
                    account = await complete_google(session, browser, business_name="Fake shop")
                except (IntegrityError, GoogleConflictError):
                    return None
                return account.id

        ids = await asyncio.gather(*(create(browser) for browser in browsers))
        assert len(set(account_id for account_id in ids if account_id is not None)) == 1
        async with sessions() as session:
            accounts = list(await session.scalars(select(Account).where(Account.email == identity.email)))
            assert len(accounts) == 1
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(GoogleAuthFlow).where(
                GoogleAuthFlow.browser_hash.in_([hash_signup_token(browser) for browser in browsers])
            ))
            await session.execute(delete(Account).where(Account.email == identity.email))


async def test_concurrent_links_cannot_replace_the_first_google_identity(engine, google_settings):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    email = "competing-links@gmail.com"
    async with sessions.begin() as session:
        account = Account(email=email, business_name="Fake shop", pre_verification_signup=True)
        session.add(account)
        await session.flush()
        account_id = account.id
    browsers = []
    try:
        for subject in ("first-link", "second-link"):
            async with sessions() as session:
                browser, url = await start_google(session, "", "198.51.100.9")
                browsers.append(browser)
                state = parse_qs(urlsplit(url).query)["state"][0]
                await claim_callback(session, browser, state)
                await store_identity(session, browser, GoogleIdentity(subject, email, True))

        async with sessions() as first, sessions() as second:
            # The API's JWT dependency loads the owner before the service locks it.
            owners = [await session.get(Account, account_id) for session in (first, second)]
            assert all(owner is not None and owner.google_sub is None for owner in owners)

            async def link(session, browser):
                try:
                    account = await complete_google(session, browser, link_account_id=account_id)
                except GoogleConflictError:
                    return None
                return account.google_sub

            results = await asyncio.gather(link(first, browsers[0]), link(second, browsers[1]))
            assert results.count(None) == 1
            async with sessions() as session:
                stored = await session.get(Account, account_id)
                assert stored.google_sub == next(subject for subject in results if subject)
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(GoogleAuthFlow).where(
                GoogleAuthFlow.browser_hash.in_([hash_signup_token(browser) for browser in browsers])
            ))
            await session.execute(delete(Account).where(Account.id == account_id))
