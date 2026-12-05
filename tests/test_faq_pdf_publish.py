import asyncio
import json

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.chat import get_chat_fn, get_embed_query_fn
from app.api.faq import get_embed_documents_fn
from app.core import llm
from app.core.config import get_settings
from app.core.llm import ChatResult, LLMError, LLMRateLimitError, ToolCall
from app.db.models import Account, FaqEntry
from app.db.session import get_session
from app.main import app
from app.services import faq_pdf_publish
from app.services.accounts import decode_access_token
from app.services.integrations import create_integration
from tests.factories import auth_headers, new_account, new_faq
from tests.test_faq_pdf_preview import CANCELLATION, HOURS, PREVIEW_URL, TUNE_UP, FakeGemini, extract, pdf_client
from tests.test_faq_upload import FakeEmbedder, vector_for

PUBLISH_URL = "/faq/pdf/publish"
DRAFTS = [TUNE_UP, HOURS, CANCELLATION]


def owner_id(headers: dict[str, str]) -> int:
    return decode_access_token(headers["Authorization"].split(" ")[1])


async def preview(client, owner, fake):
    fake.result = json.dumps({"suggestions": DRAFTS})
    extracted = await extract(client, owner)
    assert extracted.status_code == 200
    response = await client.post(PREVIEW_URL, json=extracted.json(), headers=owner)
    assert response.status_code == 200
    return response.json()


def selection(preview_data, *indices):
    return {
        "publish_token": preview_data["publish_token"],
        "entries": [
            {key: preview_data["suggestions"][index][key] for key in ("index", "question", "answer")}
            for index in indices
        ],
    }


@pytest_asyncio.fixture
async def publish_client(pdf_client):
    embed = FakeEmbedder()

    async def embed_outside_transaction(items):
        assert not pdf_client[2].session.in_transaction()
        return await embed(items)

    app.dependency_overrides[get_embed_documents_fn] = lambda: embed_outside_transaction
    try:
        yield (*pdf_client, embed)
    finally:
        app.dependency_overrides.pop(get_embed_documents_fn, None)


async def list_faqs(client, owner):
    response = await client.get("/faq", headers=owner)
    assert response.status_code == 200
    return {entry["question"]: entry["answer"] for entry in response.json()["items"]}


async def test_owner_edits_selects_and_publishes_then_public_chat_retrieves_it(publish_client, session):
    client, (owner_a, owner_b), fake, embed = publish_client
    links = [
        (await create_integration(session, account_id=owner_id(owner), name="Synthetic chat")).public_id
        for owner in (owner_a, owner_b)
    ]
    await session.commit()
    question = "What does a tune-up cost?"
    edited_answer = "A standard bicycle tune-up costs $49.00."

    async def fake_chat(messages, tools, *, system=None):
        if messages[-1].role == "tool":
            matches = messages[-1].tool_result["matches"]
            answer = matches[0]["answer"] if matches else "I don't have that information."
            return ChatResult(text=answer, tool_calls=[], input_tokens=1, output_tokens=1)
        call = ToolCall(name="search_faq", args={"question": question})
        return ChatResult(text="", tool_calls=[call], input_tokens=1, output_tokens=1)

    async def fake_query_embedding(text):
        return vector_for(text)

    app.dependency_overrides[get_chat_fn] = lambda: fake_chat
    app.dependency_overrides[get_embed_query_fn] = lambda: fake_query_embedding
    try:
        draft = await preview(client, owner_a, fake)
        before = await client.post(f"/public/c/{links[0]}/messages", json={"message": question})
        assert before.status_code == 200
        assert before.json()["reply"] == "I don't have that information."
        payload = selection(draft, 0)
        payload["entries"][0].update(question=question, answer=edited_answer)
        result = await client.post(PUBLISH_URL, json=payload, headers=owner_a)
        assert result.status_code == 200
        assert result.json() == [{"index": 0, "status": "published", "existing_answer": None}]
        assert result.headers["cache-control"] == "no-store"
        assert embed.calls == [[(question, edited_answer)]]

        entries = await list_faqs(client, owner_a)
        assert entries == {question: edited_answer}
        assert await list_faqs(client, owner_b) == {}
        after = await client.post(f"/public/c/{links[0]}/messages", json={"message": question})
        other = await client.post(f"/public/c/{links[1]}/messages", json={"message": question})
        assert after.status_code == other.status_code == 200
        assert after.json()["reply"] == edited_answer
        assert other.json()["reply"] == "I don't have that information."
        print("POST /faq/pdf/extract -> 200; reviewed synthetic page 1")
        print("POST /faq/pdf/preview -> 200; 3 verified suggestions")
        print(f"POST /public/c/<owner-a>/messages before publishing -> {before.status_code}; {before.json()['reply']}")
        print(f"POST {PUBLISH_URL} -> {result.status_code} {result.text}")
        print(f"GET /faq -> 200; {entries}")
        print(f"POST /public/c/<owner-a>/messages after publishing -> {after.status_code}; {after.json()['reply']}")
        print(f"POST /public/c/<owner-b>/messages -> {other.status_code}; {other.json()['reply']}")
    finally:
        app.dependency_overrides.pop(get_chat_fn, None)
        app.dependency_overrides.pop(get_embed_query_fn, None)


async def test_preview_and_publish_flag_duplicates_and_preserve_conflicts(publish_client, session):
    client, (owner_a, owner_b), fake, embed = publish_client
    for owner, item, answer in (
        (owner_a, TUNE_UP, TUNE_UP["answer"]),
        (owner_a, HOURS, "Weekdays only, 10 AM-4 PM."),
        (owner_b, CANCELLATION, "Different business policy."),
    ):
        await new_faq(
            session, owner_id(owner), question=item["question"].upper(), answer=answer,
            embedding=vector_for(item["question"]),
        )
    await session.commit()
    draft = await preview(client, owner_a, fake)
    assert [(r["status"], r["existing_answer"]) for r in draft["suggestions"]] == [
        ("duplicate", TUNE_UP["answer"]),
        ("conflict", "Weekdays only, 10 AM-4 PM."),
        ("new", None),
    ]

    payload = selection(draft, 0, 1, 2)
    published = await client.post(PUBLISH_URL, json=payload, headers=owner_a)
    repeated = await client.post(PUBLISH_URL, json=payload, headers=owner_a)
    assert published.status_code == repeated.status_code == 200
    assert [r["status"] for r in published.json()] == ["duplicate", "conflict", "published"]
    assert [r["status"] for r in repeated.json()] == ["duplicate", "conflict", "duplicate"]
    assert embed.calls == [[(CANCELLATION["question"], CANCELLATION["answer"])]]
    assert (await list_faqs(client, owner_a))[HOURS["question"].upper()] == "Weekdays only, 10 AM-4 PM."
    assert (await list_faqs(client, owner_b))[CANCELLATION["question"].upper()] == "Different business policy."


async def test_publish_token_and_edited_selection_are_validated(publish_client, monkeypatch):
    client, (owner_a, owner_b), fake, embed = publish_client
    draft = await preview(client, owner_a, fake)
    payload = selection(draft, 0)
    assert (await client.post(PUBLISH_URL, json=payload)).status_code == 401
    assert (await client.post(PUBLISH_URL, json=payload, headers=owner_b)).status_code == 404
    assert (await client.post(PUBLISH_URL, json=selection(draft), headers=owner_a)).status_code == 422
    assert (await client.post(PUBLISH_URL, json=selection(draft, 0, 0), headers=owner_a)).status_code == 422
    entry = payload["entries"][0]
    for edit in (
        {"answer": "x" * 2001}, {"question": "x" * 501}, {"index": 3}, {"answer": "Call +1 202 555 0136."},
    ):
        invalid = {**payload, "entries": [entry | edit]}
        assert (await client.post(PUBLISH_URL, json=invalid, headers=owner_a)).status_code == 422
    same_question = {**payload, "entries": [entry, entry | {"index": 1, "question": entry["question"].upper()}]}
    assert (await client.post(PUBLISH_URL, json=same_question, headers=owner_a)).status_code == 422
    expires = int(payload["publish_token"].split(".")[0])
    monkeypatch.setattr(faq_pdf_publish, "time", lambda: expires)
    assert (await client.post(PUBLISH_URL, json=payload, headers=owner_a)).status_code == 404
    assert embed.calls == []
    assert await list_faqs(client, owner_a) == {}


@pytest.mark.parametrize("error, expected", [(LLMRateLimitError("private"), 429), (LLMError("private"), 503)])
async def test_embedding_failure_keeps_rows_and_accepts_same_selection_on_retry(publish_client, session, error, expected):
    client, (owner, _), fake, embed = publish_client
    await new_faq(session, owner_id(owner), question="Current FAQ?", answer="Keep this.", embedding=vector_for("Current"))
    await session.commit()
    draft = await preview(client, owner, fake)
    payload = selection(draft, 0, 1)
    embed.error = error
    failure = await client.post(PUBLISH_URL, json=payload, headers=owner)
    assert failure.status_code == expected
    assert "Nothing was saved" in failure.json()["detail"]
    assert "private" not in failure.text
    assert await list_faqs(client, owner) == {"Current FAQ?": "Keep this."}

    embed.error = None
    retry = await client.post(PUBLISH_URL, json=payload, headers=owner)
    assert retry.status_code == 200
    assert [r["status"] for r in retry.json()] == ["published", "published"]


async def test_postgres_write_failure_rolls_back_every_selected_row(publish_client, session):
    client, (owner, _), fake, _ = publish_client
    await new_faq(session, owner_id(owner), question="Current FAQ?", answer="Keep this.", embedding=vector_for("Current"))
    await session.execute(text("ALTER TABLE faq_entries ADD CONSTRAINT test_pdf_write CHECK (answer <> 'Reject this.')"))
    await session.commit()
    payload = selection(await preview(client, owner, fake), 0, 1)
    payload["entries"][1]["answer"] = "Reject this."
    failure = await client.post(PUBLISH_URL, json=payload, headers=owner)
    assert failure.status_code == 503
    assert "Could not confirm publication" in failure.json()["detail"]
    assert await list_faqs(client, owner) == {"Current FAQ?": "Keep this."}

    await session.execute(text("ALTER TABLE faq_entries DROP CONSTRAINT test_pdf_write"))
    await session.commit()
    retry = await client.post(PUBLISH_URL, json=payload, headers=owner)
    assert retry.status_code == 200
    assert [r["status"] for r in retry.json()] == ["published", "published"]


async def test_concurrent_csv_write_beats_pdf_insert_without_overwrite(engine, monkeypatch):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        owner = await new_account(session)
        account_id = owner.id
        headers = auth_headers(owner)
    started = asyncio.Event()
    resume = asyncio.Event()
    pdf_task = None
    fake = FakeGemini()
    monkeypatch.setattr(get_settings(), "faq_pdf_import_enabled", True)
    monkeypatch.setattr(llm, "_default_client", lambda: fake)

    async def fresh_session():
        async with sessions() as session:
            yield session

    async def embed(items):
        if any(answer == TUNE_UP["answer"] for _, answer in items):
            started.set()
            await asyncio.wait_for(resume.wait(), timeout=5)
        return [vector_for(question) for question, _ in items]

    app.dependency_overrides[get_session] = fresh_session
    app.dependency_overrides[get_embed_documents_fn] = lambda: embed
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            draft = await preview(client, headers, fake)
            assert draft["suggestions"][0]["status"] == "new"
            pdf_task = asyncio.create_task(client.post(PUBLISH_URL, json=selection(draft, 0, 1), headers=headers))
            await asyncio.wait_for(started.wait(), timeout=3)
            answer = "A standard tune-up costs $55.00."
            csv = f"question,answer\n{TUNE_UP['question']},{answer}\n"
            csv_result = await client.post(
                "/faq/upload", headers=headers, files={"file": ("faq.csv", csv, "text/csv")},
            )
            assert csv_result.status_code == 200
            resume.set()
            published = await pdf_task
            assert published.status_code == 200
            assert published.json() == [
                {"index": 0, "status": "conflict", "existing_answer": answer},
                {"index": 1, "status": "published", "existing_answer": None},
            ]
            assert await list_faqs(client, headers) == {TUNE_UP["question"]: answer, HOURS["question"]: HOURS["answer"]}
            print(f"Concurrent CSV -> {csv_result.status_code} {csv_result.text}")
            print(f"PDF publish after concurrent CSV write -> {published.status_code} {published.text}")
    finally:
        resume.set()
        if pdf_task is not None:
            await asyncio.gather(pdf_task, return_exceptions=True)
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_embed_documents_fn, None)
        async with sessions.begin() as session:
            await session.execute(delete(FaqEntry).where(FaqEntry.account_id == account_id))
            await session.execute(delete(Account).where(Account.id == account_id))
