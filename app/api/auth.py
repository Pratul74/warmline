import logging
from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import AccountResponse, FinishSignupRequest, LoginRequest, RegisterRequest, TokenResponse
from app.core.config import get_settings
from app.db.models import Account
from app.db.session import DB_ERRORS, get_session
from app.services.accounts import (
    InvalidAccountError,
    InvalidTokenError,
    authenticate,
    can_access_owner_account,
    create_access_token,
    decode_access_token,
    get_account,
)
from app.services.signup import InvalidSignupLinkError, SignupRateLimitError, finish_signup, start_signup
from app.services.signup_mail import send_signup_email

logger = logging.getLogger(__name__)


class AuthRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(status_code=422, detail="Check the form fields and try again") from None

        return handle


router = APIRouter(prefix="/auth", tags=["auth"], route_class=AuthRoute)

_bearer = HTTPBearer(auto_error=False)

_DB_UNAVAILABLE = HTTPException(
    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    detail="Service temporarily unavailable, please try again",
)

_NOT_AUTHENTICATED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_account(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> Account:
    if credentials is None:
        raise _NOT_AUTHENTICATED
    try:
        account_id = decode_access_token(credentials.credentials)
    except InvalidTokenError:
        raise _NOT_AUTHENTICATED
    try:
        account = await get_account(session, account_id)
    except DB_ERRORS:
        logger.exception("Database error while checking an access token")
        raise _DB_UNAVAILABLE
    if account is None or not can_access_owner_account(account):
        raise _NOT_AUTHENTICATED
    return account


def _account_response(account: Account) -> AccountResponse:
    return AccountResponse(id=account.id, email=account.email, business_name=account.business_name)


def get_signup_sender() -> Callable[[str, str], None]:
    return send_signup_email


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
@router.post("/register/resend", status_code=status.HTTP_202_ACCEPTED)
async def register(
    body: RegisterRequest,
    request: Request,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    sender: Callable[[str, str], None] = Depends(get_signup_sender),
) -> dict[str, str]:
    try:
        delivery = await start_signup(
            session, email=body.email, ip=request.client.host if request.client else "unknown"
        )
    except InvalidAccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except SignupRateLimitError as exc:
        raise HTTPException(
            status_code=429, detail="Too many signup requests. Try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from None
    except DB_ERRORS:
        logger.error("Database error while starting signup")
        raise _DB_UNAVAILABLE from None
    if delivery:
        background.add_task(sender, *delivery)
    return {"message": "If you can sign up with this address, we'll send you a link."}


@router.post("/register/complete", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
async def complete_registration(
    body: FinishSignupRequest, session: AsyncSession = Depends(get_session)
) -> AccountResponse:
    try:
        account = await finish_signup(
            session, token=body.token, password=body.password, business_name=body.business_name
        )
        await session.commit()
    except InvalidAccountError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except InvalidSignupLinkError:
        await session.rollback()
        raise HTTPException(
            status_code=400, detail="This signup link is invalid or expired. Request a new one."
        ) from None
    except DB_ERRORS:
        logger.error("Database error while completing signup")
        raise _DB_UNAVAILABLE from None
    return _account_response(account)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: AsyncSession = Depends(get_session)) -> TokenResponse:
    try:
        account = await authenticate(session, email=body.email, password=body.password)
    except DB_ERRORS:
        logger.exception("Database error during login")
        raise _DB_UNAVAILABLE
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return owner_session(account)


def owner_session(account: Account) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(account.id),
        expires_in=get_settings().access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=AccountResponse)
async def me(account: Account = Depends(get_current_account)) -> AccountResponse:
    return _account_response(account)
