# nftscrapper

Watches 10 NFT mint calendars, checking each one every 15 minutes to 2 hours, and reports newly listed
upcoming mints. Each mint gets its chain, date, price, supply, contract and X follower count, and the result goes to Telegram, Discord, any
webhook and a JSON feed.

```
🆕 New mint: FomoFuZZ
⛓ Ethereum
🗓 30 Nov 2026 15:00 EET
💰 Free
📜 0x4d5c…d1d3
📡 on 3 calendars · ✅ verified · 🐦 157 · since 2026-10
🔗 NFT Calendar · website · twitter · market
```

- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Telegram bot](#telegram-bot)
- [Discord](#discord)
- [Webhook](#webhook)
- [JSON feed](#json-feed)
- [What each mint contains](#what-each-mint-contains)
- [Sources](#sources)
- [How it works](#how-it-works)
- [Running it](#running-it)
- [Adding a source](#adding-a-source)

## Quick start

Needs Python 3.12 and Google Chrome or Chromium. Chrome is only used to refresh the nftcalendar.io cookie.

```bash
git clone https://github.com/Chikh124/nftscrapper && cd nftscrapper
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                     # add TELEGRAM_BOT_TOKEN from @BotFather
.venv/bin/python -m nftscraper once      # poll every source once, no messages sent
.venv/bin/python -m nftscraper           # run: scheduler, bot, webhooks, feed
```

Send `/start` to the bot in Telegram. The first poll of each source only fills the database, so you are not
flooded with the current backlog. After that, each newly listed mint arrives as a card.

With Docker:

```bash
cp .env.example .env
docker compose up -d --build
```

The Docker image has not been tested yet, because the development machine has no Docker. The image
installs Chromium for the nftcalendar.io cookie.

## Configuration

All settings live in `.env`. Only the bot token is required.

| Variable | Default | What it does |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | required | Token from @BotFather |
| `ADMIN_CHAT_ID` | all subscribers | Telegram chat that receives source health alerts. Send `/start` to the bot, then find your id with @userinfobot |
| `BOT_TZ` | `Europe/Kyiv` | Timezone for dates in Telegram cards, `/today`, the 09:00 digest and reminders |
| `WEBHOOK_URLS` | off | Comma-separated URLs. Discord webhook URLs get Discord messages, all others get JSON |
| `WEBHOOK_SECRET` | off | Signs every JSON webhook with `X-Signature: sha256=<hex>` |
| `FEED_PORT` | off | Port for `GET /feed.json` |
| `FEED_HOST` | `127.0.0.1` | Set `0.0.0.0` to accept connections from other machines |
| `FEED_TOKEN` | off | Require `?token=` or `Authorization: Bearer` on the feed |
| `DB_PATH` | `data/mints.db` | SQLite database. The nftcalendar.io cookie is stored next to it |
| `CHROME_PATH` | auto-detected | Chrome or Chromium binary, if it is not found on its own |

The token gives full control of the bot. Keep it only in `.env`, which git ignores. If it leaks, revoke it in
@BotFather with `/revoke`.

## Telegram bot

| Command | What it does |
|---|---|
| `/start`, `/stop` | Subscribe or unsubscribe this chat |
| `/upcoming` | Next mints, dated first, then the newest without a date |
| `/today`, `/week` | Dated mints from now until the end of today, or the next 7 days |
| `/hot` | Ranked by how many calendars list the mint and by X followers |
| `/search name` | Find a mint by name |
| `/chains solana base` | Only these chains. `/chains all` resets. `sol`, `eth` and `bsc` work as aliases |
| `/quality on` | Skip mints with no website or X, under 500 followers, an X account younger than 30 days, or a deleted X account |
| `/quiet on` | No per-mint messages. Only the daily digest, 🔥 alerts and reminders |
| `/status` | Last run, item count and error for each source |
| 🔔 button | Reminder 1 hour and 15 minutes before a timed mint, or at 09:00 on the day of a date-only mint |

What the bot sends:

| Message | When |
|---|---|
| 🆕 New mint | A calendar lists a mint the bot has not seen. Cards are grouped into as few messages as possible |
| 🔁 Date changed | The calendar that set the date moves it. A second calendar with a different date is ignored, so dates don't flip between calendars |
| 🔥 Now on 3 calendars | A third calendar lists the same mint. Sent once per mint |
| Daily digest | After 09:00 local time, the top 10 mints of the next 48 hours |
| ⚠️ Source alert | To `ADMIN_CHAT_ID`, when a source fails 3 runs in a row or returns 0 items twice after returning items. The second case usually means its page layout changed |

## Discord

1. In Discord, open the channel settings and go to Integrations, then Webhooks, then New Webhook.
2. Copy the webhook URL.
3. Add it to `.env`: `WEBHOOK_URLS=https://discord.com/api/webhooks/…`
4. Restart the bot.

Each event arrives as a message with one embed per mint, and up to 10 embeds per message. An embed has:
- the name, linking to the calendar page;
- the chain;
- the start time, which Discord shows in each reader's own timezone together with "in 3 hours";
- price, supply, X followers and account age, contract, and the calendars listing the mint;
- links to the website, X, Discord and marketplace.

Mentions are turned off, so a mint called `@everyone` cannot ping the server.

## Webhook

Every URL in `WEBHOOK_URLS` that is not a Discord webhook gets a JSON `POST` for each event:

```json
{
  "event": "new",
  "mints": [
    {
      "id": "fomofuzz",
      "name": "FomoFuZZ",
      "chain": "ethereum",
      "start": "2026-11-30T13:00:00Z",
      "date_only": false,
      "price": "Free",
      "supply": null,
      "contract": "0x4d5ca56ac6d29cd2693302631efadc4a389ed1d3",
      "verified": true,
      "twitter_followers": 157,
      "twitter_dead": false,
      "twitter_joined": "2026-10-21",
      "sources": ["NFT Calendar", "NXT Drop", "NFT Drop List"],
      "score": 9.2,
      "first_seen": "2026-11-28T20:42:03+00:00",
      "links": {
        "source": "https://nftcalendar.io/event/fomofuzz-free-mint/",
        "website": "https://fomofuzz.lol/",
        "twitter": "https://x.com/fomofuzz_lol",
        "market": "https://opensea.io/collection/fomofuzz-nft"
      }
    }
  ]
}
```

- **Events.** `event` is `new`, `date_changed` or `hot`, the same events as in Telegram. Telegram's `/chains`
  and `/quality` filters don't apply, so the webhook receives every mint.
- **Mint fields.**
  - `start` is UTC. With `date_only: true`, only the day is known, and the time reads `00:00:00Z`.
  - `twitter_followers` is `null` when the mint has no X account.
  - `twitter_dead` is `true` when the X account was deleted or suspended.
  - `score` is the ranking used by `/hot`.
- **Delivery.** A failed request is retried once. If both attempts fail, the event is logged and dropped, but
  the mint stays available in the JSON feed.

With `WEBHOOK_SECRET` set, check the signature on your side:

```python
import hashlib, hmac

def valid(body: bytes, header: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header, expected)
```

## JSON feed

With `FEED_PORT=8787` set, `http://127.0.0.1:8787/feed.json` serves upcoming mints, newest first. Past mints
and mints still waiting for details are left out.

The response is a [JSON Feed 1.1](https://jsonfeed.org) document, so feed readers and tools like Zapier or n8n
accept it as is. Each item carries the full mint object from the webhook section in `_mint`.

| Query | Example |
|---|---|
| `chain` | `/feed.json?chain=sol` |
| `limit` | `/feed.json?limit=50`, default 200, at most 500 |
| `token` | `/feed.json?token=…`, needed when `FEED_TOKEN` is set |

To pick up new mints by polling, remember the item `id`s you have already seen.

## What each mint contains

| Field | Where it comes from |
|---|---|
| Name, chain, date | The calendar list page, on every poll |
| Exact time, price, supply, website, X, Discord, marketplace, contract, verified | The mint's own page on its calendar, fetched once per new mint before it is announced |
| X followers and account age | `api.fxtwitter.com`, falling back to `api.vxtwitter.com`. No X API key needed. Refreshed daily while the mint is upcoming |

Some fields stay empty because the source never publishes them:
- **nftcalendar.io** rarely lists price or supply.
- **Stargaze** publishes no socials.
- **Highlight** creators seldom link an X account.

**Why "X account not found" needs two checks.** fxtwitter sometimes answers 404 for accounts that exist, so
an account only counts as not found when both services say so.

**Accounts younger than 30 days.** They show a ⚠️ in the card, rank lower in `/hot` and the digest, and are
hidden by `/quality on`.

## Sources

| Source | Method | Polled every |
|---|---|---|
| nftcalendar.io | HTML `/events/` and `/b/<chain>/`, Cloudflare cookie from headless Chrome | 30 min |
| NXT Drop | Base44 entity API, filtered by `mint_date` on the server | 20 min |
| Alphabot | `/api/projectData/search` | 30 min |
| Tessera | Server-rendered `/calendar` | 30 min |
| NFT Drop List | JSON embedded in `/collections?status=upcoming` | 60 min |
| OpenSea Drops | Query results embedded in `/drops` | 15 min |
| LaunchMyNFT | `__NEXT_DATA__` featured collections | 30 min |
| Highlight | `api.highlight.xyz/collection/discover` | 30 min |
| Stargaze | Launchpad API | 2 h |
| objkt | GraphQL open editions | 60 min |

[docs/SOURCES.md](docs/SOURCES.md) has the endpoints, typical volumes and the calendars that were dropped as
dead or stale.

## How it works

- **One process.** It polls Telegram for 30 seconds at a time, and that wait doubles as the scheduler's sleep.
  Between waits it polls the sources that are due, adds details, sends messages and checks reminders.
- **Polite polling.**
  - Each source has its own interval with ±20% jitter.
  - The schedule is stored in SQLite, so a restart doesn't trigger a burst of requests.
  - robots.txt is respected.
  - Requests use an honest User-Agent, except the nftcalendar.io browser session.
- **Merging across calendars.** Mints are matched by name, so "Cool Cats!" and "cool cats" are one mint. The
  first calendar's values win, and later calendars fill the gaps.
- **No lost messages.** New mints go through an outbox (`mints.notified`). If the process stops before
  sending, the mints are sent on the next start. A Telegram rate limit waits as long as Telegram asks, and a
  network error is retried once.
- **Clean links.** Only absolute `http(s)` links reach Telegram, Discord, webhooks or the feed. A bad link in
  scraped data would otherwise make Telegram reject the whole message.

## Running it

- **Logs.** Standard output. `python -m nftscraper | tee -a data/bot.log` keeps a file.
- **Health.** `/status` in Telegram shows each source's last run.
- **Starting over.** Stop the bot and delete `data/mints.db`. The next start seeds silently again.
- **Tests.** `.venv/bin/python -m unittest` runs offline on saved real responses in `tests/fixtures/`.

## Adding a source

Create `nftscraper/sources/<name>.py`:

```python
NAME = "My Calendar"
URL = "https://example.com/upcoming"    # fetched by default, and checked against robots.txt
INTERVAL = 30 * 60                      # seconds, at least 600

def parse(text):                        # required
    return [{"id": ..., "name": ..., "chain": ..., "start": "2026-12-01T18:00:00Z",
             "price": ..., "supply": ..., "url": ..., "twitter": ..., "website": ...}]

def fetch(http):                        # optional, when one GET of URL is not enough
    ...

def detail(http, m):                    # optional, called once per new mint
    return {"start": ..., "discord": ..., "market": ..., "contract": ...}
```

- `start` is UTC. Use `T00:00:00Z` for day-only dates and `None` when there is no date.
- Missing values are `None`.
- `followers` and `discord` may be added to the parse result.

Then:
1. Save a real response as `tests/fixtures/<name>.<ext>`.
2. Add the module to `nftscraper/sources/__init__.py`.
3. Run the tests.

**Finding a site's endpoints.** `scripts/capture_har.py` records a HAR of a page with Playwright, and
[REA](https://github.com/morluto/rea) lists the requests in it:
`rea inspect-web-network-capture site.har har --json`.

REA rejects HARs from Chromium until two fields are fixed: remove IPv6 `serverIPAddress` values and clamp
negative timings to zero.
