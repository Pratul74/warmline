import logging

from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.faq import router as faq_router
from app.api.faq_pdf import router as faq_pdf_router
from app.api.google_auth import router as google_auth_router
from app.api.integrations import router as integrations_router
from app.api.public_chat import router as public_chat_router
from app.api.slots import router as slots_router
from app.core.config import get_settings
from app.db.session import DB_ERRORS, get_session

logging.basicConfig(
    level=get_settings().log_level,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Warmline - A Sales and support Agent"
)


def configure_cors(app: FastAPI, origins: list[str], *, google_signin: bool = False) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After"],
        allow_credentials=google_signin,
    )


configure_cors(app, get_settings().cors_origins, google_signin=get_settings().google_signin_enabled)
app.include_router(auth_router)
app.include_router(google_auth_router)
app.include_router(chat_router)
app.include_router(faq_router)
app.include_router(faq_pdf_router)
app.include_router(integrations_router)
app.include_router(public_chat_router)
app.include_router(slots_router)

@app.get("/")
async def root():
    return {
        "Warmline": "A Sales and support Agent"
    }
@app.get("/health")
async def health(session: AsyncSession = Depends(get_session)):
    try:
        await session.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "database": "connected",
        }
    except DB_ERRORS:
        logger.exception("Health check could not reach the database")
        raise HTTPException(
            status_code=503,
            detail={"status": "unhealthy", "database": "disconnected"},
        )
