import asyncio
import hmac
from time import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Integer, Text, and_, column, func, select, values
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import LLMError
from app.db.models import FaqEntry
from app.services.faq_pdf_preview import (
    MAX_PDF_SUGGESTIONS,
    PDF_IMPORT_TIMEOUT_SECONDS,
    PRIVATE_TEXT_MESSAGE,
    PdfFaqPreview,
    PdfFaqSuggestion,
    PdfReviewTokenError,
    contains_private_text,
    pdf_import_slot,
    sign_pdf_step,
)
from app.services.faq_upload import EmbedDocumentsFn, FaqRow, question_key

PDF_PUBLISH_TOKEN_SECONDS = 60 * 60
PreviewStatus = Literal["new", "duplicate", "conflict"]
PublishStatus = Literal["published", "duplicate", "conflict"]
DraftIndex = Annotated[int, Field(ge=0, lt=MAX_PDF_SUGGESTIONS)]
PublishToken = Annotated[str, StringConstraints(pattern=r"^\d{1,12}\.\d{1,2}\.[0-9a-f]{64}$")]


class PdfPublishError(ValueError):
    """The selected rows need a correction before they can be published."""


class PdfPublishChangedError(Exception):
    """An existing row disappeared during publication; rechecking is required."""


class PdfPreviewItem(PdfFaqSuggestion):
    index: DraftIndex
    status: PreviewStatus
    existing_answer: str | None = None


class PdfPreviewResponse(BaseModel):
    publish_token: PublishToken
    suggestions: list[PdfPreviewItem]


class PdfPublishItem(FaqRow):
    model_config = ConfigDict(extra="forbid", strict=True)
    index: DraftIndex


class PdfPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    publish_token: PublishToken
    entries: Annotated[list[PdfPublishItem], Field(min_length=1, max_length=MAX_PDF_SUGGESTIONS)]


class PdfPublishRowResult(BaseModel):
    index: DraftIndex
    status: PublishStatus
    existing_answer: str | None = None


def _question_key_sql(question):
    return func.lower(func.btrim(question))


async def _published_matches(
    session: AsyncSession, account_id: int, rows: list[tuple[int, FaqRow]]
) -> dict[int, tuple[str, str | None]]:
    if not rows:
        return {}
    candidates = values(column("position", Integer), column("question", Text), name="candidates").data(
        [(position, row.question) for position, row in rows]
    )
    key = _question_key_sql(candidates.c.question)
    result = await session.execute(
        select(candidates.c.position, key.label("key"), FaqEntry.answer)
        .select_from(candidates)
        .outerjoin(
            FaqEntry,
            and_(FaqEntry.account_id == account_id, _question_key_sql(FaqEntry.question) == key),
        )
    )
    return {row.position: (row.key, row.answer) for row in result}


def _status(answer: str, existing_answer: str | None) -> PreviewStatus:
    if existing_answer is None:
        return "new"
    return "duplicate" if existing_answer == answer else "conflict"


async def add_pdf_preview_status(
    session: AsyncSession, account_id: int, preview: PdfFaqPreview
) -> PdfPreviewResponse:
    rows = list(enumerate(preview.suggestions))
    matches = await _published_matches(session, account_id, rows)
    expires = int(time()) + PDF_PUBLISH_TOKEN_SECONDS
    count = str(len(rows))
    signature = sign_pdf_step("publish", account_id, expires, count)
    return PdfPreviewResponse(
        publish_token=f"{expires}.{count}.{signature}",
        suggestions=[
            PdfPreviewItem(
                **row.model_dump(), index=index, status=_status(row.answer, matches[index][1]),
                existing_answer=matches[index][1],
            )
            for index, row in rows
        ],
    )


def _validate_publish(request: PdfPublishRequest, account_id: int) -> None:
    expires, count, signature = request.publish_token.split(".")
    expected = sign_pdf_step("publish", account_id, int(expires), count)
    if int(expires) <= time() or not hmac.compare_digest(signature, expected):
        raise PdfReviewTokenError
    indices = {row.index for row in request.entries}
    if len(indices) != len(request.entries) or any(index >= int(count) for index in indices):
        raise PdfPublishError("Select each reviewed FAQ at most once, then try again.")
    questions = {question_key(row.question) for row in request.entries}
    if len(questions) != len(request.entries):
        raise PdfPublishError("Select only one answer for each question, then try again.")
    if any(contains_private_text(row.question) or contains_private_text(row.answer) for row in request.entries):
        raise PdfPublishError(PRIVATE_TEXT_MESSAGE)


async def publish_pdf_faqs(
    session: AsyncSession, account_id: int, request: PdfPublishRequest, embed: EmbedDocumentsFn
) -> list[PdfPublishRowResult]:
    _validate_publish(request, account_id)
    rows = [(row.index, row) for row in request.entries]
    async with session.begin():
        matches = await _published_matches(session, account_id, rows)
    if len({key for key, _ in matches.values()}) != len(rows):
        raise PdfPublishError("Select only one answer for each question, then try again.")

    new_rows = [row for row in request.entries if matches[row.index][1] is None]
    inserted: set[str] = set()
    if new_rows:
        # Give concurrent PDF writes a consistent lock acquisition order.
        new_rows.sort(key=lambda row: matches[row.index][0])
        async with pdf_import_slot():
            async with asyncio.timeout(PDF_IMPORT_TIMEOUT_SECONDS):
                vectors = await embed([(row.question, row.answer) for row in new_rows])
        if len(vectors) != len(new_rows):
            raise LLMError("Gemini returned an unexpected number of embeddings")

        key = _question_key_sql(FaqEntry.question)
        statement = insert(FaqEntry).values([
            {"account_id": account_id, "question": row.question, "answer": row.answer, "embedding": vector}
            for row, vector in zip(new_rows, vectors, strict=True)
        ]).on_conflict_do_nothing(index_elements=[FaqEntry.account_id, key]).returning(key)
        async with session.begin():
            inserted = set((await session.scalars(statement)).all())
            skipped = [(index, row) for index, row in rows if matches[index][0] not in inserted]
            matches.update(await _published_matches(session, account_id, skipped))
            if any(matches[index][1] is None for index, _ in skipped):
                raise PdfPublishChangedError

    results = []
    for index, row in rows:
        key, answer = matches[index]
        if key in inserted:
            results.append(PdfPublishRowResult(index=index, status="published"))
        else:
            results.append(PdfPublishRowResult(
                index=index, status="duplicate" if answer == row.answer else "conflict", existing_answer=answer,
            ))
    return results
