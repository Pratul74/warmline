import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import Account, Lead, Slot
from app.db.session import get_session
from app.main import app
from app.services.booking import SlotNotFoundError, SlotUnavailableError, book_slot
from app.services.slots import SlotOverlapError, create_slot, edit_slot, list_slots, remove_slot
from scripts import seed_slots
from tests.factories import auth_headers, new_account, new_lead, new_slot

HOUR = timedelta(hours=1)


@pytest.fixture(autouse=True)
def business_timezone(monkeypatch):
    monkeypatch.setattr(get_settings(), "business_timezone", "Asia/Kolkata")


def times(start="10:00", end="11:00", days=5):
    day = datetime.now(get_settings().business_tz).date() + timedelta(days=days)
    return {"date": day.isoformat(), "start_time": start, "end_time": end}


@pytest_asyncio.fixture
async def owner(session):
    return await new_account(session)


@pytest_asyncio.fixture
async def client(session):
    async def override_session():
        async with AsyncSession(
            bind=session.bind, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as request_session:
            yield request_session

    await session.commit()
    app.dependency_overrides[get_session] = override_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_session)


async def test_owner_can_publish_first_slot_and_edit_and_remove_it(owner, client, session):
    await session.commit()
    headers = auth_headers(owner)
    assert (await client.get("/slots")).status_code == 401
    assert (await client.get("/slots", headers=headers)).json() == {
        "timezone": "Asia/Kolkata", "slots": []
    }
    later = await client.post("/slots", headers=headers, json=times("11:00", "12:00"))
    first = await client.post("/slots", headers=headers, json=times())
    assert later.status_code == first.status_code == 201
    initial = first.json()
    assert initial["start_at"] == f"{times()['date']}T10:00:00+05:30"
    assert initial["status"] == "available"
    listing = (await client.get("/slots", headers=headers)).json()["slots"]
    assert listing == [initial, later.json()]

    url = f"/slots/{initial['id']}"
    unchanged = await client.patch(url, headers=headers, json=times())
    assert unchanged.json() == initial
    edited = await client.patch(url, headers=headers, json=times(end="10:30"))
    assert edited.status_code == 200
    assert edited.json()["id"] != initial["id"]
    assert edited.json()["end_at"].endswith("10:30:00+05:30")
    assert (await client.delete(url, headers=headers)).status_code == 404
    removed = await client.delete(f"/slots/{edited.json()['id']}", headers=headers)
    assert removed.status_code == 204
    assert (await client.get("/slots", headers=headers)).json()["slots"] == [later.json()]


@pytest.mark.parametrize(
    "payload",
    [
        times(days=-1),
        times(end="10:00"),
        times(end="09:59"),
        times(start="10:00+01:00"),
        times(start="10:00:30"),
        {**times(), "account_id": 999},
    ],
)
async def test_invalid_windows(owner, client, session, payload):
    await session.commit()
    headers = auth_headers(owner)
    created = await client.post("/slots", headers=headers, json=payload)
    assert created.status_code == 422
    slot = (await client.post("/slots", headers=headers, json=times())).json()
    edited = await client.patch(f"/slots/{slot['id']}", headers=headers, json=payload)
    assert edited.status_code == 422
    assert (await client.get("/slots", headers=headers)).json()["slots"] == [slot]


@pytest.mark.parametrize("day", ["2030-03-31", "2030-10-27"])
async def test_daylight_saving_skipped_or_repeated_times(owner, client, session, monkeypatch, day):
    await session.commit()
    monkeypatch.setattr(get_settings(), "business_timezone", "Europe/London")
    response = await client.post(
        "/slots", headers=auth_headers(owner),
        json={"date": day, "start_time": "01:30", "end_time": "02:30"},
    )
    assert response.status_code == 422
    assert "clocks change" in response.json()["detail"]


async def test_overlap_and_ownership(owner, client, session):
    other = await new_account(session)
    await session.commit()
    headers = auth_headers(owner)
    other_headers = auth_headers(other)
    slot = (await client.post("/slots", headers=headers, json=times())).json()
    other_slot = await client.post("/slots", headers=other_headers, json=times())
    assert other_slot.status_code == 201
    assert (await client.get("/slots", headers=other_headers)).json()["slots"] == [other_slot.json()]
    for start, end in [("09:30", "10:30"), ("10:15", "10:30"), ("10:30", "11:30")]:
        conflict = await client.post("/slots", headers=headers, json=times(start, end))
        assert conflict.status_code == 409
        assert "overlaps" in conflict.json()["detail"]
    url = f"/slots/{slot['id']}"
    assert (await client.patch(url, headers=other_headers, json=times())).status_code == 404
    assert (await client.delete(url, headers=other_headers)).status_code == 404
    slot_b = (await client.post("/slots", headers=headers, json=times("11:00", "12:00"))).json()
    conflict = await client.patch(f"/slots/{slot_b['id']}", headers=headers, json=times())
    assert conflict.status_code == 409


async def test_booked_and_past_slots_are_read_only(owner, client, session):
    lead = await new_lead(session, owner.id, email="guest@example.test")
    booked = await new_slot(session, owner.id, datetime.now(UTC) + 5 * HOUR, booked_by=lead.id)
    past = await new_slot(session, owner.id, datetime.now(UTC) - HOUR)
    await session.commit()
    headers = auth_headers(owner)
    listing = (await client.get("/slots", headers=headers)).json()["slots"]
    assert [(slot["id"], slot["status"]) for slot in listing] == [
        (past.id, "past"), (booked.id, "booked")
    ]
    for slot in (past, booked):
        url = f"/slots/{slot.id}"
        assert (await client.patch(url, headers=headers, json=times())).status_code == 409
        assert (await client.delete(url, headers=headers)).status_code == 409


async def test_demo_seed_skips_an_owner_slot_with_a_different_start(
    owner, client, session, monkeypatch, capsys
):
    await session.commit()
    tomorrow = datetime.now(get_settings().business_tz).date() + timedelta(days=1)
    day = tomorrow + timedelta(days=1) if tomorrow.weekday() == 6 else tomorrow
    headers = auth_headers(owner)
    created = await client.post(
        "/slots", headers=headers,
        json={"date": day.isoformat(), "start_time": "09:30", "end_time": "10:30"},
    )
    assert created.status_code == 201
    monkeypatch.setattr(
        seed_slots, "get_sessionmaker", lambda: lambda: AsyncSession(
            bind=session.bind, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
    )
    await seed_slots.seed(owner.id)
    await seed_slots.seed(owner.id)
    assert "inserted 0 slots" in capsys.readouterr().out
    slots = (await client.get("/slots", headers=headers)).json()["slots"]
    assert [slot["start_at"][11:16] for slot in slots if slot["start_at"].startswith(str(day))] == [
        "09:30", "13:00", "16:00"
    ]


@pytest_asyncio.fixture
async def committed_schedule(engine):
    start = datetime.now(UTC).replace(second=0, microsecond=0) + 3 * HOUR
    async with AsyncSession(engine, expire_on_commit=False) as setup:
        owner = await new_account(setup)
        lead = await new_lead(setup, owner.id, email="race@example.test")
        slot = await new_slot(setup, owner.id, start)
        await setup.commit()
    try:
        yield owner.id, slot.id, lead.id, start
    finally:
        async with AsyncSession(engine) as cleanup:
            await cleanup.execute(delete(Slot).where(Slot.account_id == owner.id))
            await cleanup.execute(delete(Lead).where(Lead.account_id == owner.id))
            await cleanup.execute(delete(Account).where(Account.id == owner.id))
            await cleanup.commit()


async def test_simultaneous_owner_writes_cannot_make_overlapping_slots(engine, committed_schedule):
    owner, slot, _, start = committed_schedule
    async with AsyncSession(engine) as first, AsyncSession(engine) as second:
        await edit_slot(
            first, account_id=owner, slot_id=slot, start_at=start + HOUR, end_at=start + 2 * HOUR
        )
        waiting = asyncio.create_task(
            create_slot(
                second, account_id=owner,
                start_at=start + 90 * timedelta(minutes=1), end_at=start + 3 * HOUR,
            )
        )
        await asyncio.sleep(0.1)
        assert not waiting.done()
        await first.commit()
        with pytest.raises(SlotOverlapError):
            await asyncio.wait_for(waiting, timeout=3)


@pytest.mark.parametrize("owner_operation", ["edit", "remove"])
@pytest.mark.parametrize("booking_first", [True, False])
async def test_customer_booking_races_owner_change(
    engine, committed_schedule, owner_operation, booking_first
):
    owner, slot, lead, start = committed_schedule

    async def change(session):
        if owner_operation == "edit":
            return await edit_slot(
                session, account_id=owner, slot_id=slot,
                start_at=start, end_at=start + timedelta(minutes=30),
            )
        await remove_slot(session, account_id=owner, slot_id=slot)

    async def book(session):
        return await book_slot(session, account_id=owner, slot_id=slot, lead_id=lead)

    async with AsyncSession(engine) as first, AsyncSession(engine) as second:
        winner, loser = (book, change) if booking_first else (change, book)
        await winner(first)
        waiting = asyncio.create_task(loser(second))
        await asyncio.sleep(0.1)
        assert not waiting.done()
        await first.commit()
        expected = SlotUnavailableError if booking_first else SlotNotFoundError
        with pytest.raises(expected):
            await asyncio.wait_for(waiting, timeout=3)

    async with AsyncSession(engine) as check:
        slots = await list_slots(check, account_id=owner)
        actual = [(row.id, row.booked_by_lead_id) for row in slots]
        if booking_first:
            assert actual == [(slot, lead)]
        elif owner_operation == "edit":
            assert len(slots) == 1 and actual[0][0] != slot and actual[0][1] is None
        else:
            assert actual == []
