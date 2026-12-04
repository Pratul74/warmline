import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Account, GoogleAuthFlow
from app.services.accounts import can_access_owner_account, clean_business_name, find_account_by_email
from app.services.google_identity import GoogleIdentity, authorization_url
from app.services.signup import count_signup_request, hash_signup_token, limit_signup_mail

FLOW_SECONDS = 1800
CALLBACK_SECONDS = 600
GoogleMode = Literal["email", "create", "link", "login"]


class GoogleFlowError(Exception):
    pass


class GoogleConflictError(Exception):
    pass


async def start_google(session: AsyncSession, previous: str, ip: str) -> tuple[str, str]:
    now = datetime.now(UTC)
    await count_signup_request(session, f"google:ip:{ip}", get_settings().signup_requests_per_ip, now)
    browser, state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
    if previous:
        await session.execute(delete(GoogleAuthFlow).where(GoogleAuthFlow.browser_hash == hash_signup_token(previous)))
    await session.execute(delete(GoogleAuthFlow).where(GoogleAuthFlow.expires_at <= now))
    session.add(GoogleAuthFlow(
        browser_hash=hash_signup_token(browser), state_hash=hash_signup_token(state),
        nonce=nonce, verifier=verifier, expires_at=now + timedelta(seconds=CALLBACK_SECONDS),
    ))
    await session.commit()
    return browser, authorization_url(state, nonce, verifier)


async def claim_callback(session: AsyncSession, browser: str, state: str) -> tuple[str, str]:
    flow = await session.scalar(
        select(GoogleAuthFlow).where(
            GoogleAuthFlow.browser_hash == hash_signup_token(browser),
            GoogleAuthFlow.state_hash == hash_signup_token(state),
            GoogleAuthFlow.expires_at > func.clock_timestamp(),
        ).with_for_update()
    )
    if flow is None or not flow.nonce or not flow.verifier:
        raise GoogleFlowError
    nonce, verifier = flow.nonce, flow.verifier
    flow.state_hash = flow.nonce = flow.verifier = None
    await session.commit()
    return nonce, verifier


async def store_identity(session: AsyncSession, browser: str, identity: GoogleIdentity) -> None:
    result = await session.execute(
        update(GoogleAuthFlow).where(
            GoogleAuthFlow.browser_hash == hash_signup_token(browser),
            GoogleAuthFlow.state_hash.is_(None),
            GoogleAuthFlow.google_sub.is_(None),
            GoogleAuthFlow.expires_at > func.clock_timestamp(),
        ).values(
            google_sub=identity.subject, email=identity.email,
            mailbox_verified=identity.mailbox_verified,
            expires_at=datetime.now(UTC) + timedelta(seconds=FLOW_SECONDS),
        ).returning(GoogleAuthFlow.browser_hash)
    )
    if result.scalar_one_or_none() is None:
        raise GoogleFlowError
    await session.commit()


async def _pending(session: AsyncSession, browser: str, *, lock: bool = False) -> GoogleAuthFlow:
    query = select(GoogleAuthFlow).where(
        GoogleAuthFlow.browser_hash == hash_signup_token(browser),
        GoogleAuthFlow.google_sub.is_not(None),
        GoogleAuthFlow.expires_at > func.clock_timestamp(),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    flow = await session.scalar(query)
    if flow is None:
        raise GoogleFlowError
    return flow


async def _account_by_subject(session: AsyncSession, flow: GoogleAuthFlow) -> Account | None:
    return await session.scalar(select(Account).where(Account.google_sub == flow.google_sub))


async def pending_google(session: AsyncSession, browser: str) -> tuple[GoogleMode, str]:
    flow = await _pending(session, browser)
    assert flow.email is not None
    if await _account_by_subject(session, flow) is not None:
        return "login", flow.email
    if not flow.mailbox_verified:
        return "email", flow.email
    match = await find_account_by_email(session, flow.email)
    return ("link" if match is not None else "create"), flow.email


async def request_google_email(session: AsyncSession, browser: str, ip: str) -> tuple[str, str]:
    flow = await _pending(session, browser)
    assert flow.email is not None
    if flow.mailbox_verified or await _account_by_subject(session, flow) is not None:
        raise GoogleFlowError
    await limit_signup_mail(session, email=flow.email, ip=ip)
    flow = await _pending(session, browser, lock=True)
    if flow.mailbox_verified:
        raise GoogleFlowError
    token = secrets.token_urlsafe(32)
    flow.email_code_hash = hash_signup_token(token)
    flow.email_code_expires_at = min(
        flow.expires_at, datetime.now(UTC) + timedelta(minutes=get_settings().signup_token_minutes)
    )
    assert flow.email is not None
    await session.commit()
    return flow.email, token


async def verify_google_email(session: AsyncSession, browser: str, token: str) -> None:
    flow = await _pending(session, browser, lock=True)
    if (
        not flow.email_code_hash or not flow.email_code_expires_at
        or flow.email_code_expires_at <= datetime.now(UTC)
        or not secrets.compare_digest(flow.email_code_hash, hash_signup_token(token))
    ):
        raise GoogleFlowError
    flow.mailbox_verified = True
    flow.email_code_hash = flow.email_code_expires_at = None
    await session.commit()


async def complete_google(
    session: AsyncSession, browser: str, *, business_name: str | None = None,
    link_account_id: int | None = None,
) -> Account:
    flow = await _pending(session, browser, lock=True)
    assert flow.email is not None and flow.google_sub is not None
    account = await _account_by_subject(session, flow)
    if account is not None:
        if not can_access_owner_account(account) or link_account_id is not None:
            raise GoogleConflictError
    elif not flow.mailbox_verified:
        raise GoogleFlowError
    else:
        # The email index protects inserts, while a row lock protects updates to
        # an existing owner when two linking requests arrive together.
        account = await session.scalar(
            select(Account)
            .where(func.lower(Account.email) == flow.email)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if link_account_id is not None:
            if account is None or account.id != link_account_id or account.google_sub is not None:
                raise GoogleConflictError
            account.google_sub = flow.google_sub
            account.email_verified_at = account.email_verified_at or datetime.now(UTC)
        elif account is None and business_name is not None:
            account = Account(
                email=flow.email, business_name=clean_business_name(business_name),
                google_sub=flow.google_sub, email_verified_at=datetime.now(UTC),
            )
            session.add(account)
        else:
            raise GoogleConflictError
    await session.delete(flow)
    await session.commit()
    return account
