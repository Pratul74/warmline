import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, PasswordResetToken
from app.services.accounts import LEGACY_EMAIL, InvalidAccountError, hash_password, validate_password
from app.services.signup_mail import PASSWORD_RESET_MINUTES


class InvalidResetLinkError(Exception):
    pass


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _can_reset_password(account: Account) -> bool:
    return (
        account.email.lower() != LEGACY_EMAIL
        and account.email_verified_at is not None
        and account.password_hash is not None
    )


async def issue_reset_link(session: AsyncSession, email: str) -> tuple[str, str] | None:
    # Issuance and completion take the same owner lock before changing links.
    account = await session.scalar(
        select(Account).where(func.lower(Account.email) == email).with_for_update()
    )
    if account is None or not _can_reset_password(account):
        return None
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    await session.execute(delete(PasswordResetToken).where(
        PasswordResetToken.account_id == account.id, PasswordResetToken.expires_at <= now
    ))
    session.add(PasswordResetToken(
        account_id=account.id, token_hash=hash_reset_token(token),
        expires_at=now + timedelta(minutes=PASSWORD_RESET_MINUTES),
    ))
    return account.email, token


async def reset_password(
    session: AsyncSession, *, token: str, password: str, confirmation: str
) -> None:
    validate_password(password)
    if password != confirmation:
        raise InvalidAccountError("Passwords must match")

    token_hash = hash_reset_token(token)
    account = await session.scalar(
        select(Account)
        .join(PasswordResetToken, PasswordResetToken.account_id == Account.id)
        .where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.expires_at > func.clock_timestamp(),
        )
        .with_for_update(of=Account)
        .execution_options(populate_existing=True)
    )
    if account is None or not _can_reset_password(account):
        raise InvalidResetLinkError

    # A new statement sees any links removed by the transaction we waited for.
    claimed = await session.scalar(
        delete(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == token_hash,
            PasswordResetToken.expires_at > func.clock_timestamp(),
        )
        .returning(PasswordResetToken.token_hash)
    )
    if claimed is None:
        raise InvalidResetLinkError

    account.password_hash = await hash_password(password)
    account.session_version += 1
    await session.execute(delete(PasswordResetToken).where(PasswordResetToken.account_id == account.id))
