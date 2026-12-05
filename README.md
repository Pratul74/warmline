# Warmline

A sales and support chat agent for small businesses. A customer sends a
message; the agent answers questions from the business's FAQ, lists free
appointment slots, and, after the customer confirms, saves leads and books or
cancels slots. It records every tool it runs in an audit log.

A React web app (`frontend/`) gives business owners a dashboard for their
chat links, and gives visitors the hosted chat page that a link opens.

It uses Google Gemini with native function calling. The agent loop is
hand-written (no LangChain or other agent framework) and short enough to
read in one sitting.

All data in this repo (FAQ entries, slots, names, emails) is fake.

## How a request flows

```
POST /chat {message, conversation_id?}   Authorization: Bearer <owner token>
  ├─ get_current_account()              app/api/auth.py  (401 without a valid token)
  └─ handle_chat()                      app/services/chat.py
       ├─ load the conversation (404 if it belongs to another account)
       │  and its last 20 messages
       ├─ run_agent()                   app/agent/loop.py
       │    repeat up to AGENT_MAX_STEPS:
       │      chat(messages, tools) ──▶ Gemini         app/core/llm.py
       │      no tool call?  → final reply, stop
       │      tool call(s):  → allowlist check
       │                     → Pydantic validation of the arguments
       │                     → run the tool          app/agent/tools.py
       │                         search_faq  (embedding + pgvector search)
       │                         create_lead (proposes a save; nothing is written)
       │                         confirm_pending_action / decline_pending_action
       │                         check_availability (free slots for given days)
       │                         book_slot / cancel_booking (propose; nothing is written)
       │                     → send the result back to the model
       └─ save messages + one tool_calls audit row per tool call,
          in one database transaction
          (if a model call fails: roll back, then save only the audit rows
           and a failed request_logs row, and return 429/503)

POST /public/c/{public_id}/messages {message, conversation_token?}   (no login)
  └─ handle_public_chat()               app/services/public_chat.py
       ├─ look up the integration by public_id (404 unknown or rotated, 403 disabled)
       ├─ count the message for this link and commit (429 + Retry-After if over the limit)
       ├─ with a token: find the conversation by the token's hash AND this integration (404 otherwise)
       └─ handle_chat() as above, with the integration's owner as the account
```

| Path | Role |
|---|---|
| `app/core/llm.py` | The only module that imports the Gemini SDK: `chat()`, `embed_query()`, `embed_documents()`, with a timeout and limited retry on 429/503. |
| `app/agent/loop.py` | The agent loop, the tool allowlist, argument validation and the retry cap. |
| `app/agent/tools.py` | Tool definitions: a Pydantic input model + handler for each tool. |
| `app/agent/prompts.py` | The system prompt, with today's date added on each request. |
| `app/services/` | Business logic: chat orchestration, owner accounts and login, integrations (chat links), public chat through a link, the per-link rate limit, leads, FAQ search, slot availability, the audit log. |
| `app/api/` | Thin FastAPI routes (`/auth/*`, `/chat`, `/integrations`, `/public/c/*`) and request/response schemas. |
| `app/db/` | SQLAlchemy models and the database session. |
| `migrations/` | Alembic migrations. |
| `scripts/` | `seed_faq.py` (fake FAQ data), `seed_slots.py` (fake slots for the next 14 days), `smoke_gemini.py` (a one-off Gemini function-calling check). |

## Key design decisions

- **Hand-written agent loop with a step limit.** Every model call, tool call and stop condition is visible in about 150 lines, and `AGENT_MAX_STEPS` caps model calls per request, which matters on a free-tier quota.
- **One module talks to the LLM.** The rest of the app uses small dataclasses (`Message`, `ToolSpec`, `ChatResult`), so the SDK can change in one place and tests can pass in a fake.
- **Tool inputs are Pydantic models.** The same model generates the JSON schema sent to Gemini and validates what Gemini sends back. Invalid arguments go back to the model as an error. After the first mistake the model gets `AGENT_MAX_TOOL_RETRIES` (2) more tries per tool, then the agent stops with a fixed reply.
- **Semantic FAQ search.** `gemini-embedding-2` (configured by env) turns questions and FAQ entries into 1536-dimension vectors, and pgvector finds the closest ones. Matches below a cosine similarity of 0.70 are dropped, so the model gets "no matches" instead of a wrong answer.
- **Confirmation before writes, enforced in code.** A write tool (`create_lead`, `book_slot`, `cancel_booking`) only stores a pending action and returns the details for the customer to check. The real write runs when the model calls `confirm_pending_action` in a **later** request, after the customer replied. The code refuses a confirmation of an action proposed in the same request, so the model cannot propose and confirm on its own. The claim is a single `UPDATE ... WHERE status = 'pending' AND not expired`, so a second "yes" cannot save twice. Pending actions expire after 10 minutes; a newer proposal replaces an older one.
- **No double booking.** Booking is one `UPDATE slots SET booked_by_lead_id = ... WHERE id = ... AND booked_by_lead_id IS NULL AND start_at > now()`. If two customers confirm the same slot at once, Postgres makes the second `UPDATE` wait for the first one's row lock and then re-check the condition, so it changes nothing and the customer is told the slot is taken. A test runs this with two real database connections.
- **Slots are named by date and time, not id.** `book_slot` and `cancel_booking` take the slot's local date and start time, because the conversation history keeps only text and the model no longer has slot ids from an earlier turn.
- **Audit log in the same transaction.** Each tool call is stored with its arguments, status (`ok`, `validation_error`, `rejected`, `error`), result or error, and duration. It is saved together with the messages, so the log never disagrees with the data.
- **Cost and latency per request.** Every chat request (owner `/chat` and public link messages) writes one `request_logs` row: status (`ok`, `rate_limited`, `model_error`), model, steps, input and output tokens, latency and cost. Cost uses `Decimal` and the configured per-1M-token prices. The row shares its `request_id` with the request's `tool_calls` rows. A successful request is logged in the same transaction as its messages; a failed one is logged after the rollback, in its own transaction (with no conversation if the conversation was new). Each request also writes one INFO line to the server log.
- **Owner accounts with password login.** A business owner requests a signup link with `POST /auth/register`. They open the email and use the form to set their password and business name. `POST /auth/register/complete` consumes the single-use link and creates the account in one database transaction. `POST /auth/login` issues the usual signed JWT. Passwords are hashed with Argon2id in a worker thread. Owner data stays tied to the existing account ID. End customers reach chat through an integration link.
- **Owner password reset.** The login page offers an email reset link to verified owners with a password. Each link expires after 15 minutes. Submitting it changes the password, cancels other reset links, and revokes existing owner sessions. The same SMTP setup serves signup and password reset.
- **Integrations (chat links).** An owner creates integrations with `POST /integrations` (a name and an optional greeting) and manages them with `GET /integrations`, `GET`/`PATCH /integrations/{id}` and `POST /integrations/{id}/rotate`. Each integration has a random `public_id` (`secrets.token_urlsafe(16)`, 128 bits): it goes in the link, is not a secret, and cannot be guessed from another one. The link is `PUBLIC_CHAT_BASE_URL/c/<public_id>`. Disabling (`PATCH` with `enabled: false`) keeps the row and its history; rotating gives the same integration a new `public_id`, so the old link stops working. There is no delete. The owner API uses the stable internal id, because `public_id` changes on rotation; another account's integration gets the same 404 as a missing one.
- **Public chat through a link (no login).** `GET /public/c/{public_id}` returns the integration's name, greeting and business name; `POST /public/c/{public_id}/messages` sends a visitor's message. The owner is found only by looking the `public_id` up in the `integrations` table, never from anything the visitor sends (extra fields such as `account_id` are refused). Unknown and rotated links answer 404, disabled links 403. The first message returns a `conversation_token` (`secrets.token_urlsafe(32)`), which the visitor sends with later messages. Only its SHA-256 hash is stored, and it only works on the link it was issued for. The response never contains internal ids. These are the API routes; the page at the link (`PUBLIC_CHAT_BASE_URL/c/<public_id>`) is built in Phase 4.
- **FAQ bulk upload (CSV).** An owner uploads a CSV with the columns `question` and `answer` to `POST /faq/upload` (multipart field `file`). The owner comes only from the login token, never from the file. The upload is **all or nothing**: the file is checked first (at most 1 MB, at most 500 rows, UTF-8 with or without a BOM, headers matched ignoring case and spaces, question up to 500 and answer up to 2,000 characters, no repeated question ignoring case). If anything is wrong, nothing is saved and a 422 lists every problem with its spreadsheet row number (the header is row 1; fully blank rows are skipped). Questions are unique per account, ignoring case and outer spaces (a unique index on `(account_id, lower(btrim(question)))`), and the save is one upsert in one transaction, so uploading the same file again changes nothing (`{"inserted": 0, "updated": 0, "unchanged": N}`) and a new answer for an existing question updates it. Only new and changed entries are embedded, in batches of 50, **before** anything is written, so if Gemini fails the upload returns 429/503 and the database is unchanged. `GET /faq?page=&page_size=` lists the owner's entries (at most 100 per page); `GET /faq/template.csv` downloads a sample file and needs no login. Uploaded entries are found by `search_faq` like seeded ones.
- **Rate limit per chat link.** Each integration accepts at most `PUBLIC_CHAT_RATE_LIMIT` messages per `PUBLIC_CHAT_RATE_WINDOW_SECONDS` (default 20 per 60 seconds), from all visitors together, so the owner's model spend has a ceiling. The count is a row per link per fixed window in the `rate_limit_counters` table, increased with one atomic `INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`, so simultaneous requests and several app copies count correctly. The count is committed before the token check and before the model call, so wrong tokens and failed model calls use up the limit too. Over the limit, the route answers 429 with a `Retry-After` header and the model is not called. Unknown and disabled links are refused before counting; the profile `GET` is not limited.
- **Tests never call the API.** The model and the embedder are passed in as functions, and tests pass scripted fakes.

## Run it locally

Requirements: Python 3.13, [uv](https://docs.astral.sh/uv/), Docker, and a
Gemini API key from Google AI Studio.

```bash
cp .env.example .env                 # then set GEMINI_API_KEY and change the passwords
docker compose up -d db              # Postgres 16 + pgvector on 127.0.0.1:5433
uv sync                              # install dependencies from uv.lock
uv run alembic upgrade head          # create the tables
uv run uvicorn app.main:app --reload
```

To try signup locally, start the Compose stack with Mailpit.

```bash
docker compose --profile mailpit up -d --build
```

Start Vite with `npm run dev` in `frontend/`. Enter a fake address such as
`owner@example.test` at `http://localhost:5173/register`, open the link in
the [local Mailpit inbox](http://localhost:8025), and finish signup.
In your local `.env`, set `PUBLIC_CHAT_BASE_URL=http://localhost:5173`
and copy the Mailpit settings from `.env.example`. A host-run API uses
`SIGNUP_SMTP_HOST=127.0.0.1` with Mailpit's host port 1025.
Use the account ID from `GET /auth/me` (with the bearer token from login)
when seeding FAQ entries and slots.

### Sign in with Google

Create a **Web application** OAuth client in Google Auth Platform. For local testing,
add an approved test Google account to the consent-screen audience and register the
exact backend callback. Use `localhost` for both development origins. In production,
nginx forwards the callback under `/api`.

| Setting | Local | Production |
| --- | --- | --- |
| `GOOGLE_REDIRECT_URI` | `http://localhost:8000/auth/google/callback` | `https://<your-domain>/api/auth/google/callback` |
| `PUBLIC_CHAT_BASE_URL` | `http://localhost:5173` | `https://<your-domain>` |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173` | Unneeded for the same-origin deployment |

Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the backend environment only.
Use separate clients for local and production. The Google button sends the browser
to Google for authentication. The API validates the returned identity and issues
the existing Warmline session. Warmline serves the button image locally, so it can
keep its existing Content Security Policy.

A new owner enters a business name. If Google cannot vouch for the current mailbox
owner, Warmline emails a verification link that must be opened in the browser where
the flow started. A matching account requires its existing Warmline session and an
explicit **Link Google** click. Repeat sign-ins use the Google subject ID and keep the
same Warmline account. See [Google's OpenID Connect setup](https://developers.google.com/identity/openid-connect/openid-connect).

The following API example uses the password account created in the Mailpit setup.

```bash
curl localhost:8000/health
ACCOUNT_ID=...   # the id from GET /auth/me
uv run python -m scripts.seed_faq --account-id $ACCOUNT_ID    # 8 fake FAQ entries (one embedding API call)
uv run python -m scripts.seed_slots --account-id $ACCOUNT_ID  # fake slots, Mon-Sat 10:00/13:00/16:00, next 14 days
curl -X POST localhost:8000/auth/login -H "Content-Type: application/json" \
     -d '{"email": "owner@example.test", "password": "a long fake password"}'
TOKEN=...   # the access_token from the login response
curl -X POST localhost:8000/chat -H "Content-Type: application/json" -H "Authorization: Bearer $TOKEN" \
     -d '{"message": "How much does a puncture repair cost?"}'
# continue the same conversation by sending the returned conversation_id:
curl -X POST localhost:8000/chat -H "Content-Type: application/json" -H "Authorization: Bearer $TOKEN" \
     -d '{"conversation_id": 1, "message": "Please call me back. I am Sam Fake, sam@example.test"}'
# create a chat link (integration) and list your links:
curl -X POST localhost:8000/integrations -H "Content-Type: application/json" -H "Authorization: Bearer $TOKEN"      -d '{"name": "Website chat", "greeting": "Hi! Ask us about bike repairs."}'
curl localhost:8000/integrations -H "Authorization: Bearer $TOKEN"
# upload your own FAQ entries as CSV (columns question,answer), then list them:
curl -o faq-template.csv localhost:8000/faq/template.csv
curl -X POST localhost:8000/faq/upload -H "Authorization: Bearer $TOKEN" -F "file=@faq-template.csv"
curl "localhost:8000/faq?page=1&page_size=20" -H "Authorization: Bearer $TOKEN"
# chat through the link as a visitor (no login), using public_id from the create response:
PUBLIC_ID=...
curl localhost:8000/public/c/$PUBLIC_ID
curl -X POST localhost:8000/public/c/$PUBLIC_ID/messages -H "Content-Type: application/json"      -d '{"message": "Any free service slots this week?"}'
# continue with the conversation_token from the reply:
curl -X POST localhost:8000/public/c/$PUBLIC_ID/messages -H "Content-Type: application/json"      -d '{"message": "The earliest one, please", "conversation_token": "..."}'
```

## Run the frontend

The frontend is a Vite + React app in plain JavaScript, in `frontend/`, styled with
Tailwind CSS and shadcn/ui components (copied into the repo as JSX, built on Radix).
It needs Node.js 22.22 or newer (CI uses Node 24). Details, folder structure and the
production notes are in [`frontend/README.md`](frontend/README.md).

Start the backend first, as above, with these two values in `.env` (both are in
`.env.example`):
- `PUBLIC_CHAT_BASE_URL=http://localhost:5173`: chat links are built from it, so they
  must point at the frontend;
- `CORS_ALLOWED_ORIGINS=http://localhost:5173`: lets the frontend's page call the API.

Then, in a second terminal:

```bash
cd frontend
cp .env.example .env # VITE_API_BASE_URL and VITE_SITE_URL
npm install
npm run dev          # http://localhost:5173
npm test             # unit and component tests (Vitest, fake fetch, no backend needed)
```

| Route | Page |
|---|---|
| `/` | Landing page. |
| `/login`, `/register` | Owner log in and sign up. |
| `/app/integrations` | Chat links (login required): create, edit, customize appearance, disable/enable, rotate, copy, open. |
| `/app/faq` | FAQ (login required): upload a CSV (drag and drop or pick), see counts or the server's row errors, page through entries. |
| `/app/slots` | Slots (login required): add appointment times, see bookings, and edit or remove future availability. |
| `/c/<public_id>` | Hosted chat that a link opens (no login). |

To publish the first appointment, open **Slots**, choose **Add slot**, and enter the date,
start and end times in the displayed business time zone. Use **Refresh** to see bookings
made since the page loaded. For optional demo data, run
`uv run python -m scripts.seed_slots --account-id <id>` from the host.

## Tests, evals and CI

The tests need a test database whose name ends in `test_db` (the test setup
refuses any other). Create it once, using the user and database from your `.env`:

```bash
docker compose exec db psql -U warmline -d warmline -c "CREATE DATABASE warmline_test_db"
uv run pytest -q
```

- **Backend tests** run against a real Postgres database, with a fake model and a fake embedder. They cover the LLM wrapper (with a fake SDK client), the agent loop, all seven tools, the confirmation flow, booking (including a two-connection double-booking test), request cost and latency logging, the audit log, the error responses, owner registration, login and tokens (including expired, tampered, wrong-key and `alg: none` tokens), isolation between accounts (one account cannot see or change another's leads, FAQ entries, slots or integrations), integration management (create, list, update, disable, rotate, refusals, a real commit), the public chat path (unknown, rotated and disabled links, tokens that only work on their own link, hashed storage, the link's owner deciding the FAQ), the per-link rate limit (exact limit, window reset, separate links, failed calls still counted, Retry-After, and twelve simultaneous requests counted exactly), the `/chat` API (owner-only, including the step limit and a crashing tool, end to end), and the FAQ CSV upload (BOM, odd headers, multi-line cells, blank rows, missing header, empty and over-long cells, in-file duplicates, non-UTF-8, the row and size limits checked before the form is read, all-or-nothing, idempotent re-upload, updates without duplicates, embedding in batches and embedding failure saving nothing, pagination, and one business never touching or seeing another's entries), and CORS (only the configured origins, allowed methods, credential mode and origin validation). Google sign-in tests also cover token validation, mailbox proof, explicit linking, and concurrent signup and linking.
- **17 evals** (`tests/test_evals.py`) are customer-level scenarios run through the real chat service: FAQ hit, FAQ miss, lead captured (with confirmation), lead over several messages, bad arguments then fixed, retry give-up, unknown tool rejected, embedding outage, availability lookup, confirmation in the same turn refused, customer declines, details corrected before confirming, booking confirmed, booking proposed again on "yes" then confirmed, book then cancel, another business's FAQ and slot staying hidden, and a lead captured through a public link landing with the link's owner. Each checks the audit-log rows, the reply and the database.
- **What the evals do not prove:** the model in them is scripted, so they test how this code handles each model behaviour, not whether Gemini chooses tools well. They don't test the system prompt or the 0.70 similarity threshold. There is no live evaluation against the real model.
- **CI** — `.github/workflows/tests.yml` runs on pushes to branches other than `main` and on pull requests to `main`. It applies all migrations to an empty pgvector database, checks them with Alembic, and runs `uv run pytest -q` with a dummy Gemini key.
- **Frontend CI** — `.github/workflows/frontend.yml` checks frontend changes on pushes to branches other than `main` and on pull requests to `main`. It runs `npm ci`, lint, the Prettier check, `npm test` (48 tests), and a production build.
- Pushes to `main` run both workflows through the deployment pipeline.

## Configuration

All settings come from environment variables (or `.env`). See `.env.example`.

| Variable | Purpose |
|---|---|
| `DB_URL` | Database for the app (`postgresql+asyncpg://...`). |
| `TEST_DB_URL` | Database for tests; its name must end in `test_db`. |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Used by docker compose to create the database. |
| `GEMINI_API_KEY` | Google AI Studio key. Never commit it. |
| `GEMINI_MODEL` | Chat model with function calling. |
| `GEMINI_EMBEDDING_MODEL` | Embedding model for FAQ search. |
| `LLM_TIMEOUT_SECONDS` | Timeout for each model call (default 30). |
| `BUSINESS_TIMEZONE` | IANA time zone of the business, e.g. `Europe/London` (default `UTC`). Slot times and today's date use it. |
| `AGENT_MAX_STEPS` | Maximum model calls per request (default 6). |
| `AGENT_MAX_TOOL_RETRIES` | Retries after an invalid tool call, per tool (default 2, max 2). |
| `APP_ENV`, `LOG_LEVEL` | Environment name and log level (applied at startup). |
| `LLM_INPUT_PRICE_PER_1M_TOKENS`, `LLM_OUTPUT_PRICE_PER_1M_TOKENS` | USD prices used to compute `request_logs.cost_usd` (default 0, the free tier). |
| `SECRET_KEY` | Signs owner login tokens. At least 32 characters (the app refuses to start otherwise). Never commit it; changing it logs everyone out. |
| `ALGORITHM` | Token signing algorithm: `HS256` (default), `HS384` or `HS512`. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Lifetime of a login token (default 30, 1 to 1440). |
| `PUBLIC_CHAT_BASE_URL` | Where the hosted chat page (the frontend) is served; integration links are built from it. Set it to `http://localhost:5173` for local development, as `.env.example` does. If it is not set, the code falls back to `http://localhost:8000`. Must be http or https with no query. |
| `PUBLIC_CHAT_RATE_LIMIT` | Messages one chat link accepts per window, from all visitors together (default 20). |
| `PUBLIC_CHAT_RATE_WINDOW_SECONDS` | Length of the rate limit window in seconds (default 60). |
| `CORS_ALLOWED_ORIGINS` | Comma-separated browser origins allowed to call the API, e.g. `http://localhost:5173` (scheme and host only, no path or wildcard). Empty (the default) = CORS off. |

## Deployment

Warmline runs on a single EC2 instance using Docker Compose. nginx serves the React app over HTTPS and forwards `/api/` to FastAPI on the same origin. Certbot manages the Let's Encrypt certificate. PostgreSQL with pgvector runs on the internal Docker network and stores its data in a named volume. [Production Compose file](deploy/docker-compose.prod.yml)

- **Release** — Deploy to EC2 runs the backend and frontend checks on pushes to `main`. It publishes the API and web images to a private Docker Hub repository under the same commit SHA. On EC2, the release script validates nginx, runs database migrations as a separate step, and checks public HTTPS health before recording the active release. [Deployment workflow](.github/workflows/deploy.yml) · [Release script](deploy/deploy.sh)
- **Rollback** — If the new stack fails to start or pass its health check, the release script tries the previous image pair. To roll back manually, run **Deploy to EC2** on `main` with **Restore the previous production image pair** selected. Both rollback paths have been exercised on EC2.
- **Backup** — A daily job at 02:00 UTC backs up PostgreSQL to private S3 storage with 30-day retention. The restore script loads an archive into a new database. A scratch restore and a separate database container recreation both passed on EC2. [Backup script](deploy/backup.sh) · [Restore script](deploy/restore.sh)

Set the workflow's `PUBLIC_SITE_URL` and the server's `PUBLIC_CHAT_BASE_URL` to the same public HTTPS origin. [Ubuntu setup script](deploy/setup-server.sh) · [Production settings template](deploy/.env.production.example)

To check the deployed app, replace `your-domain.example` with its hostname. A healthy response is `{"status":"ok","database":"connected"}`.

```bash
curl -fsS --max-time 10 https://your-domain.example/api/health
```

## Not built yet

- No dashboard or endpoint for the request logs, no owner page for leads or customer booking details, and no live evaluation set.

## Known limitations

- Chat link appearance accepts one primary hex color. Visitors already in the chat see a saved color the next time they reload.
- Website color suggestions read HTML theme metadata and supported colors in inline or embedded CSS. Sites that set colors through external stylesheets, JavaScript, CSS variables, or images may need the manual picker. Scans allow up to five attempts per owner per 60 seconds.

- Slots use the global `BUSINESS_TIMEZONE` and take one date with a start and end time.
  Times skipped or repeated when clocks change are rejected. Booked and past slots are
  read-only in the dashboard. Use the owner API or the demo seed for schedule writes so
  both paths share the same overlap checks.

- PDF FAQ import is disabled by default. The dashboard flow was verified locally with
  synthetic PDFs and fake Gemini responses. It supports selectable text, up to 1 MiB and
  20 pages. Review the exact text before generation, then edit and publish the suggested
  FAQs. Existing answers are preserved. Drafts live in the open browser page. Real uploads,
  production proxy handling, and live provider timings remain unverified.
- Replacing the API container on the single EC2 instance can briefly return HTTP 502. Image rollback leaves the database schema at its current revision, so migrations must remain backward-compatible. Operator-managed host files such as the Compose configuration and scripts are updated separately from the image release.
- FAQ upload: the whole request must be at most 1 MB (checked from `Content-Length` before the
  form is read, because larger uploads would be written to a temporary file), so a file just
  under 1 MB plus the multipart wrapper is refused; requests without `Content-Length` get 411.
  The request waits for all embedding calls (up to 10 batches of 50; each can take up to the
  model timeout and its retries), and a failure in a late batch wastes the earlier calls (the
  owner uploads again). An upload only adds or updates: entries missing from the file are not
  deleted, and there is no delete or edit route for one entry. Questions are compared with
  Python's `lower()` in the file and Postgres's `lower()` in the database; for unusual Unicode
  these can differ, and two such questions in one file would make the save fail with a 503
  instead of a row error. The inserted/updated counts come from a read before the save, so two
  uploads at the same moment can report slightly wrong counts (the data itself stays correct
  because of the upsert). Upload counts are not logged in `request_logs`, and embedding calls
  are not counted in cost logging.
- Frontend: see the "Known limitations" section of `frontend/README.md`. In short: no
  type checking (plain JavaScript, by choice), the owner token sits in `localStorage`
  (an `httpOnly` cookie would need backend changes), no refresh token, a reload of the
  hosted chat starts a new conversation, and the agent does not know the business's name
  (backend prompt).
- Public chat rate limit: the limit is per link, for all visitors together; there is no
  per-visitor or per-IP limit. It caps the owner's cost, but one visitor or bot can use up a
  link's whole quota and block real customers until the window ends. A fixed window also
  allows up to twice the limit in a short burst around a window boundary. Old counter rows
  are never deleted (one small row per active link per window). Each message costs one extra
  database write and commit.
- Public chat: there is no route to read a conversation's earlier messages. Conversation tokens never expire. A token from before a
  rotation keeps working on the new link (the conversation belongs to the integration, not to
  one `public_id`); the old link itself answers 404. The owner can also continue a public
  conversation through `POST /chat`, because it belongs to their account.
- Integrations: rotating replaces the `public_id` at once, with no grace period for the old
  link. The owner API has no paging and no cap on how many integrations an owner creates; an
  owner with many integrations gets them all in one list. `PUBLIC_CHAT_BASE_URL` is only checked
  for its format, not that it really serves the chat. In the (practically impossible) case of
  two random `public_id`s colliding, the create or rotate request fails with 503 instead of
  trying again.
- Request logs: embedding calls (FAQ search) are not counted. Latency is measured inside
  the chat service, so it excludes HTTP and request parsing. Prices are set
  by hand in the environment. A database failure cannot be logged in the
  database; it only reaches the server log.
- At INFO level, the HTTP library also logs each Gemini request URL (the API
  key is sent in a header, not in the URL).
- `POST /chat` and the public messages route return 429 when Gemini's rate
  limit persists after retries, 503 for other model failures, and 503 with a
  generic message for database failures (details go to the server log only).
  That 429 has no `Retry-After` header (only the per-link limit's 429 has one). Timeouts and network errors are not retried, and the 429/503
  retry waits are fixed (no jitter).
- If the database fails while a tool is running, the tool reports an
  internal error to the model and the model makes one more call before the
  request fails with 503 when saving. That extra model call is wasted. This
  path follows from the code but has no end-to-end test.
- `check_availability` returns at most 10 slots, so a long range shows only
  the earliest ones. Slots are fake seed data (seeded per account), and there is no
  admin path to edit them. There is no rescheduling tool (cancel, then book).
- `cancel_booking` only cancels bookings of the lead linked to the current
  conversation.
- If a slot is taken between the proposal and the "yes", nothing is saved
  and the pending action stays pending; the model is told to offer another
  time.
- Conversation ids are sequential numbers. Only owners use them, through
  `POST /chat`, which checks that the conversation belongs to the caller's
  account. The public routes never return them; visitors get a random
  conversation token instead.
- Owners who signed up before email verification can still use their password.
  Email reset requires a recorded verification timestamp. Login has no rate
  limit. Signup and reset mail use in-process background tasks. If the process
  stops before delivery, the owner can request a fresh link. Rate-limit counters
  have no scheduled cleanup. Expired reset rows are cleaned up when the owner
  requests another link or successfully resets their password.
  An API image from before password reset ignores session revocation. To roll
  back to such an image, rotate the JWT signing key before serving owner traffic.
  This signs out every owner.
  Image rollback to a release that predates verification requires closing public
  signup at ingress. The original passwordless legacy account cannot sign in.
- Google-only owners need Google to start a new session. An image rollback to a
  release that predates Google sign-in removes that entry point while the old
  images serve traffic. Google email verification links must be opened in the
  same browser where the sign-in began. Automated checks use fake Google identities.
- Leads, FAQ entries and slots belong to one account. Every query filters
  by the account of the conversation's owner; the model never sends an
  account id, so a customer cannot ask for another business's data. The
  same email in two accounts is two separate leads. This is enforced in the
  service queries, not by database row-level security, so a new query that
  forgets the filter would leak data (the isolation tests cover the
  existing ones). Rows created before accounts existed belong to the
  "Legacy (pre-Phase 3)" account. A slot and its booking lead are checked to
  be in the same account when booking, but the database itself does not
  enforce that.
- FAQ search filters by account after the vector index lookup, so with many
  accounts sharing the index a search can return fewer than 3 matches even
  when the account has more. That is fine at this size.
- A database connection is held while waiting for the model, so many slow
  model calls at once can exhaust the connection pool.
- Only user and assistant text is stored as conversation history. Tool
  calls are not replayed on later turns.
- `create_lead` checks only the email's shape and treats the same email as
  the same lead.
- Confirmation: the model decides whether the customer's reply means "yes".
  The code guarantees a later request, the same conversation, not expired and
  used once, but not that the customer really agreed to exactly what was
  read back. Expired or abandoned actions keep `status = pending` (there is no
  cleanup job); `expires_at` is what makes them unusable. Saving a lead now
  takes one extra customer message.
- `search_faq` uses a similarity threshold (0.70) chosen from a small live
  test with fake FAQ data. The gap between right and wrong matches was
  narrow (0.71 vs 0.68), so it needs checking against real FAQs. Each FAQ
  question costs one extra embedding API call. Editing an answer requires
  re-running the embedding for that entry.
- If the model sends invalid tool arguments three times for the same tool
  in one request, the agent stops with a generic "please check your
  details" reply. When that reply, or the step-limit reply, follows a
  confirmed write in the same request, the reply starts with one sentence
  saying what was saved, booked or cancelled. Tool errors that are not validation errors (for example,
  an email that fails the business check) are limited only by the overall
  step limit.
- Every tool call is written to the `tool_calls` audit table. If a model
  call fails later in the same request, the request is rolled back (so any
  write it confirmed is undone) and the audit rows are then saved on their
  own, linked to the failed `request_logs` row by `request_id`. So an audit
  row can say `confirm_pending_action ok` for a write that was rolled back:
  check the request's status in `request_logs`. For a first message the
  conversation itself is rolled back, so those audit rows have no
  `conversation_id`. The audit rows store the tool arguments, which can
  include customer contact details.
- If the model proposes exactly the same write again when the customer says
  "yes" (seen live with `book_slot`), the earlier proposal is kept so the
  confirmation works. A proposal with any changed detail replaces the old
  one and needs a new "yes".
- The embedding size (1536) is a constant in `app/core/config.py`, not a
  setting, because it is part of the database schema. Changing it needs a
  code change, a migration and re-embedding every FAQ entry.
- The local Compose API container runs migrations at startup. Compose passes the full `.env` to the API container, including `POSTGRES_PASSWORD` and, when present, `TEST_DB_URL`. The app uses `DB_URL` for its database connection.
- The evals and tests use a scripted model, so real Gemini behaviour (which
  tool it picks, whether it follows the system prompt) is only checked by
  hand with live runs.
