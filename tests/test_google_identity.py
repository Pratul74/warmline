import hashlib
import json
from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from pydantic import SecretStr
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.core.config import get_settings
from app.services import google_identity


@pytest.fixture(scope="module")
def signing_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fake Google")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(1)
        .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture
def id_token_factory(monkeypatch, signing_key):
    monkeypatch.setattr(get_settings(), "google_client_id", "test-client-id")
    key, cert = signing_key

    def fake_transport(session):
        def fetch(url, **kwargs):
            assert kwargs["timeout"] == 5
            return SimpleNamespace(status=200, data=json.dumps({"test-key": cert}).encode())

        return fetch

    monkeypatch.setattr(google_identity, "Request", fake_transport)

    def token(*, invalid_signature=False, **claims):
        now = int(datetime.now(UTC).timestamp())
        values = {
            "iss": "https://accounts.google.com", "sub": "fake-subject",
            "aud": "test-client-id", "email": "OWNER@gmail.com", "nonce": "expected-nonce",
            "iat": now - 1, "exp": now + 120, "email_verified": True,
        }
        values.update(claims)
        if values["iss"] is None:
            del values["iss"]
        signing = rsa.generate_private_key(public_exponent=65537, key_size=2048) if invalid_signature else key
        return jwt.encode(values, signing, algorithm="RS256", headers={"kid": "test-key"})

    return token


@pytest.mark.parametrize("changes", [
    {"invalid_signature": True}, {"iss": "https://invalid.example.test"}, {"iss": None},
    {"aud": "other-client"}, {"exp": 1}, {"nonce": "wrong"},
    {"email": "legacy@warmline.invalid"}, {"sub": ""},
])
def test_rejects_invalid_google_id_tokens(id_token_factory, changes):
    with pytest.raises(google_identity.GoogleCredentialError):
        google_identity.verify_identity(id_token_factory(**changes), "expected-nonce")


@pytest.mark.parametrize(("claims", "expected"), [
    ({"email": "OWNER@gmail.com"}, True),
    ({"email": "owner@workspace.example", "hd": "workspace.example"}, True),
    ({"email": "owner@third-party.example", "email_verified": True}, False),
    ({"email": "owner@workspace.example", "hd": "workspace.example", "email_verified": False}, False),
])
def test_google_mailbox_authority(id_token_factory, claims, expected):
    identity = google_identity.verify_identity(id_token_factory(**claims), "expected-nonce")
    assert identity.email == claims["email"].lower()
    assert identity.subject == "fake-subject"
    assert identity.mailbox_verified is expected


def test_code_exchange_uses_configured_callback_and_matching_pkce(monkeypatch, id_token_factory):
    settings = get_settings()
    redirect_uri = "http://localhost:8000/auth/google/callback"
    monkeypatch.setattr(settings, "google_redirect_uri", redirect_uri)
    monkeypatch.setattr(settings, "google_client_secret", SecretStr("test-secret"))
    verifier = "x" * 43
    nonce = "expected-nonce"
    auth_url = google_identity.authorization_url("fake-state", nonce, verifier)
    args = parse_qs(urlsplit(auth_url).query)
    assert args["scope"] == ["openid email"]
    assert args["redirect_uri"] == [redirect_uri]
    assert args["code_challenge"] == [
        urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    ]

    def fake_post(url, *, data, timeout, allow_redirects):
        assert url == "https://oauth2.googleapis.com/token"
        assert data["client_secret"] == "test-secret"
        assert data["code_verifier"] == verifier
        assert data["redirect_uri"] == redirect_uri
        assert data["code"] == "fake-code"
        assert timeout == 5
        assert not allow_redirects
        return SimpleNamespace(status_code=200, json=lambda: {"id_token": id_token_factory()})

    monkeypatch.setattr(google_identity.requests, "post", fake_post)
    assert google_identity.exchange_identity("fake-code", nonce, verifier).subject == "fake-subject"
