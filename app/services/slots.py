from datetime import UTC, date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, Slot
from app.services.booking import (
    InvalidBookingRequestError,
    SlotInPastError,
    SlotNotFoundError,
    SlotUnavailableError,
)

SlotStatus = Literal["available", "booked", "past"]


class SlotOverlapError(SlotUnavailableError):
    """Another slot already covers part of the requested time."""


def _local_instant(day: date, value: time, tz: ZoneInfo) -> datetime:
    if value.tzinfo is not None or value.second or value.microsecond:
        raise InvalidBookingRequestError("Use local times in HH:MM format.")
    local = datetime.combine(day, value, tzinfo=tz)
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise InvalidBookingRequestError(
            "This time is skipped or repeated when the clocks change. Choose another time."
        )
    try:
        return local.astimezone(UTC)
    except OverflowError as exc:
        raise InvalidBookingRequestError("This date is outside the supported range.") from exc


def local_slot_window(
    day: date, start: time, end: time, tz: ZoneInfo
) -> tuple[datetime, datetime]:
    return _local_instant(day, start, tz), _local_instant(day, end, tz)


def slot_status(slot: Slot, now: datetime) -> SlotStatus:
    if slot.start_at <= now:
        return "past"
    return "booked" if slot.booked_by_lead_id is not None else "available"


async def list_slots(session: AsyncSession, *, account_id: int) -> list[Slot]:
    stmt = select(Slot).where(Slot.account_id == account_id).order_by(Slot.start_at)
    return list((await session.scalars(stmt)).all())


async def _lock_schedule(session: AsyncSession, account_id: int) -> None:
    stmt = select(Account.id).where(Account.id == account_id).with_for_update(key_share=True)
    await session.execute(stmt)


async def _lock_available_slot(
    session: AsyncSession, *, account_id: int, slot_id: int
) -> Slot:
    stmt = (
        select(Slot)
        .where(Slot.account_id == account_id, Slot.id == slot_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    slot = (await session.scalars(stmt)).one_or_none()
    if slot is None:
        raise SlotNotFoundError("Slot not found.")
    if slot.booked_by_lead_id is not None:
        raise SlotUnavailableError("Booked slots cannot be changed.")
    if slot.start_at <= datetime.now(UTC):
        raise SlotInPastError("This slot has already started.")
    return slot


async def _validate_window(
    session: AsyncSession,
    *,
    account_id: int,
    start_at: datetime,
    end_at: datetime,
    replacing: int | None = None,
) -> None:
    if start_at.utcoffset() is None or end_at.utcoffset() is None:
        raise InvalidBookingRequestError("Slot timestamps must include a timezone.")
    if start_at <= datetime.now(UTC):
        raise InvalidBookingRequestError("The slot must start in the future.")
    if end_at.astimezone(UTC) <= start_at.astimezone(UTC):
        raise InvalidBookingRequestError("The end time must be after the start time.")
    overlaps = select(Slot.id).where(
        Slot.account_id == account_id, Slot.start_at < end_at, Slot.end_at > start_at
    )
    if replacing is not None:
        overlaps = overlaps.where(Slot.id != replacing)
    if await session.scalar(select(overlaps.exists())):
        raise SlotOverlapError("This time overlaps another slot in your schedule.")


async def create_slot(
    session: AsyncSession, *, account_id: int, start_at: datetime, end_at: datetime
) -> Slot:
    await _lock_schedule(session, account_id)
    await _validate_window(session, account_id=account_id, start_at=start_at, end_at=end_at)
    slot = Slot(account_id=account_id, start_at=start_at, end_at=end_at)
    session.add(slot)
    await session.flush()
    return slot


async def edit_slot(
    session: AsyncSession, *, account_id: int, slot_id: int, start_at: datetime, end_at: datetime
) -> Slot:
    await _lock_schedule(session, account_id)
    slot = await _lock_available_slot(session, account_id=account_id, slot_id=slot_id)
    await _validate_window(
        session, account_id=account_id, start_at=start_at, end_at=end_at, replacing=slot.id
    )
    if (slot.start_at, slot.end_at) == (start_at, end_at):
        return slot

    await session.delete(slot)
    await session.flush()
    replacement = Slot(account_id=account_id, start_at=start_at, end_at=end_at)
    session.add(replacement)
    await session.flush()
    return replacement


async def remove_slot(session: AsyncSession, *, account_id: int, slot_id: int) -> None:
    await _lock_schedule(session, account_id)
    slot = await _lock_available_slot(session, account_id=account_id, slot_id=slot_id)
    await session.delete(slot)
