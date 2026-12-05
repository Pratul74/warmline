import asyncio
import json
import logging
import math
import tracemalloc
from statistics import median
from time import perf_counter
from uuid import uuid4

from google.genai.errors import ClientError
from httpx import ASGITransport, AsyncClient

from app.api.chat import get_chat_fn
from app.core.config import get_settings
from app.core.llm import ChatResult, LLMRateLimitError, _call_with_retry
from app.db.session import dispose_engine, get_sessionmaker
from app.main import app
from app.services.faq_pdf import MAX_PDF_BYTES, MAX_PDF_PAGES, extract_pdf_pages
from app.services.integrations import create_integration
from tests.factories import new_account
from tests.test_faq_pdf import BROCHURE, make_pdf

CHAT_SAMPLES = 12
CHAT_CONCURRENCY = 3
REPEATS = 3


def rate_limit() -> ClientError:
    return ClientError(429, {"error": {"message": "Synthetic rate limit", "status": "RESOURCE_EXHAUSTED"}})


def measure_parsing(label: str, data: bytes) -> None:
    start = perf_counter()
    pages = extract_pdf_pages(data)
    duration_ms = (perf_counter() - start) * 1000
    tracemalloc.start()
    try:
        extract_pdf_pages(data)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    print(
        f"{label}: {len(data):,} bytes, {len(pages)} pages, "
        f"{sum(map(len, pages.values())):,} text chars, extraction {duration_ms:.1f} ms, "
        f"peak traced Python allocation {peak / 1024:,.0f} KiB",
        flush=True,
    )


async def measure_case(
    client: AsyncClient, url: str, label: str, data: bytes | None, *,
    delay: float = 0, limited: bool = False, shared_quota: bool = False,
) -> None:
    chat_ms: list[float] = []
    import_ms: list[float] = []
    outcomes: list[str] = []
    chat_retries = 0
    semaphore = asyncio.Semaphore(CHAT_CONCURRENCY)

    for _ in range(REPEATS):
        import_active = asyncio.Event()

        async def fake_chat(messages, tools, *, system=None):
            reject_first = shared_quota and import_active.is_set()

            async def respond() -> ChatResult:
                nonlocal reject_first, chat_retries
                await asyncio.sleep(0.04)
                if reject_first:
                    reject_first = False
                    chat_retries += 1
                    raise rate_limit()
                return ChatResult(
                    text="Welcome to Juniper Bicycle Workshop.", tool_calls=[], input_tokens=1, output_tokens=1,
                )

            return await _call_with_retry(respond)

        app.dependency_overrides[get_chat_fn] = lambda: fake_chat

        async def send_chat() -> float:
            async with semaphore:
                start = perf_counter()
                response = await client.post(url, json={"message": "Hello!"})
                response.raise_for_status()
                assert response.json()["reply"] == "Welcome to Juniper Bicycle Workshop."
                return (perf_counter() - start) * 1000

        async def import_pdf() -> None:
            if data is None:
                return
            start = perf_counter()
            assert await asyncio.to_thread(extract_pdf_pages, data)

            async def fake_generate() -> None:
                await asyncio.sleep(delay)
                if limited:
                    raise rate_limit()

            import_active.set()
            try:
                await _call_with_retry(fake_generate)
                outcomes.append("ok")
            except LLMRateLimitError:
                outcomes.append("429")
            finally:
                import_active.clear()
            import_ms.append((perf_counter() - start) * 1000)

        import_task = asyncio.create_task(import_pdf())
        chat_ms.extend(await asyncio.gather(*(send_chat() for _ in range(CHAT_SAMPLES))))
        await import_task

    p95 = sorted(chat_ms)[math.ceil(0.95 * len(chat_ms)) - 1]
    duration = f"{median(import_ms):.0f} ms [{', '.join(outcomes)}]" if import_ms else "none"
    print(
        f"{label}: chat {len(chat_ms)}/{len(chat_ms)} HTTP 200, "
        f"p50 {median(chat_ms):.1f} ms, p95 {p95:.1f} ms, "
        f"chat provider retries {chat_retries}, import p50 {duration}",
        flush=True,
    )


async def main() -> None:
    settings = get_settings()
    if settings.app_env != "test" or settings.db_url != settings.test_db_url or not settings.db_url.endswith("_test_db"):
        raise SystemExit("Use APP_ENV=test and point DB_URL and TEST_DB_URL to the same disposable *_test_db.")
    if settings.public_chat_rate_limit < 300:
        raise SystemExit("Set PUBLIC_CHAT_RATE_LIMIT=300 or higher on the disposable benchmark process.")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    small = make_pdf([BROCHURE])
    lines = tuple(f"Workshop service {i:02}: applies to bicycles booked online." for i in range(24))
    near_limit = make_pdf([BROCHURE] + [lines] * (MAX_PDF_PAGES - 1), image_size=3750)
    assert 0.95 * MAX_PDF_BYTES <= len(near_limit) <= MAX_PDF_BYTES
    measure_parsing("Small brochure", small)
    measure_parsing("Near-limit service guide", near_limit)
    print("Synthetic Gemini text payload:", json.dumps(extract_pdf_pages(small), ensure_ascii=False), flush=True)

    try:
        async with get_sessionmaker()() as session:
            account = await new_account(session, business_name="Juniper Bicycle Workshop")
            account.email = f"benchmark-{uuid4().hex}@example.test"
            link = await create_integration(session, account_id=account.id, name="Benchmark")
            await session.commit()
        url = f"/public/c/{link.public_id}/messages"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://benchmark") as client:
            health = await client.get("/health")
            health.raise_for_status()
            print(f"GET /health -> {health.status_code} {health.text}", flush=True)
            await measure_case(client, url, "Warm-up", None)
            await measure_case(client, url, "Chat only", None)
            await measure_case(client, url, "Small PDF", small, delay=0.45)
            await measure_case(client, url, "Near-limit PDF", near_limit, delay=0.45)
            await measure_case(client, url, "Near-limit PDF, slow Gemini", near_limit, delay=5)
            await measure_case(client, url, "Near-limit PDF, generation 429", near_limit, delay=0.25, limited=True)
            await measure_case(
                client, url, "Near-limit PDF, shared quota pressure", near_limit,
                delay=0.25, limited=True, shared_quota=True,
            )
    finally:
        app.dependency_overrides.pop(get_chat_fn, None)
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
