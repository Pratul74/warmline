from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from app.api.auth import get_current_account
from app.api.faq import get_embed_documents_fn
from app.core.config import get_settings
from app.core.llm import LLMError, LLMRateLimitError
from app.db.models import Account
from app.db.session import DB_ERRORS, get_session
from app.services.faq_pdf import MAX_PDF_BYTES, PdfImportError
from app.services.faq_pdf_preview import (
    PdfImportBusyError,
    PdfPreviewOutputError,
    PdfPreviewRequest,
    PdfReviewTokenError,
    generate_pdf_preview,
    prepare_pdf_review,
)
from app.services.faq_pdf_publish import (
    PdfPreviewResponse,
    PdfPublishChangedError,
    PdfPublishError,
    PdfPublishRequest,
    PdfPublishRowResult,
    add_pdf_preview_status,
    publish_pdf_faqs,
)
from app.services.faq_upload import EmbedDocumentsFn

router = APIRouter(prefix="/faq/pdf", tags=["faq"])
MAX_JSON_BODY_BYTES = 256 * 1024


@router.get("/availability")
async def pdf_import_availability(
    response: Response, _account: Account = Depends(get_current_account)
) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    return {"enabled": get_settings().faq_pdf_import_enabled}


async def _pdf_owner_id(
    account: Account = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> int:
    if not get_settings().faq_pdf_import_enabled:
        raise HTTPException(404, "PDF import is not available.")
    owner_id = account.id
    # Authentication reads the account in a transaction. Release it before reading or processing a PDF.
    try:
        await session.rollback()
    except DB_ERRORS:
        raise HTTPException(503, "Could not verify the session. Please try again.") from None
    return owner_id


async def _read_limited_body(request: Request, media_type: str, max_bytes: int, too_large: str) -> bytes:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != media_type:
        raise HTTPException(415, f"Send the request as {media_type}.")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > max_bytes:
                raise HTTPException(413, too_large)
            body.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "The upload was interrupted.") from None
    return bytes(body)


@router.post("/extract")
async def extract_pdf(
    request: Request, response: Response, owner_id: int = Depends(_pdf_owner_id)
) -> PdfPreviewRequest:
    data = await _read_limited_body(
        request, "application/pdf", MAX_PDF_BYTES, "The PDF is larger than 1 MiB. Upload a smaller PDF."
    )
    try:
        review = await prepare_pdf_review(data, owner_id)
    except PdfImportError as exc:
        raise HTTPException(422, str(exc)) from None
    except PdfImportBusyError:
        raise HTTPException(503, "Another PDF is processing. Please try again shortly.") from None
    except TimeoutError:
        raise HTTPException(504, "PDF extraction timed out. Try uploading a smaller PDF.") from None
    response.headers["Cache-Control"] = "no-store"
    return review


@router.post("/preview")
async def preview_pdf(
    request: Request,
    response: Response,
    owner_id: int = Depends(_pdf_owner_id),
    session: AsyncSession = Depends(get_session),
) -> PdfPreviewResponse:
    data = await _read_limited_body(request, "application/json", MAX_JSON_BODY_BYTES, "The preview is too large.")
    try:
        review = PdfPreviewRequest.model_validate_json(data)
    except ValidationError:
        raise HTTPException(422, "The PDF preview is invalid. Upload the PDF again.") from None
    try:
        preview = await generate_pdf_preview(review, owner_id)
        async with session.begin():
            result = await add_pdf_preview_status(session, owner_id, preview)
    except PdfReviewTokenError:
        raise HTTPException(404, "This PDF review has expired or is unavailable. Upload the PDF again.") from None
    except PdfImportError as exc:
        raise HTTPException(422, str(exc)) from None
    except PdfImportBusyError:
        raise HTTPException(503, "Another PDF is processing. Please try again shortly.") from None
    except LLMRateLimitError:
        raise HTTPException(429, "Gemini is rate limited. Try generating the draft again shortly.") from None
    except PdfPreviewOutputError as exc:
        raise HTTPException(502, str(exc)) from None
    except LLMError:
        raise HTTPException(503, "Gemini could not generate suggestions. Please try again shortly.") from None
    except TimeoutError:
        raise HTTPException(504, "FAQ generation timed out. Try again or upload a shorter PDF.") from None
    except DB_ERRORS:
        raise HTTPException(503, "Could not check existing FAQs. Try generating the draft again.") from None
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/publish")
async def publish_pdf(
    request: Request,
    response: Response,
    owner_id: int = Depends(_pdf_owner_id),
    session: AsyncSession = Depends(get_session),
    embed: EmbedDocumentsFn = Depends(get_embed_documents_fn),
) -> list[PdfPublishRowResult]:
    data = await _read_limited_body(request, "application/json", MAX_JSON_BODY_BYTES, "The selection is too large.")
    try:
        selection = PdfPublishRequest.model_validate_json(data)
    except ValidationError:
        raise HTTPException(
            422, "Select up to 15 entries with questions up to 500 characters and answers up to 2,000 characters."
        ) from None
    try:
        result = await publish_pdf_faqs(session, owner_id, selection, embed)
    except PdfReviewTokenError:
        raise HTTPException(404, "This PDF review has expired or is unavailable. Generate a new preview.") from None
    except PdfPublishError as exc:
        raise HTTPException(422, str(exc)) from None
    except PdfPublishChangedError:
        raise HTTPException(409, "Existing FAQs changed. Nothing was saved. Try publishing again.") from None
    except PdfImportBusyError:
        raise HTTPException(503, "Another PDF is processing. Nothing was saved. Try publishing again.") from None
    except LLMRateLimitError:
        raise HTTPException(429, "Gemini is rate limited. Nothing was saved. Try publishing again shortly.") from None
    except (LLMError, TimeoutError):
        raise HTTPException(503, "Could not publish FAQs. Nothing was saved. Try publishing again.") from None
    except DB_ERRORS:
        # If the connection died during commit, a retry safely skips rows that already committed.
        raise HTTPException(503, "Could not confirm publication. Try publishing the same selection again.") from None
    response.headers["Cache-Control"] = "no-store"
    return result
