import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.auth import get_password_reset_sender
from app.core.config import get_settings
from app.db.models import Account, PasswordResetToken
from app.db.session import get_session
from app.main import app
from app.services.accounts import LEGACY_EMAIL, register_account
from app.services.password_reset import hash_reset_token
from tests.factories import new_conversation

OLD_PASSWORD = "original fake password"
NEW_PASSWORD = "replacement fake password"
REQUEST_PATH = "/auth/password-reset"
COMPLETE_PATH = "/auth/password-reset/complete"
GENERIC = {"message": "If this address can reset a password, we’ll send a link."}


@pytest_asyncio.fixture
async def reset_mail(monkeypatch):
    deliveries = []
    monkeypatch.setitem(app.dependency_overrides, get_password_reset_sender, lambda: (
        lambda email, token: deliveries.append((email, token))
    ))
    return deliveries


@pytest_asyncio.fixture
async def client(session, reset_mail, monkeypatch):
    async def override_session():
        yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def make_owner(session, email="owner@example.test"):
    return await register_account(
        session, email=email, password=OLD_PASSWORD, business_name="Fake business",
        email_verified_at=datetime.now(UTC),
    )


def reset_body(token, password=NEW_PASSWORD, confirmation=NEW_PASSWORD):
    return {"token": token, "password": password, "confirmation": confirmation}


async def login(client, email, password):
    return await client.post("/auth/login", json={"email": email, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def test_reset_rotates_password_and_revokes_new_and_pre_migration_sessions(client, session, reset_mail):
    owner = await make_owner(session)
    owner.google_sub = "fake-linked-subject"
    conversation = await new_conversation(session, owner)
    conversation_id = conversation.id
    initial = await login(client, owner.email, OLD_PASSWORD)
    assert initial.status_code == 200
    old_jwt = initial.json()["access_token"]
    now = datetime.now(UTC)
    settings = get_settings()
    legacy_jwt = jwt.encode(
        {"sub": str(owner.id), "iat": now, "exp": now + timedelta(minutes=5)},
        settings.secret_key.get_secret_value(), algorithm=settings.algorithm,
    )
    assert (await client.get("/auth/me", headers=bearer(legacy_jwt))).status_code == 200
    for _ in range(2):
        response = await client.post(REQUEST_PATH, json={"email": owner.email.upper()})
        assert (response.status_code, response.json()) == (202, GENERIC)

    token, other_token = [delivery[1] for delivery in reset_mail]
    stored = set(await session.scalars(select(PasswordResetToken.token_hash)))
    assert stored == {hash_reset_token(token), hash_reset_token(other_token)}
    assert (await client.post(COMPLETE_PATH, json=reset_body(token))).status_code == 204
    for used in [token, other_token]:
        assert (await client.post(COMPLETE_PATH, json=reset_body(used))).status_code == 400
    for jwt_value in [old_jwt, legacy_jwt]:
        assert (await client.get("/auth/me", headers=bearer(jwt_value))).status_code == 401
    assert (await login(client, owner.email, OLD_PASSWORD)).status_code == 401
    current = await login(client, owner.email, NEW_PASSWORD)
    assert current.status_code == 200
    me = await client.get("/auth/me", headers=bearer(current.json()["access_token"]))
    await session.refresh(conversation)
    assert me.json()["id"] == owner.id == conversation.account_id
    assert conversation.id == conversation_id
    assert owner.google_sub == "fake-linked-subject"
    assert owner.password_hash.startswith("$argon2id$")


async def test_reset_requires_matching_valid_password_and_rejects_expired_links(client, session, reset_mail):
    owner = await make_owner(session)
    email = owner.email
    await client.post(REQUEST_PATH, json={"email": email})
    token = reset_mail[0][1]
    for password, confirmation in [("short", "short"), (NEW_PASSWORD, OLD_PASSWORD), ("x" * 129, "x" * 129)]:
        response = await client.post(COMPLETE_PATH, json=reset_body(token, password, confirmation))
        assert response.status_code == 422
        assert token not in response.text and password not in response.text
    await session.execute(update(PasswordResetToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await session.commit()
    response = await client.post(COMPLETE_PATH, json=reset_body(token))
    assert response.status_code == 400
    assert (await login(client, email, OLD_PASSWORD)).status_code == 200


async def test_generic_responses_for_google_only_reserved_and_unverified_accounts(client, session, reset_mail):
    google = Account(
        email="google@example.test", business_name="Google only",
        google_sub="fake-google-only", email_verified_at=datetime.now(UTC),
    )
    pre_verification = await make_owner(session, "pre-verification@example.test")
    pre_verification.email_verified_at = None
    pre_verification.pre_verification_signup = True
    reserved = Account(
        email=LEGACY_EMAIL, business_name="Reserved",
        email_verified_at=datetime.now(UTC), password_hash=pre_verification.password_hash,
    )
    session.add_all([google, reserved])
    await session.commit()

    for email in [google.email, reserved.email, pre_verification.email, "unknown@example.test"]:
        response = await client.post(REQUEST_PATH, json={"email": email})
        assert (response.status_code, response.json()) == (202, GENERIC)
    assert reset_mail == []
    assert (await login(client, pre_verification.email, OLD_PASSWORD)).status_code == 200
    assert (await login(client, reserved.email, OLD_PASSWORD)).status_code == 401


async def test_reset_limits_email_and_ip_with_same_response(client, session, reset_mail, monkeypatch):
    first = await make_owner(session)
    second = await make_owner(session, "second@example.test")
    monkeypatch.setattr(get_settings(), "signup_requests_per_email", 1)
    monkeypatch.setattr(get_settings(), "signup_requests_per_ip", 2)

    for email in [first.email, first.email.upper(), second.email]:
        response = await client.post(REQUEST_PATH, json={"email": email})
        assert (response.status_code, response.json()) == (202, GENERIC)
    assert [email for email, _ in reset_mail] == [first.email]
    transport = ASGITransport(app=app, client=("192.0.2.7", 1234))
    async with AsyncClient(transport=transport, base_url="http://test") as other_ip:
        for email in [first.email, second.email]:
            response = await other_ip.post(REQUEST_PATH, json={"email": email})
            assert (response.status_code, response.json()) == (202, GENERIC)
    assert [email for email, _ in reset_mail] == [first.email, second.email]


@pytest.mark.parametrize("same_link", [True, False])
async def test_concurrent_resets_only_change_password_once(engine, reset_mail, monkeypatch, same_link):
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override_session():
        async with sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    async with sessions.begin() as session:
        owner = await make_owner(session, f"{uuid4().hex}@example.test")

    try:
        transport = ASGITransport(app=app, client=(f"test-{uuid4().hex}", 1234))
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for _ in range(2):
                assert (await client.post(REQUEST_PATH, json={"email": owner.email})).status_code == 202
            first, second = [token for _, token in reset_mail]
            results = await asyncio.gather(
                client.post(COMPLETE_PATH, json=reset_body(first)),
                client.post(COMPLETE_PATH, json=reset_body(first if same_link else second)),
            )
            assert sorted(response.status_code for response in results) == [204, 400]
        async with sessions() as session:
            saved = await session.get(Account, owner.id)
            assert saved.session_version == 1
            assert not await session.scalar(select(PasswordResetToken).where(PasswordResetToken.account_id == owner.id))
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(Account).where(Account.id == owner.id))
