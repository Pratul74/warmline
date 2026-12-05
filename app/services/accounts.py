from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from functools import cache

import jwt
from pwdlib import PasswordHash
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Account
from app.services.emails import canonicalize_email, email_problem

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
MAX_BUSINESS_NAME_LENGTH = 200
LEGACY_EMAIL = "legacy@warmline.invalid"

_password_hash = PasswordHash.recommended()


class InvalidAccountError(ValueError):
    """Registration data breaks a rule (email shape, password length, empty name)."""


class EmailTakenError(Exception):
    """An account with this email already exists."""


class InvalidTokenError(Exception):
    """The access token is missing, expired, tampered with or malformed."""


def _clean_registration(email: str, password: str, business_name: str) -> tuple[str, str]:
    canonical_email = canonicalize_email(email)
    problem = email_problem(canonical_email)
    if problem is not None:
        raise InvalidAccountError(problem)
    validate_password(password)
    return canonical_email, clean_business_name(business_name)


def validate_password(password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise InvalidAccountError(
            f"password must be {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters"
        )


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_password_hash.hash, password)


def clean_business_name(business_name: str) -> str:
    clean_name = business_name.strip()
    if not clean_name or len(clean_name) > MAX_BUSINESS_NAME_LENGTH:
        raise InvalidAccountError(f"business name must be 1 to {MAX_BUSINESS_NAME_LENGTH} characters")
    return clean_name


async def register_account(
    session: AsyncSession, *, email: str, password: str, business_name: str,
    email_verified_at: datetime,
) -> Account:
    canonical_email, clean_name = _clean_registration(email, password, business_name)
    if canonical_email == LEGACY_EMAIL:
        raise InvalidAccountError("This signup link is invalid or expired")
    password_hash = await hash_password(password)
    account = Account(
        email=canonical_email, password_hash=password_hash, business_name=clean_name,
        email_verified_at=email_verified_at,
    )
    try:
        async with session.begin_nested():
            session.add(account)
    except IntegrityError as exc:
        raise EmailTakenError("An account with this email already exists") from exc
    return account


@cache
def _dummy_hash() -> str:
    return _password_hash.hash("dummy password used only to spend time")


async def find_account_by_email(session: AsyncSession, email: str) -> Account | None:
    return await session.scalar(
        select(Account).where(func.lower(Account.email) == canonicalize_email(email))
    )


def can_access_owner_account(account: Account) -> bool:
    return (
        canonicalize_email(account.email) != LEGACY_EMAIL
        and (account.pre_verification_signup or account.email_verified_at is not None)
    )


async def authenticate(session: AsyncSession, *, email: str, password: str) -> Account | None:
    if len(password) > MAX_PASSWORD_LENGTH:
        return None
    account = await find_account_by_email(session, email)
    if account is None or account.password_hash is None or not can_access_owner_account(account):
        await asyncio.to_thread(_password_hash.verify, password, _dummy_hash())
        return None
    if not await asyncio.to_thread(_password_hash.verify, password, account.password_hash):
        return None
    return account


def create_access_token(account_id: int, *, session_version: int = 0, now: datetime | None = None) -> str:
    settings = get_settings()
    issued_at = now or datetime.now(UTC)
    payload = {
        "sub": str(account_id),
        "session_version": session_version,
        "iat": issued_at,
        "exp": issued_at + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(payload, settings.secret_key.get_secret_value(), algorithm=settings.algorithm)


def decode_access_token(token: str) -> int:
    account_id, _ = decode_owner_session(token)
    return account_id


def decode_owner_session(token: str) -> tuple[int, int]:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=[settings.algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
        version = payload.get("session_version", 0)
        if type(version) is not int or version < 0:
            raise ValueError("Invalid session version")
        return int(payload["sub"]), version
    except (jwt.PyJWTError, ValueError) as exc:
        raise InvalidTokenError("Invalid or expired token") from exc


async def get_account(session: AsyncSession, account_id: int) -> Account | None:
    return await session.scalar(select(Account).where(Account.id == account_id))
