import hashlib
import secrets
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from urllib.parse import urlencode

import requests
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2 import id_token

from app.core.config import get_settings
from app.services.accounts import LEGACY_EMAIL
from app.services.emails import canonicalize_email, email_problem

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_TIMEOUT = 5


class GoogleCredentialError(Exception):
    pass


class GoogleUnavailableError(Exception):
    pass


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    mailbox_verified: bool


def authorization_url(state: str, nonce: str, verifier: str) -> str:
    settings = get_settings()
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return f"{AUTH_ENDPOINT}?" + urlencode({
        "response_type": "code",
        "scope": "openid email",
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


def verify_identity(raw_token: str, nonce: str) -> GoogleIdentity:
    settings = get_settings()
    with requests.Session() as session:
        transport = Request(session=session)

        def fetch_keys(url, method="GET", body=None, headers=None, **kwargs):
            return transport(url, method=method, body=body, headers=headers, timeout=GOOGLE_TIMEOUT)

        try:
            claims = id_token.verify_oauth2_token(raw_token, fetch_keys, settings.google_client_id)
        except TransportError:
            raise GoogleUnavailableError from None
        except (KeyError, ValueError, GoogleAuthError):
            raise GoogleCredentialError from None

    returned_nonce = claims.get("nonce")
    subject = claims.get("sub")
    email = claims.get("email")
    if (
        not isinstance(returned_nonce, str)
        or not returned_nonce.isascii()
        or not secrets.compare_digest(nonce, returned_nonce)
        or not isinstance(subject, str)
        or not 1 <= len(subject) <= 255
        or not subject.isascii()
        or not subject.isprintable()
        or not isinstance(email, str)
    ):
        raise GoogleCredentialError
    email = canonicalize_email(email)
    if email == LEGACY_EMAIL or email_problem(email):
        raise GoogleCredentialError
    hosted_domain = claims.get("hd")
    authoritative = email.endswith("@gmail.com") or (
        claims.get("email_verified") is True and isinstance(hosted_domain, str) and bool(hosted_domain)
    )
    return GoogleIdentity(subject, email, authoritative)


def exchange_identity(code: str, nonce: str, verifier: str) -> GoogleIdentity:
    settings = get_settings()
    try:
        response = requests.post(
            TOKEN_ENDPOINT,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": settings.google_redirect_uri,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
            },
            timeout=GOOGLE_TIMEOUT,
            allow_redirects=False,
        )
    except requests.RequestException:
        raise GoogleUnavailableError from None
    if response.status_code == 429 or response.status_code >= 500:
        raise GoogleUnavailableError
    if response.status_code != 200:
        raise GoogleCredentialError
    try:
        payload = response.json()
    except ValueError:
        raise GoogleUnavailableError from None
    token = payload.get("id_token") if isinstance(payload, dict) else None
    if not isinstance(token, str):
        raise GoogleCredentialError
    return verify_identity(token, nonce)
