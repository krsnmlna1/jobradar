# jobradar

A job-hunting pipeline. Once a day it collects remote job postings, drops the ones it has already
seen, asks a language model whether each new posting is worth reading, and sends the result to
Telegram.

```text
Kalibrr search API
      |
      v
  scraper  ---- HTTP ---->  API  ---->  PostgreSQL  ---->  triage  ---->  Telegram
```

| Layer | Folder | What it does |
|---|---|---|
| 1 | [`software/api`](software/api) | FastAPI service that validates, stores, and serves postings. Sending the same posting twice never creates a second row. |
| 2 | [`automation/scraper`](automation/scraper) | Fetches every work-from-home posting from Kalibrr, and stops with an error instead of storing a partial set. |
| 3 | [`ai/triage`](ai/triage) | Reads each new posting against [a written profile](ai/profile.md), records `pursue` or `skip` with a reason, and sends the verdicts to Telegram. |

Each folder has its own README with setup, design decisions, and the gaps that are still open.

## How good is the triage step

It is measured against 37 postings labelled by hand before any model output existed. In the latest
recorded run (25 Oct 2026), all 3 postings it marked `pursue` were correct, but it found only 3 of the
7 good ones. That is why skipped postings are not thrown away: they are sent to Telegram as one digest,
so a person can still catch a miss. The [triage README](ai/triage/README.md#evaluation) has both runs
and what goes wrong.

## Running it with Docker

`compose.yaml` runs PostgreSQL, the API, the scraper, the triage job, and Caddy as an optional public
front that only exposes read endpoints.

```sh
cp .env.example .env              # then set POSTGRES_PASSWORD
docker compose up -d --build      # PostgreSQL and the API, on 127.0.0.1:8001
docker compose run --rm scraper   # one scrape run
```

The triage job also needs AWS credentials for Amazon Bedrock and a Telegram bot token and chat id, set
in the same `.env`. `compose.yaml` lists the variable names. The first command calls a paid model:

```sh
docker compose run --rm triage                  # classify the postings that have no verdict yet
docker compose run --rm triage triage-notify    # send the unsent verdicts to Telegram
```

## Layout

```text
.
├── compose.yaml       the whole pipeline in containers
├── pyproject.toml     workspace root, virtual (package = false)
├── software/
│   ├── api/           Layer 1: ingest and read API
│   └── python/        career-hello, a smoke test from the environment setup
├── automation/
│   └── scraper/       Layer 2: Kalibrr scraper
├── ai/
│   ├── profile.md     the rules the triage step reads
│   ├── golden/        hand labels for the evaluation
│   └── triage/        Layer 3: verdicts, evaluation, Telegram messages
└── infrastructure/
    └── caddy/         reverse proxy config
```

## Working in this repo

This is a `uv` workspace with a single shared virtualenv at the root, which every member uses.

```sh
uv sync --all-packages
uv run pytest
uv run ruff check .
```

Use `uv sync --all-packages`, not a bare `uv sync`. The root sets `package = false`, so a plain
sync installs only the root dependencies and leaves the workspace members uninstalled.

`uv run` walks up to the nearest `pyproject.toml`, so it works from any subfolder and there is
no virtualenv to activate by hand. If an editor needs the interpreter, point it at
`.venv/bin/python`.

Adding dependencies:

```sh
uv add httpx                              # to the workspace root
uv add --group dev mypy                   # tooling
uv add --package jobradar httpx           # to a single member
```

Adding a member:

```sh
uv init --package software/<name>
```

Then list it under `members` in the root `pyproject.toml` and run `uv sync --all-packages`
again.

## Smoke test

```sh
uv run career-hello
```

If that runs from a clean clone with no manual activation, the environment is set up correctly.
