# scraper

Layer 2 of jobradar. It harvests job postings from Kalibrr and sends them to the Layer 1 API,
which stores them in PostgreSQL.

The scraper talks to Layer 1 over HTTP instead of importing its database code. That keeps the
two layers independent: Layer 1 owns validation and deduplication, and the scraper only has to
know the shape of a posting and where to send it.

## How it works

The code is split into three modules, and only one of them knows about the other two.

`kalibrr.py` knows how to read Kalibrr. It calls the JSON search endpoint that Kalibrr's own
website uses, `www.kalibrr.id/kjs/job_board/search`, with `is_work_from_home=true`, and maps each
raw job to the payload that `POST /jobs` expects. No browser is involved.

Kalibrr returns at most 100 postings per request, so the listing is fetched in pages.
`fetch_page` asks for one page of 100 at a given `offset`. `fetch_listing` reads `count` from
the first page and keeps requesting until its offset reaches `count`, never past it, because an
offset past the end returns unrelated postings (see below). Postings are collected in a dict
keyed by Kalibrr's job id, so a posting that appears on two pages is kept once.

Paging has a catch. The order of the listing is not stable: it is not sorted by date, and
positions shift between requests made minutes apart. A posting can move from the second page to
the first between two requests, and then it is fetched twice while another posting is skipped,
without any error. In three back-to-back tests on 19 Dec 2026, two of them ended with 126 unique
postings out of a `count` of 127. `fetch_snapshot` handles this by fetching the whole listing
again, up to three times, until the number of unique postings matches `count`. If it still does
not match after the last attempt, that result is passed on and `extract_jobs` rejects it.

`extract_jobs` refuses a response it cannot trust, and raises `ValueError` in two cases:

- `from_alternative` is true. When a search has no results (for example an offset past the end),
  Kalibrr silently returns unrelated "alternative" postings instead of an empty list, together
  with a much larger `count`.
- The number of unique postings differs from `count`. This catches a snapshot with postings
  missing, whether from a shifting order or a change in the page cap, which would otherwise
  look like a normal run. This check is what caught Kalibrr's cap: from the daily run of
  18 Dec 2026 (WIB), a request with `limit=200` returned 100 postings against a `count` of
  127, and every run failed until paging was added.

`client.py` knows how to talk to Layer 1. `send_job` posts one payload to `/jobs` under the
base URL it is given and returns the response.

`run.py` wires the two together and is the command line entry point: it parses the flags,
fetches, extracts and maps, then either sends each posting and prints the status code and body,
so a scheduled run leaves a trace in the journal, or with `--dry-run` prints the mapped payload
instead of sending it.

A few mapping choices are deliberate. `ext_id` is Kalibrr's numeric job id, so a posting keeps
the same identity across runs and duplicates are caught by the API. `description` is stored as
raw HTML, because stripping tags can happen later but discarded data cannot be recovered.
`location` joins city, region and country, and leaves out the street address so that many
postings can share one label.

## Running

Install the workspace once from its root with `uv sync --all-packages` (see the
[root README](../../README.md)). A bare `uv sync` or `uv run` at the root does not install the
scraper, because the root is not a package itself. After that the scraper is available as the
`scraper` command from anywhere inside the workspace:

```sh
uv run scraper --help
```

To try it without sending anything, use `--dry-run`. It still fetches from Kalibrr, so it needs
network access, but it prints each mapped payload instead of posting it, and Layer 1 does not
need to be running:

```sh
uv run scraper --dry-run | head -n 3
```

Cutting the output short like this makes the command exit with status 1 and no traceback,
because the full output was never written.

A real run needs Layer 1 to be up first, see [`software/api`](../../software/api). It expects
the API at `http://127.0.0.1:8000`, and `--api-url` points it somewhere else:

```sh
uv run scraper
uv run scraper --api-url http://192.168.1.20:8000
```

The URL is the base of the API, without `/jobs`. Each posting prints one line. A new posting returns `201`, and one that is already stored
returns `200 {'status': 'duplicate'}`, so running the scraper twice in a row is safe.

If the API is not accepting connections yet, `send_job` retries up to five times, sleeping 2,
4, 8 and 16 seconds between attempts. Only `httpx.ConnectError` is retried. A connection error
means the request never reached the server, so repeating it cannot create a second row. Any
other error, and a connection error on the fifth attempt, is raised, so the run still exits
with a failure when the API is really down. Each retry prints `Attempt no N | sleep S` to
stderr, so a run that recovered after a wait is visible in the journal.

The retry exists because of a boot race. When the machine starts, systemd launches the API and
the scrape run at the same moment, and the scraper can reach port 8000 before uvicorn has
finished starting. `After=` does not help here, since systemd considers a `Type=simple` service
started as soon as its process forks, not when its port opens.

## Scheduling

The scraper runs once a day from a systemd user timer. The unit files live outside this
repository, under `~/.config/systemd/user/`, so they are reproduced here.

`jobradar-scrape.service`:

```ini
[Unit]
Description=jobradar scrape run (Layer 2)
# The user manager has no network-online.target, and after a suspend the
# Persistent= catch-up fires before Wi-Fi is back. Wait for DNS instead.

[Service]
Environment=PYTHONUNBUFFERED=1
Type=oneshot
WorkingDirectory=/home/odin/learning/automation/scraper
ExecStartPre=/usr/bin/timeout 180 /bin/sh -c 'until getent hosts www.kalibrr.id >/dev/null; do sleep 5; done'
ExecStart=/home/odin/.local/bin/uv run python -m scraper.run
```

`PYTHONUNBUFFERED=1` is there because Python block-buffers stdout whenever it is not attached
to a terminal, and under systemd stdout is a pipe into the journal. Without it, a run that
finishes normally flushes everything at exit, so its whole output carries the same timestamp
and the journal says nothing about pacing, while a run killed by `SIGTERM` never flushes at
all and leaves no trace of what it did. Stderr is line buffered and is not affected, so
tracebacks still arrive either way.

`ExecStartPre` waits up to three minutes for `www.kalibrr.id` to resolve before the run
starts. Most runs are catch-ups that fire the moment the laptop wakes from suspend, which is
exactly when Wi-Fi has not reconnected yet. `After=network-online.target` cannot cover this: a
user manager has no such target, and on a system manager it is only reached once at boot, never
after a resume. This is a different race from the one the retry in `send_job` handles, which
is about the local API, not the network.

`jobradar-scrape.timer`:

```ini
[Unit]
Description=Run jobradar scrape daily

[Timer]
OnCalendar=*-*-* 00:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

A timer is used instead of cron because of `Persistent=true`. If the machine is asleep or off
at the scheduled time, the missed run fires as soon as it comes back, while cron would simply
skip that day. The schedule is midnight on purpose: by the time the laptop is first opened on
any day, that day's run has already been missed, so it fires on the first login or resume of
the day, whether that is 8 in the morning or 2 in the afternoon. With a 10:00 schedule, opening
the laptop at 8 meant waiting until 10, and closing it before then meant no run until the next
open.

Useful commands:

```sh
systemctl --user daemon-reload                       # after editing a unit file by hand
systemctl --user enable --now jobradar-scrape.timer
systemctl --user list-timers
systemctl --user start jobradar-scrape.service       # run once, now
journalctl --user -u jobradar-scrape.service -n 25 --no-pager
```

## Status and known gaps

Working and verified by running it: a full run from Kalibrr to PostgreSQL through systemd,
a run against the search endpoint that stored all 141 work-from-home postings (14 already
stored, 127 new), both `ValueError` branches in `extract_jobs`, and recovery when the API comes
up partway through the retry window. Timer runs on the search endpoint have finished normally,
including a catch-up that fired on resume ten seconds before Wi-Fi reconnected, which the DNS
wait in `ExecStartPre` held until the network was back.

The page size of 100 is the cap Kalibrr enforced as of 19 Dec 2026. Earlier the same endpoint
accepted much larger values, so the cap can change again. If it drops below 100, pages come back
short, the unique count falls below `count`, and the run fails on the `count` check rather than
storing a partial set.

Closed postings are not tracked. A posting that disappears from the listing stays in the
database as if it were still open.

There is no filtering by role, level or location, and that is intentional. The scraper stores
every active posting, and filtering against the job criteria happens downstream, where the
criteria can change without losing data that was never stored. The work-from-home listing also
includes postings outside Indonesia, and region names are inconsistent (the same province
appears under more than one name), so exact string matching would leak anyway.

The tests in `tests/` cover `extract_jobs` only: one healthy response recorded from Kalibrr,
and one for each `ValueError` branch. `fetch_page`, `fetch_listing`, `fetch_snapshot` and
`to_job_in` have no tests, so paging, deduplication by id and the retry were verified only by
dry runs against the live endpoint. The branch where a posting has no location data, and
`location` falls back to `None`, has never been exercised by real data.

`playwright` is still listed as a dependency, although scraping no longer uses a browser. The
only code that imports it is `probe.py`, a leftover exploration script.
