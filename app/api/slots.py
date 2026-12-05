import logging
from collections.abc import Awaitable
from datetime import UTC, date, datetime, time
from typing import TypeVar

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_account
from app.core.config import get_settings
from app.db.models import Account, Slot
from app.db.session import DB_ERRORS, get_session
from app.services.booking import (
    InvalidBookingRequestError,
    SlotInPastError,
    SlotNotFoundError,
    SlotUnavailableError,
)
from app.services.slots import (
    SlotStatus,
    create_slot,
    edit_slot,
    list_slots,
    local_slot_window,
    remove_slot,
    slot_status,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/slots", tags=["slots"])
T = TypeVar("T")


class SlotTimes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    start_time: time
    end_time: time

    def window(self) -> dict[str, datetime]:
        try:
            start, end = local_slot_window(
                self.date, self.start_time, self.end_time, get_settings().business_tz
            )
        except InvalidBookingRequestError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"start_at": start, "end_at": end}


class SlotResponse(BaseModel):
    id: int
    start_at: datetime
    end_at: datetime
    status: SlotStatus


class ScheduleResponse(BaseModel):
    timezone: str
    slots: list[SlotResponse]


def _response(slot: Slot, now: datetime) -> SlotResponse:
    tz = get_settings().business_tz
    return SlotResponse(
        id=slot.id,
        start_at=slot.start_at.astimezone(tz),
        end_at=slot.end_at.astimezone(tz),
        status=slot_status(slot, now),
    )


async def _run(session: AsyncSession, work: Awaitable[T], *, commit: bool = True) -> T:
    try:
        result = await work
        if commit:
            await session.commit()
        return result
    except SlotNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidBookingRequestError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (SlotInPastError, SlotUnavailableError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DB_ERRORS as exc:
        logger.exception("Database error while handling a slot request")
        await session.rollback()
        raise HTTPException(
            status_code=503, detail="Service temporarily unavailable, please try again"
        ) from exc


@router.get("", response_model=ScheduleResponse)
async def list_all(
    account: Account = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> ScheduleResponse:
    slots = await _run(session, list_slots(session, account_id=account.id), commit=False)
    now = datetime.now(UTC)
    return ScheduleResponse(
        timezone=get_settings().business_timezone, slots=[_response(slot, now) for slot in slots]
    )


@router.post("", response_model=SlotResponse, status_code=201)
async def create(
    body: SlotTimes,
    account: Account = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> SlotResponse:
    slot = await _run(session, create_slot(session, account_id=account.id, **body.window()))
    return _response(slot, datetime.now(UTC))


@router.patch("/{slot_id}", response_model=SlotResponse)
async def edit(
    slot_id: int,
    body: SlotTimes,
    account: Account = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> SlotResponse:
    work = edit_slot(session, account_id=account.id, slot_id=slot_id, **body.window())
    slot = await _run(session, work)
    return _response(slot, datetime.now(UTC))


@router.delete("/{slot_id}", status_code=204)
async def remove(
    slot_id: int,
    account: Account = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> None:
    await _run(session, remove_slot(session, account_id=account.id, slot_id=slot_id))
