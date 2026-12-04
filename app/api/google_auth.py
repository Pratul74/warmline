import asyncio
import logging
import re
from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import AuthRoute, get_current_account, owner_session
from app.api.schemas import GoogleCompleteRequest, GoogleEmailProofRequest, TokenResponse
from app.core.config import get_settings
from app.db.models import Account
from app.db.session import DB_ERRORS, get_session
from app.services.accounts import InvalidAccountError
from app.services.google_identity import (
    GoogleCredentialError, GoogleIdentity, GoogleUnavailableError, exchange_identity,
)
from app.services.google_signin import (
    FLOW_SECONDS, GoogleConflictError, GoogleFlowError, claim_callback, complete_google,
    pending_google, request_google_email, start_google, store_identity, verify_google_email,
)
from app.services.signup import SignupRateLimitError
from app.services.signup_mail import send_google_verification_email

logger = logging.getLogger(__name__)
COOKIE = "warmline_google_flow"
SECRET_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


class GoogleCallbackLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn's access record includes the request target as its third argument.
        args = record.args
        return not (
            isinstance(args, tuple) and len(args) == 5
            and str(args[2]).partition("?")[0].rstrip("/") == "/auth/google/callback"
        )


logging.getLogger("uvicorn.access").addFilter(GoogleCallbackLogFilter())


class GoogleRoute(AuthRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await handler(request)
            except GoogleFlowError:
                raise HTTPException(
                    400, "This Google sign-in or email link is invalid or expired. Please try again."
                ) from None
            except (GoogleConflictError, IntegrityError):
                raise HTTPException(409, "Account details changed. Check the account and try again.") from None
            except InvalidAccountError as exc:
                raise HTTPException(422, str(exc)) from None
            except SignupRateLimitError as exc:
                raise HTTPException(429, "Too many signup requests. Try again later.", {
                    "Retry-After": str(exc.retry_after),
                }) from None
            except DB_ERRORS:
                logger.error("Database error during Google sign-in")
                raise HTTPException(503, "Google sign-in is temporarily unavailable.") from None
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

        return handle


router = APIRouter(prefix="/auth/google", tags=["auth"], route_class=GoogleRoute)


def _browser(request: Request) -> str:
    value = request.cookies.get(COOKIE, "")
    return value if SECRET_PATTERN.fullmatch(value) else ""


def _require_origin(request: Request) -> None:
    frontend = urlsplit(get_settings().public_chat_base_url)
    if request.headers.get("origin") != f"{frontend.scheme}://{frontend.netloc}":
        raise HTTPException(403, "Google sign-in must be started from Warmline.")


def _enabled() -> None:
    if not get_settings().google_signin_enabled:
        raise HTTPException(503, "Google sign-in is unavailable.")


def _set_flow_cookie(response: Response, browser: str) -> None:
    response.set_cookie(
        COOKIE, browser, max_age=FLOW_SECONDS, httponly=True, samesite="lax",
        secure=get_settings().google_redirect_uri.startswith("https://"),
        path=_cookie_path(),
    )


def _cookie_path() -> str:
    return urlsplit(get_settings().google_redirect_uri).path.removesuffix("/callback")


def get_google_provider() -> Callable[[str, str, str], GoogleIdentity]:
    return exchange_identity


def get_google_sender() -> Callable[[str, str], None]:
    return send_google_verification_email


@router.post("/start", dependencies=[Depends(_require_origin), Depends(_enabled)])
async def start(
    request: Request, response: Response, session: AsyncSession = Depends(get_session)
) -> dict[str, str]:
    ip = request.client.host if request.client else "unknown"
    browser, url = await start_google(session, _browser(request), ip)
    _set_flow_cookie(response, browser)
    return {"url": url}


@router.get("/callback", dependencies=[Depends(_enabled)])
async def callback(
    request: Request,
    session: AsyncSession = Depends(get_session),
    provider: Callable[[str, str, str], GoogleIdentity] = Depends(get_google_provider),
) -> RedirectResponse:
    frontend = f"{get_settings().public_chat_base_url}/auth/google"
    browser, state = _browser(request), request.query_params.get("state", "")
    code = request.query_params.get("code", "")
    try:
        if not browser or not SECRET_PATTERN.fullmatch(state):
            raise GoogleFlowError
        nonce, verifier = await claim_callback(session, browser, state)
        if not 1 <= len(code) <= 2048 or request.query_params.get("error"):
            raise GoogleCredentialError
        identity = await asyncio.to_thread(provider, code, nonce, verifier)
        await store_identity(session, browser, identity)
    except (GoogleFlowError, GoogleCredentialError, GoogleUnavailableError):
        return RedirectResponse(f"{frontend}?error=google", status_code=303)
    response = RedirectResponse(frontend, status_code=303)
    _set_flow_cookie(response, browser)
    return response


@router.get("/pending", dependencies=[Depends(_enabled)])
async def pending(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict[str, str]:
    if request.headers.get("origin"):
        _require_origin(request)
    mode, email = await pending_google(session, _browser(request))
    return {"mode": mode, "email": email}


@router.post("/email", status_code=202, dependencies=[Depends(_require_origin), Depends(_enabled)])
async def send_email(
    request: Request, background: BackgroundTasks, session: AsyncSession = Depends(get_session),
    sender: Callable[[str, str], None] = Depends(get_google_sender),
) -> dict[str, str]:
    ip = request.client.host if request.client else "unknown"
    delivery = await request_google_email(session, _browser(request), ip)
    background.add_task(sender, *delivery)
    return {"message": "Check your email for a verification link."}


@router.post("/verify-email", dependencies=[Depends(_require_origin), Depends(_enabled)])
async def verify_email(
    body: GoogleEmailProofRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> dict[str, bool]:
    await verify_google_email(session, _browser(request), body.token)
    return {"verified": True}


@router.post("/complete", dependencies=[Depends(_require_origin), Depends(_enabled)])
async def complete(
    body: GoogleCompleteRequest, request: Request, response: Response,
    session: AsyncSession = Depends(get_session),
) -> TokenResponse:
    account = await complete_google(session, _browser(request), business_name=body.business_name)
    response.delete_cookie(COOKIE, path=_cookie_path())
    return owner_session(account)


@router.post("/link", dependencies=[Depends(_require_origin), Depends(_enabled)])
async def link(
    request: Request, response: Response, account: Account = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> TokenResponse:
    linked = await complete_google(session, _browser(request), link_account_id=account.id)
    response.delete_cookie(COOKIE, path=_cookie_path())
    return owner_session(linked)
