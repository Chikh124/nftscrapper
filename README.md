# nftscrapper

Polls the live NFT calendars/launchpads at polite intervals, stores **upcoming mints** in SQLite
(deduped across sources) and pushes newly posted mints to a **Telegram bot** with filters, hype
signals, reminders and a daily digest.

Pure Python 3.12 stdlib, plus Playwright and Chrome only to refresh nftcalendar.io's Cloudflare cookie.

## Run

```bash
cp .env.example .env              # TELEGRAM_BOT_TOKEN; optional ADMIN_CHAT_ID, BOT_TZ, WEBHOOK_*, FEED_*
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m nftscraper once   # fetch every source once, no Telegram (smoke test)
.venv/bin/python -m nftscraper        # run forever: scheduler + bot
.venv/bin/python -m unittest          # offline tests (fixtures, no network)
# or: docker compose up -d --build    (Dockerfile untested: no Docker on the dev machine)
```

## Bot

Send `/start` to subscribe.

| Command | What |
|---|---|
| `/upcoming` | next mints (dated first, then newest TBA) |
| `/today`, `/week` | dated mints in that window (local time, `BOT_TZ`, default Europe/Kyiv) |
| `/hot` | ranked by hype: number of calendars listing it + Twitter followers |
| `/search name` | find a mint |
| `/chains solana base` | only these chains (`/chains all` resets; aliases like sol/eth/bsc work) |
| `/quality on` | skip mints without socials, with < 500 followers, a < 30-day-old X account, or a dead X account |
| `/quiet on` | no per-mint pings, only the digest, 🔥 alerts and reminders |
| `/status` | per-source health |
| 🔔 button | remind 1h and 15m before start (date-only mints: 09:00 on the day) |

What it sends:
- **🆕 New mint**: batched into as few messages as possible.
- **🔁 Date changed**: only when the source that set the date moves it, so calendars with day-only vs exact
  times don't flip-flop.
- **🔥 Now on 3 calendars**: hype signal, once per mint.
- **☀️ Daily digest**: top 10 for the next 48h, after 09:00 local.
- **⚠️ Health alerts** (to `ADMIN_CHAT_ID`): a source failed 3 runs in a row, or it suddenly returns 0 items
  (its layout probably changed).

**Details per mint.** Each new mint is enriched before it is announced:
- **Detail page** of its source (one request per new mint, never per poll): exact time, supply, price,
  Discord, marketplace link, contract, and the "verified" badge on nftcalendar.io.
- **X/Twitter**: followers and account age via the public `api.fxtwitter.com`, falling back to
  `api.vxtwitter.com`. No X API key is needed. An account counts as "not found" only when both services agree,
  because fxtwitter returns spurious 404s.
- **Shown in the card** as `🐦 12.4k · since 2024-03`. An account younger than 30 days shows ⚠️, and a dead
  account shows "⚠️ X account not found".
- **Kept fresh**: counts are cached for 24 h and refreshed daily while a mint is upcoming.
- **Used in rankings**: they feed `/hot`, the digest score and `/quality`.

The first run of each source only seeds the DB. Notifications go through an outbox (`mints.notified`),
so a crash re-sends rather than loses them. A Telegram 429 waits `retry_after` and retries.

## Webhook and JSON feed

For use outside Telegram. Both are off until configured in `.env`.

**Webhook.** Set `WEBHOOK_URLS=https://a.example/hook,https://b.example/hook`. The bot POSTs the same events the
Telegram alerts carry:

```json
{"event": "new | date_changed | hot",
 "mints": [{"id": "fomofuzz", "name": "FomoFuZZ", "chain": "ethereum", "start": "2026-11-30T13:00:00Z",
            "date_only": false, "price": "Free", "supply": null, "contract": "0x4d5c…d1d3", "verified": true,
            "twitter_followers": 157, "twitter_dead": false, "twitter_joined": "2026-10-21",
            "sources": ["NFT Calendar", "NXT Drop", "NFT Drop List"], "score": 9.2,
            "first_seen": "2026-11-28T20:42:03+00:00",
            "links": {"source": "…", "website": "…", "twitter": "…", "discord": "…", "market": "…"}}]}
```

With `WEBHOOK_SECRET` set, each request carries `X-Signature: sha256=<HMAC-SHA256 of the raw body>`. A failed POST
is retried once and then logged. Anything missed is still available in the feed.

**JSON feed.** Set `FEED_PORT=8787` and `GET /feed.json` returns upcoming, enriched mints, newest first. The format
is [JSON Feed 1.1](https://jsonfeed.org), so feed readers accept it as-is, and each item's `_mint` field holds the
object shown above.
- **Filters:** `?chain=sol` and `?limit=50` (500 max).
- **Polling:** dedupe on `id`.
- **Binding:** it listens on `127.0.0.1` by default. Set `FEED_HOST=0.0.0.0` to expose it.
- **Auth:** with `FEED_TOKEN` set, a request needs `?token=` or `Authorization: Bearer`.

## Sources (live data, checked 2026-11-28)

| Source | How | Interval |
|---|---|---|
| nftcalendar.io | HTML `/events/` + `/b/<chain>/`; Cloudflare cookie from headless Chrome, then plain HTTP | 30 min |
| NXT Drop (nxtdrop.app) | Base44 entity API, filtered server-side by `mint_date` | 20 min |
| Alphabot | `/api/projectData/search` mint calendar | 30 min |
| Tessera (tesserapp.org) | server-rendered `/calendar` | 30 min |
| NFT Drop List | JSON embedded in `/collections?status=upcoming` | 60 min |
| OpenSea Drops | `/drops` embedded query results | 15 min |
| LaunchMyNFT | `__NEXT_DATA__` featured collections | 30 min |
| Highlight | `api.highlight.xyz/collection/discover` (live editions, mostly Base) | 30 min |
| Stargaze (Cosmos) | launchpad API | 2 h |
| objkt (Tezos) | GraphQL open editions | 60 min |

Dropped as dead or stale: CoinMarketCap upcoming (newest entry Mar 2025), Magic Eden launchpad API,
NFTdroops, NFT Solana Calendar, Minty Score, Syndic Labs, rarity.tools, nftgo, kyzzen, nftradius.
Details are in [docs/SOURCES.md](docs/SOURCES.md).

Politeness: one request per page per run, ±20 % jitter, honest User-Agent (except the nftcalendar.io browser
session), robots.txt checked, and the schedule survives restarts.

## How endpoints were found

`scripts/capture_har.py` records a HAR of each calendar page with Playwright. The HARs are then inspected
with [REA](https://github.com/morluto/rea): `rea inspect-web-network-capture site.har har --json`.
Chromium HARs need IPv6 `serverIPAddress` removed and negative timings clamped first, otherwise REA's
schema check rejects them.

## Add a source

Create `nftscraper/sources/<name>.py` with:
- `NAME`, `URL`, `INTERVAL` (seconds, ≥ 600)
- `parse(text) -> list[dict]`, with keys `id name chain start price supply url twitter website` and optionally
  `followers`. `start` is ISO UTC `YYYY-MM-DDTHH:MM:SSZ`; use `T00:00:00Z` for date-only, or `None`.
- optionally `fetch(http) -> str`, for sources that need several requests or custom headers.
- optionally `detail(http, m) -> dict`, called once per new mint: extra/better fields such as start, price,
  supply, twitter, website, discord, market, contract.

Save a real response to `tests/fixtures/<name>.*`, register the module in `nftscraper/sources/__init__.py`,
then run `python -m unittest`.
