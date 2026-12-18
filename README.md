# SMMS

A social media management tool: connect accounts, write drafts, schedule posts,
publish them, and view analytics. It is a typed HTTP API (FastAPI), a Kafka publishing
pipeline with its workers, and a React web interface.

**[See what it looks like](https://manvgit17.github.io/smms/)**: a tour with screenshots.

> **Status:** the Mastodon and Bluesky adapters are covered by recorded contract tests and
> have not yet been checked against real accounts. Without connected accounts, posts go to a built-in
> fake platform, so the whole app runs with no external accounts or paid keys.

## What works today

- **Accounts and sessions:** sign up with email verification, log in, refresh, log out,
  reset and change a password. Sessions are httpOnly cookies with rotating refresh tokens.
- **Workspaces:** data belongs to a workspace. A user can belong to several, with a role in
  each (Admin, Creator, Analyst, Client). Admins manage members, roles and invitations.
  What each role may do is in [docs/permissions.md](docs/permissions.md).
- **Social accounts:** connect Mastodon (OAuth 2.0 with PKCE) and Bluesky (app password).
  Tokens are stored encrypted (AES-256-GCM envelope encryption with key rotation) and
  refreshed in the background; a revoked account is marked as needing reconnection.
  Facebook, Instagram, X/Twitter and LinkedIn accounts can be added but are **simulated**
  (they use the fake platform).
- **Posts:** write drafts, attach images or videos (stored in S3-compatible object storage),
  schedule in any time zone, edit, delete, publish and retry. Publishing goes through a
  Kafka pipeline (below): scheduled posts publish by themselves when their time comes, and
  failures are retried with back-off. Each platform's length and media rules are checked
  before a post is queued.
- **Analytics:** summaries, per-post numbers, trending, date and platform filters, CSV and
  PDF export (large ranges run in the background). A collector worker fetches metrics from
  the platforms and sends them through Kafka into PostgreSQL.
- **Voice drafting:** dictate a draft in the composer. Browser speech recognition is the
  default (no audio reaches SMMS, though the browser may send it to its speech vendor); local Whisper on the CPU is optional
  (`SMMS_TRANSCRIBER_PROVIDER=whisper`, install with `uv sync --extra whisper`).
- **AI adaptation (optional, off by default):** set `SMMS_LLM_BASE_URL` to any
  OpenAI-compatible endpoint, such as a local one, to get per-platform variants of a draft.
  Variants are checked against each platform's rules and are never published by themselves.
- **Observability:** JSON logs, Prometheus metrics at `/metrics`, OpenTelemetry tracing
  from the API through Kafka to the workers, and a Grafana dashboard
  (`docker compose --profile tools up -d prometheus grafana`).

The API is described in [docs/openapi.json](docs/openapi.json) and, while the server runs,
at `/docs` (Swagger UI), `/redoc` and `/openapi.json`. Errors are `application/problem+json`
(RFC 9457); lists are paginated with cursors.

## Run it

You need [uv](https://docs.astral.sh/uv/) and Docker (Docker Desktop on Windows).
uv installs the right Python version by itself.

1. Create your `.env` from the template and fill in every required value:

   ```powershell
   Copy-Item .env.example .env
   ```

   For local use set `SMMS_DB_HOST=127.0.0.1`, `SMMS_DB_PORT=5433`,
   `SMMS_S3_ENDPOINT=http://127.0.0.1:8333`, `SMMS_S3_PORT=8333`,
   `SMMS_S3_BUCKET=smms-media`, `SMMS_ENV=development` and `SMMS_COOKIE_SECURE=false`
   (plain-http clients other than a browser's `localhost` refuse `Secure` cookies); choose any
   database user, name and password and S3 access key and secret. The secret key must be
   random and at least 32 characters; this prints one:

   ```powershell
   uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   `.env` must never be published. A missing or weak setting stops the app at startup with
   a message naming it.

2. Install, start the services, create the tables, and start the API:

   ```powershell
   uv sync
   docker compose up -d --wait
   uv run alembic upgrade head
   uv run uvicorn backend.app.main:app --port 8000 --loop backend.app.loop:selector_loop_factory
   ```

   (The `--loop` option is only needed on Windows, where psycopg cannot use the default
   event loop. On Linux and in Docker leave it out.)

3. Open http://127.0.0.1:8000/docs.

### Running the publishing pipeline

"Publish now" and "schedule" only record a request (the API answers `202 Accepted` with the
post `queued`). The posts go out when the worker processes are running. Start the message
broker and Redis (already part of `docker compose up -d --wait`), create the topics once,
and run the workers:

```powershell
uv run python -m backend.app.cli create-topics
uv run python -m backend.app.workers.dev
```

`workers.dev` runs all the workers (scheduler, outbox relay, publisher, result consumer,
metrics collector, metrics consumer, token refresher) as tasks in one process, which is
enough for local use. In production each is its own process:
`python -m backend.app.workers.scheduler`, `.relay`, `.publisher`, `.results`, `.collector`,
`.metrics_consumer`, `.refresher`; you may run several publishers. Kafka UI for looking at the topics is optional:
`docker compose --profile tools up -d kafka-ui`, then http://127.0.0.1:8080.

Accounts without stored tokens, and any whose identifier starts with `fake-`, use the fake
platform. Its identifier decides how it behaves, for example
`fake-transient-2` fails twice and then works, `fake-always-perm` is always rejected,
`fake-slow-6` takes six seconds, and `fake-crash-after` accepts the post and then kills
the worker. The full table is at the top of `backend/app/adapters/fake.py`.

`uv run python scripts/pipeline_check.py` checks the pipeline against the real Kafka, Redis
and PostgreSQL with real worker processes and prints what it measured.

### Running the web interface

The interface is a React app in `frontend/` (Node 22 or newer; the project uses pnpm, which
`corepack enable` provides). In development, Vite serves the page and forwards `/api` to the
API, so everything shares one origin and the session cookies behave as in production.

```powershell
cd frontend
corepack enable
pnpm install
pnpm dev          # http://127.0.0.1:5173
```

Start the API and the workers first (steps above). Two settings make local development
smoother: `SMMS_ENV=development` (the links that would be emailed are written to the API's
log) and `SMMS_PUBLIC_URL=http://127.0.0.1:5173` so those links open the dev page.

For a production-style run, build it once and the API serves it on port 8000, with a strict
Content-Security-Policy:

```powershell
cd frontend
pnpm build
```

Other frontend commands: `pnpm test` (unit tests), `pnpm lint`, `pnpm typecheck`,
`pnpm api:generate` (rebuild the typed API client after `docs/openapi.json` changes;
`pnpm api:check` fails if it is stale) and `pnpm e2e` (browser tests against the running
stack).

To run the whole app in containers, with demo data:

```powershell
docker compose -f docker-compose.yml -f docker/compose.prod.yml up -d --build
```

### Using the API from `/docs`

1. `POST /api/v1/auth/register` with your email, a password of at least 15 characters, and
   your name. The reply is the same whether or not the email was already registered.
2. With `SMMS_ENV=development` the verification link is printed in the terminal running the
   server (there is no mail server yet). Copy the `token` from it into
   `POST /api/v1/auth/verify-email`.
3. `POST /api/v1/auth/login`. The session cookies are set automatically. Copy the
   `csrf_token` from the response, click **Authorize**, and paste it into `csrfHeader`:
   every request that changes data must send it as `X-CSRF-Token`.
4. Try the rest: connect an account, create a post, attach a file, schedule it, list it.

You become the Admin of your own workspace. To give another registered user a role in a
workspace (ids come from the first command):

```powershell
uv run python -m backend.app.cli list-workspaces
uv run python -m backend.app.cli add-member --workspace-id <id> --email them@example.com --role Creator
```

Or invite them through the API (`POST /api/v1/workspaces/current/invitations`).

Stop the services with `docker compose down` (add `-v` to delete their data too).

## Test it

The tests run against a real PostgreSQL: a second database named `<SMMS_DB_NAME>_test`,
which Compose creates on first start. The schema is built by Alembic and every test is
rolled back afterwards. Object storage is replaced by an in-memory stand-in.

```powershell
uv sync
docker compose up -d --wait postgres redis
uv run pytest
```

The backend checks CI runs, in the same order:

```powershell
uv run python scripts/check_publishable.py
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python scripts/export_openapi.py --check
uv run pytest --cov=backend.app.services --cov-fail-under=80
uv run bandit -c pyproject.toml -r . -ll
```

## Layout

| Path | What it is |
|---|---|
| `backend/app/main.py` | The FastAPI app: middleware, error handling, routers |
| `backend/app/api/` | Routers (one per area) and the shared dependencies: current user, CSRF, permissions |
| `backend/app/schemas/` | Pydantic request and response models |
| `backend/app/services/` | The rules: sign-up and sessions, workspaces, accounts and OAuth, posts and publishing, analytics, transcription |
| `backend/app/repositories/` | Database queries. Workspace queries cannot run without a workspace id |
| `backend/app/models/` | The database tables (SQLAlchemy) |
| `backend/app/core/` | Settings, database session, errors, permissions, tokens, storage, Kafka and Redis helpers |
| `backend/app/pipeline/` | The publishing rules: queueing, the outbox relay, the worker, applying results |
| `backend/app/events/` | The Kafka message models (versioned) and topic names |
| `backend/app/adapters/` | The platform adapter interface, Mastodon, Bluesky and the fake platform |
| `backend/app/transcribers/` | The `Transcriber` interface: browser speech recognition, local Whisper, and a test fake |
| `backend/app/workers/` | One entry point per process: scheduler, relay, publisher, results, collector, metrics consumer, refresher, dev |
| `backend/app/web.py` | Serves the built web interface from the API, with its security policy |
| `frontend/` | The web interface: React, TypeScript, Vite, TanStack Router and Query, Tailwind, Radix |
| `migrations/` | Alembic migrations: the only thing that creates tables |
| `tests/` | pytest suite: unit, integration, api, pipeline |
| `scripts/` | Project checks, the OpenAPI snapshot export, demo data and a load test |
| `docker/`, `docker-compose.yml` | Local PostgreSQL, S3-compatible storage, Kafka and Redis; production Dockerfiles; Prometheus and Grafana |
| `docs/` | The permission table and the OpenAPI snapshot |
