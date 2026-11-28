# Implementation plan

## Goal

A small, unattended service that polls the main NFT calendars/launchpads at polite
intervals, detects **newly posted upcoming mints** as soon as they appear, stores them in a
normalized form, de-duplicates across sources, and notifies us.

Non-goals (MVP): minting, wallet interaction, price prediction, bypassing bot protection,
scraping sites that require a login.

## Stack

| Concern | Choice | Why |
|---|---|---|
| Language | **Python 3.12** | Best scraping ecosystem, fast to write adapters. |
| HTTP | **httpx** (async, HTTP/2) + **tenacity** (retries/backoff) | One client, per-host rate limits, conditional requests. |
| Parsing | **selectolax** (HTML), stdlib `json` for `__NEXT_DATA__`/APIs | Fast, simple. |
| Browser (only if needed) | **Playwright** — only for sites whose data is rendered by JS and that *allow* automated access | Not for bypassing challenges. |
| Models / validation | **Pydantic v2** | One `Mint` schema; parse errors surface schema drift. |
| Storage | **SQLite** (MVP) via **SQLAlchemy 2** + Alembic → Postgres when needed | Zero ops; same code later on Postgres/Supabase. |
| Scheduling | **APScheduler** inside one long-running process (per-source intervals + jitter) | Per-source cadence is easier than one global cron. |
| Notifications | **Telegram bot** and/or **Discord webhook** | Free, instant. |
| Config | `sources.yaml` + `.env` (API keys) via **pydantic-settings** | Add/tune sources without code changes. |
| Packaging / deploy | **uv** + **Docker**; run on a small VPS (Hetzner/DO, ~5 €/mo) with `restart: unless-stopped` | GitHub Actions cron is an option for 30-min cadence, but private-repo minutes run out at 15-min cadence and its timing is unreliable. |
| Quality | **pytest** with saved HTML/JSON fixtures, **ruff**, GitHub Actions CI | Adapters tested offline; no hitting sites in CI. |
| Observability | structured logs (structlog) + a `source_runs` table + daily health message | Know when a source breaks or goes silent. |

## Architecture

```
            sources.yaml
                 │
   ┌─────────────▼──────────────┐
   │ Scheduler (APScheduler)     │  per-source interval + jitter
   └─────────────┬──────────────┘
                 │ run(source)
   ┌─────────────▼──────────────┐
   │ Fetcher (httpx)             │  per-host rate limit, robots.txt,
   │                             │  ETag/If-Modified-Since, backoff on 429/403
   └─────────────┬──────────────┘
                 │ raw payload (optionally archived)
   ┌─────────────▼──────────────┐
   │ Source adapter              │  opensea.py, magiceden.py, cmc.py, …
   │  parse() -> list[RawMint]   │
   └─────────────┬──────────────┘
                 │
   ┌─────────────▼──────────────┐
   │ Normalizer + Deduper        │  UTC dates, chain names, price/currency,
   │                             │  match key: contract → slug → name+chain+date
   └─────────────┬──────────────┘
                 │ upsert
   ┌─────────────▼──────────────┐      ┌────────────────────┐
   │ Storage (SQLite/Postgres)   │─────▶│ Notifier (TG/DC)   │ new mint / date changed
   └─────────────────────────────┘      └────────────────────┘
```

Each source is one adapter class with a common interface:

```python
class Source(Protocol):
    name: str
    interval: timedelta
    async def fetch(self, client: Fetcher) -> bytes | dict: ...
    def parse(self, payload) -> list[RawMint]: ...
```

### Data model

`mints`
- `id`, `canonical_key` (unique; dedupe key)
- `name`, `chain`, `contract_address`, `slug`
- `mint_start_at` (UTC), `mint_end_at`, `price`, `price_currency`, `supply`
- `mint_url`, `website`, `twitter`, `discord`, `image_url`, `description`
- `first_seen_at`, `last_seen_at`, `updated_at`, `status` (upcoming/live/ended/cancelled)

`mint_sources` — one row per (mint, source): `source`, `source_item_id`, `source_url`,
`raw` (JSON), `first_seen_at`. Lets us show "seen on OpenSea + CMC" and measure which
source posts first.

`source_runs` — `source`, `started_at`, `duration_ms`, `http_status`, `items_found`,
`items_new`, `error`. Drives health checks.

## Politeness rules ("reasonable intervals, not hammering")

- Default interval **30 min**, ±20 % jitter; never below **10 min** for any HTML site.
  APIs with low volume (Magic Eden, nftsolana) every 60 min–24 h.
- One request at a time per host; ≥ 2 s between requests to the same host; pagination capped.
- Honest User-Agent with a contact URL; obey `robots.txt` and the site's ToS.
- Conditional requests (ETag / If-Modified-Since) where supported.
- On 429/5xx: exponential backoff; on 403/challenge: mark source as blocked and alert —
  **no CAPTCHA solving, no anti-bot evasion, no rotating proxies.**
- Budget check: total < ~3 requests/hour/site in steady state for HTML sites.

Initial intervals:

| Source | Interval |
|---|---|
| OpenSea Drops API | 15 min |
| CoinMarketCap upcoming | 30 min |
| Syndic Labs | 30 min |
| LaunchMyNFT | 30 min |
| Magic Eden Launchpad API | 60 min |
| objkt / Stargaze (optional) | 60 min |
| NFT Solana Calendar / NFTdroops | 24 h |

## Phases

**Phase 0 — skeleton (0.5 day)**
Repo layout, uv project, Docker, config, logging, SQLite + migrations, CI (ruff + pytest).

**Phase 1 — core pipeline with 2 API sources (1–1.5 days)**
Fetcher with rate limiting/backoff, `Mint` model, normalizer, dedupe, upsert,
OpenSea + Magic Eden adapters with fixture tests, CLI: `nftscraper run-once [--source X]`.

**Phase 2 — scheduler + notifications (0.5–1 day)**
APScheduler with per-source intervals, Telegram/Discord notifier (new mint, date change),
`source_runs` health tracking, daily summary.

**Phase 3 — HTML sources (1–2 days)**
CoinMarketCap, Syndic Labs (find XHR), LaunchMyNFT, nftsolana/NFTdroops.
Quality filter for self-serve launchpads (min supply/price, has socials, etc.).

**Phase 4 — deploy + hardening (0.5–1 day)**
Docker on VPS, restart policy, backups of the DB, alerts on: source error ≥ 3 runs,
source silent > 48 h, parse error (schema drift). 7-day unattended soak.

**Later / optional**
nftcalendar.io via permission/API, X/Discord announcements, on-chain new-contract
detection, small read-only web UI / JSON API / Google Sheet export.

## Definition of Done (MVP)

The work is done when **all** of these hold:

1. **Coverage** — adapters for OpenSea Drops, Magic Eden Launchpad, CoinMarketCap upcoming
   and at least 2 more working Tier 2 sources are live; every source in `docs/SOURCES.md`
   is either implemented or has a written reason why not.
2. **Freshness** — a mint posted on a source is stored within *(that source's interval + 5 min)*;
   verified on real new listings during the soak test.
3. **Correct data** — each stored mint has at minimum `name`, `chain`, `source_url` and
   `first_seen_at`; `mint_start_at` is stored in UTC when the source provides it.
   Spot-check of 20 random records against the source pages: ≥ 95 % fields correct.
4. **No duplicates** — the same project listed on several sources is one `mints` row with
   several `mint_sources` rows; re-running the scraper never creates duplicates
   (idempotent upsert, covered by tests).
5. **Polite** — per-source intervals, jitter, per-host limits, robots.txt and backoff are
   implemented and visible in logs; no source gets more than its budget; no bot-protection
   bypass anywhere in the code.
6. **Notifications** — a new mint (and a changed mint date) produces exactly one
   Telegram/Discord message with name, chain, date, price, links.
7. **Resilience** — one source failing/changing layout never stops the others; failures and
   silent sources trigger an alert.
8. **Tested** — every adapter has offline fixture tests; CI (ruff + pytest) is green on `main`.
9. **Runs unattended** — deployed with Docker, ran **7 days** without manual intervention;
   restart-safe (no lost or duplicated notifications after restart).
10. **Documented** — README covers setup, config, deploy, and "how to add a source"
    (a new simple source takes < 1 h).

## Open questions for the client

1. Which chains matter (ETH/Base/Solana only, or also Tezos/Cosmos/BTC ordinals/Abstract)?
2. Where should results go: Telegram/Discord, a Google Sheet, a DB/API they query, a web page?
3. Quality bar — every self-serve launchpad mint, or only curated/"serious" ones?
4. Is it OK to contact nftcalendar.io for API/feed access?
5. Are X/Twitter or Discord announcements in scope (paid APIs)?
6. Hosting: our VPS, or their infrastructure?
