import hashlib
import hmac
import math
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, func, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Account, SignupRateLimit, SignupToken
from app.services.accounts import (
    LEGACY_EMAIL,
    EmailTakenError,
    InvalidAccountError,
    find_account_by_email,
    register_account,
)
from app.services.emails import canonicalize_email, email_problem


class SignupRateLimitError(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class InvalidSignupLinkError(Exception):
    pass


def hash_signup_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def count_signup_request(
    session: AsyncSession, scope: str, limit: int, now: datetime, *, window_seconds: int | None = None
) -> None:
    settings = get_settings()
    key = hmac.digest(
        settings.secret_key.get_secret_value().encode(), scope.encode(), "sha256"
    ).hex()
    if window_seconds is None:
        window_seconds = settings.signup_rate_window_seconds
    window_end = now + timedelta(seconds=window_seconds)
    counter = SignupRateLimit
    expired = counter.expires_at <= now
    statement = (
        insert(counter)
        .values(key_hash=key, expires_at=window_end, count=1)
        .on_conflict_do_update(
            index_elements=[counter.key_hash],
            set_={
                "count": case((expired, 1), else_=counter.count + 1),
                "expires_at": case((expired, window_end), else_=counter.expires_at),
            },
            where=or_(expired, counter.count < limit),
        )
        .returning(counter.count)
    )
    if await session.scalar(statement) is None:
        retry_at = await session.get(counter, key)
        assert retry_at is not None
        raise SignupRateLimitError(max(1, math.ceil((retry_at.expires_at - now).total_seconds())))


async def limit_signup_mail(
    session: AsyncSession, *, email: str, ip: str, purpose: str = "signup"
) -> None:
    settings = get_settings()
    now = datetime.now(UTC)
    try:
        await count_signup_request(session, f"{purpose}:ip:{ip}", settings.signup_requests_per_ip, now)
        await count_signup_request(session, f"{purpose}:email:{email}", settings.signup_requests_per_email, now)
    except SignupRateLimitError:
        await session.commit()
        raise
    await session.commit()


async def start_signup(session: AsyncSession, *, email: str, ip: str) -> tuple[str, str] | None:
    email = canonicalize_email(email)
    if email_problem(email):
        raise InvalidAccountError("Enter a valid email address")
    await limit_signup_mail(session, email=email, ip=ip)
    settings = get_settings()
    now = datetime.now(UTC)
    if email == LEGACY_EMAIL or await find_account_by_email(session, email) is not None:
        return None
    token = secrets.token_urlsafe(32)
    await session.execute(delete(SignupToken).where(SignupToken.expires_at <= now))
    session.add(SignupToken(
        token_hash=hash_signup_token(token),
        email=email,
        expires_at=now + timedelta(minutes=settings.signup_token_minutes),
    ))
    await session.commit()
    return email, token


async def finish_signup(
    session: AsyncSession, *, token: str, password: str, business_name: str
) -> Account:
    # PostgreSQL lets only one transaction delete this row. Account creation and
    # token consumption are committed together by the caller.
    email = await session.scalar(
        delete(SignupToken)
        .where(SignupToken.token_hash == hash_signup_token(token), SignupToken.expires_at > func.clock_timestamp())
        .returning(SignupToken.email)
    )
    if email is None:
        raise InvalidSignupLinkError
    try:
        return await register_account(
            session, email=email, password=password, business_name=business_name,
            email_verified_at=datetime.now(UTC),
        )
    except EmailTakenError:
        raise InvalidSignupLinkError from None
