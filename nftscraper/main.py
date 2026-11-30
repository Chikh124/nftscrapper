"""Poll NFT calendars at polite intervals, store mints in SQLite, push new ones to Telegram subscribers.

python -m nftscraper        # run forever (scheduler + bot)
python -m nftscraper once   # fetch every source once, print counts, no Telegram
"""
import hashlib
import hmac
import html
import json
import logging
import math
import os
import random
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from .sources import SOURCES

log = logging.getLogger("nftscraper")
UA = "nftscraper/0.1 (+https://github.com/Chikh124/nftscrapper)"
TZ = ZoneInfo(os.environ.get("BOT_TZ", "Europe/Kyiv"))  # display + digest/reminder clock
HOT = 3  # "seen on N calendars" alert threshold
SCHEMA = """
CREATE TABLE IF NOT EXISTS mints(key TEXT PRIMARY KEY, name TEXT, chain TEXT, start TEXT,
                                 data TEXT, sources TEXT, first_seen TEXT);
CREATE TABLE IF NOT EXISTS runs(source TEXT, at REAL, items INT, new INT, error TEXT);
CREATE TABLE IF NOT EXISTS subs(chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS watch(chat_id INTEGER, key TEXT, sent INT DEFAULT 0, PRIMARY KEY(chat_id, key));
CREATE TABLE IF NOT EXISTS twitter(handle TEXT PRIMARY KEY, followers INT, joined TEXT, fetched REAL);
"""
MIGRATIONS = [  # v2 columns; ALTER fails harmlessly once applied
    "ALTER TABLE mints ADD COLUMN start_src TEXT",
    "ALTER TABLE mints ADD COLUMN notified INT DEFAULT 1",  # 0 = queued for the "new mint" broadcast
    "ALTER TABLE subs ADD COLUMN chains TEXT",  # comma list, NULL = all
    "ALTER TABLE subs ADD COLUMN quality INT DEFAULT 0",  # 1 = only mints with twitter/website
    "ALTER TABLE subs ADD COLUMN quiet INT DEFAULT 0",  # 1 = only digest, hot alerts, reminders
    "ALTER TABLE mints ADD COLUMN enriched INT DEFAULT 0",  # 1 = detail page + twitter looked up
    "ALTER TABLE mints ADD COLUMN tw TEXT",  # twitter handle, joins the twitter cache
]
TW_TTL = 24 * 3600  # refresh follower counts daily
NEW_ACCOUNT_DAYS = 30
LINKS = (("source", "url"), ("website", "website"), ("twitter", "twitter"), ("discord", "discord"), ("market", "market"))
CHAIN_ALIASES = {"sol": "solana", "eth": "ethereum", "bsc": "bnb", "bnb chain": "bnb", "base-coinbase": "base",
                 "matic": "polygon", "btc": "bitcoin", "ordinals": "bitcoin", "robinhood chain": "robinhood"}


def http(url, data=None, timeout=30, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


_robots = {}


def allowed(url):
    p = urllib.parse.urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.parse(http(base + "/robots.txt", timeout=15).splitlines())
        except Exception:  # no robots.txt / unreachable -> nothing disallowed
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(UA, url)


def connect(path=None):
    path = path or os.environ.get("DB_PATH", "data/mints.db")
    if path != ":memory:":
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    for sql in MIGRATIONS:
        try:
            db.execute(sql)
        except sqlite3.OperationalError:
            pass
    return db


# ---------- data ----------

def utcnow():
    return datetime.now(timezone.utc)


def chain_of(s):
    s = (s or "").strip().lower()
    return None if len(s) > 24 else CHAIN_ALIASES.get(s, s) or None  # longer = a parser grabbed stray text


def dayonly(start):
    # ponytail: a real 00:00 UTC mint is treated as "date only"; add an explicit flag if that bites
    return bool(start) and start.endswith("T00:00:00Z")


def ts(start):
    return datetime.fromisoformat(start.replace("Z", "+00:00"))


def key(m, src):
    # ponytail: dedupe across sources by normalized name; chain labels differ too much between sites to key on
    return re.sub(r"[^a-z0-9]", "", m["name"].lower()) or f'{src}:{m["id"]}'


def ingest(db, src, items, seed=False):
    """Upsert parsed mints. New rows are queued for broadcast (notified=0) unless seeding.
    Returns (new_count, moved_keys, hot_keys)."""
    new, moved, hot, seen = 0, [], [], set()
    now = utcnow().isoformat(timespec="seconds")
    for m in items:
        k = key(m, src)
        if k in seen:  # same project listed twice by one source: both dates would flip-flop every run
            continue
        seen.add(k)
        row = db.execute("SELECT start, sources, data, start_src FROM mints WHERE key=?", (k,)).fetchone()
        if row is None:
            db.execute("INSERT INTO mints(key, name, chain, start, data, sources, first_seen, start_src, notified) "
                       "VALUES(?,?,?,?,?,?,?,?,?)", (k, m["name"], chain_of(m.get("chain")), m.get("start"),
                                                     json.dumps(m), src, now, src if m.get("start") else None, int(seed)))
            new += 1
            continue
        start, sources, data, start_src = row
        srcs = sources.split(",")
        if src not in srcs:
            srcs.append(src)
            if len(srcs) == HOT:
                hot.append(k)
        s = m.get("start")
        if s and s != start:
            same_day = bool(start) and start[:10] == s[:10]
            if not start or (same_day and dayonly(start) and not dayonly(s)):
                start, start_src = s, src  # first date, or a more precise time for the same day: not a move
            elif src == start_src and not (same_day and dayonly(s)):
                start = s  # only the source that set the date can move it, so calendars can't flip-flop
                moved.append(k)
        old = json.loads(data)
        merged = {**{x: v for x, v in m.items() if v not in (None, "")}, **{x: v for x, v in old.items() if v not in (None, "")}}
        merged["start"] = start  # fill gaps from later sources, keep the first source's values
        db.execute("UPDATE mints SET start=?, start_src=?, sources=?, data=?, chain=COALESCE(chain, ?) WHERE key=?",
                   (start, start_src, ",".join(srcs), json.dumps(merged), chain_of(m.get("chain")), k))
    db.commit()
    return new, moved, hot


def link(u):
    """Only absolute http(s) URLs leave the bot: scraped values are untrusted, and Telegram rejects a whole
    message over one bad href."""
    return u if isinstance(u, str) and re.fullmatch(r"https?://[^\s<>\"']+", u) else None


def score(m, n):
    """Hype: calendars listing it + log10 of twitter followers when a source gives them."""
    young = (account_days(m) or 999) < NEW_ACCOUNT_DAYS
    return 2 * n + math.log10(max(m.get("followers") or 0, 0) + 1) + (1 if m.get("verified") else 0) - (3 if young else 0)


def when(start):
    if not start:
        return "date TBA"
    if dayonly(start):
        return ts(start).strftime("%d %b %Y")
    return ts(start).astimezone(TZ).strftime("%d %b %Y %H:%M %Z")


def fmt(m, srcs, tag="🆕 New mint"):
    e = lambda s: html.escape(str(s))
    lines = [f"{tag}: <b>{e(m['name'])}</b>" if tag else f"<b>{e(m['name'])}</b>"]
    if m.get("chain"):
        lines.append(f"⛓ {e(m['chain'])}")
    lines.append(f"🗓 {e(when(m.get('start')))}")
    if m.get("price"):
        lines.append(f"💰 {e(m['price'])}")
    if m.get("supply"):
        lines.append(f"📦 supply {e(m['supply'])}")
    if m.get("contract"):
        c = m["contract"]
        lines.append(f"📜 <code>{e(c[:6])}…{e(c[-4:])}</code>")
    hype = []
    if len(srcs) > 1:
        hype.append(f"📡 on {len(srcs)} calendars")
    if m.get("verified"):
        hype.append("✅ verified")
    f = m.get("followers")
    if f == -1:
        hype.append("⚠️ X account not found")
    elif f is not None:
        tw = f"🐦 {f / 1e6:.1f}M" if f >= 1e6 else f"🐦 {f / 1000:.1f}k" if f >= 1000 else f"🐦 {f}"
        days = account_days(m)
        if days is not None:
            tw += f" · ⚠️ account {days}d old" if days < NEW_ACCOUNT_DAYS else f" · since {m['tw_joined'][:7]}"
        hype.append(tw)
    if hype:
        lines.append(" · ".join(hype))
    links = [f'<a href="{e(m["url"])}">{e(srcs[0])}</a>' if link(m["url"]) else e(srcs[0])]
    links += [f'<a href="{e(m[k])}">{k}</a>' for k in ("website", "twitter", "discord", "market") if link(m.get(k))]
    lines.append("🔗 " + " · ".join(links))
    return "\n".join(lines)


def load(db, where="1", args=(), order="start IS NULL, start, first_seen DESC", limit=500):
    """[(rowid, data, sources_list, chain)]"""
    rows = db.execute(f"SELECT rowid, data, sources, chain FROM mints WHERE {where} ORDER BY {order} LIMIT ?",
                      (*args, limit)).fetchall()
    return [(r, json.loads(d), s.split(","), c) for r, d, s, c in rows]


def wants(sub, row):
    _, chains, quality, _ = sub
    _, m, _, chain = row
    if chains and chain not in chains.split(","):
        return False
    if not quality:
        return True
    f, days = m.get("followers"), account_days(m)
    return bool(m.get("twitter") or m.get("website")) and f != -1 and (f is None or f >= 500) \
        and (days is None or days >= NEW_ACCOUNT_DAYS)


def future_or_tba():
    """SQL filter: dated mints from today (local day for day-only dates) on, plus undated ones."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    return "(start IS NULL OR start >= ? OR (start LIKE '%T00:00:00Z' AND substr(start,1,10) >= ?))", \
        (utcnow().strftime("%Y-%m-%dT%H:%M"), today)


# ---------- enrichment ----------

def tw_handle(url):
    m = re.search(r"(?:twitter|x)\.com/(?:#!/)?@?([A-Za-z0-9_]{1,15})(?:[/?#]|$)", url or "")
    h = m and m.group(1).lower()
    return None if not h or h in {"i", "intent", "home", "search", "hashtag", "share", "explore"} else h


def twitter_lookup(h):
    """Public profile via fxtwitter, falling back to vxtwitter (no X API key). -> (followers, joined) or (-1, None).
    fxtwitter returns spurious 404s, so "account gone" needs both services to agree."""
    # ponytail: unofficial services; if both die, swap this one function for another provider
    q = urllib.parse.quote(h)
    misses, last = 0, RuntimeError(f"no twitter data for {h}")
    for url, fk, jk in ((f"https://api.fxtwitter.com/{q}", "followers", "joined"),
                        (f"https://api.vxtwitter.com/{q}", "followers_count", "created_at")):
        try:
            u = json.loads(http(url, timeout=20))
            if u.get("code") == 404:  # fxtwitter can say 404 in the body
                misses += 1
                continue
            u = u.get("user", u)
            joined = datetime.strptime(u[jk], "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc)
            return u[fk], joined.strftime("%Y-%m-%d")
        except urllib.error.HTTPError as ex:
            misses += ex.code == 404
            last = ex
        except (ValueError, KeyError, OSError) as ex:
            last = ex
    if misses == 2:
        return -1, None  # suspended / deleted / never existed: a red flag worth showing
    raise last


def twitter(db, h):
    """Cached lookup; writes the numbers into every mint with this handle."""
    row = db.execute("SELECT followers, joined, fetched FROM twitter WHERE handle=?", (h,)).fetchone()
    if not row or time.time() - row[2] > TW_TTL:
        f, j = twitter_lookup(h)
        db.execute("INSERT OR REPLACE INTO twitter VALUES(?,?,?,?)", (h, f, j, time.time()))
        row = (f, j, time.time())
        time.sleep(1)
    db.execute("UPDATE mints SET data=json_set(data, '$.followers', ?, '$.tw_joined', ?) WHERE tw=?", (row[0], row[1], h))
    return row[:2]


def enrich(db, budget=6):
    """Fill details for a few mints per tick: queued announcements first, then the soonest backlog."""
    by_name = {s.NAME: s for s in SOURCES}
    rows = db.execute("SELECT key, data, sources, start FROM mints WHERE enriched=0 "
                      "ORDER BY notified, start IS NULL, start LIMIT ?", (budget,)).fetchall()
    for k, data, sources, start in rows:
        m = json.loads(data)
        src = by_name.get(sources.split(",")[0])
        try:
            if src and hasattr(src, "detail"):
                d = src.detail(http, m)
                time.sleep(1.5)  # polite to the detail host
                ds = d.pop("start", None)
                if ds and (not start or (dayonly(start) and not dayonly(ds) and ds[:10] == start[:10])):
                    start = m["start"] = ds  # exact time for a date-only mint; not a move
                m.update({x: v for x, v in d.items() if v not in (None, "") and not m.get(x)})
            h = tw_handle(m.get("twitter"))
            db.execute("UPDATE mints SET data=?, start=?, tw=?, enriched=1 WHERE key=?", (json.dumps(m), start, h, k))
            if h:
                twitter(db, h)
        except Exception as ex:
            log.warning("enrich %s failed: %s", k, ex)
            db.execute("UPDATE mints SET enriched=1 WHERE key=?", (k,))  # don't block the outbox on a flaky page
        db.commit()


def refresh_twitter(db, n=3):
    """Keep follower counts current for mints that are still upcoming."""
    w, a = future_or_tba()
    for (h,) in db.execute(f"SELECT DISTINCT m.tw FROM mints m LEFT JOIN twitter t ON t.handle=m.tw WHERE m.tw IS NOT NULL "
                           f"AND {w} AND (t.fetched IS NULL OR t.fetched < ?) ORDER BY t.fetched LIMIT ?",
                           (*a, time.time() - TW_TTL, n)).fetchall():  # stale, or never fetched (earlier error)
        try:
            twitter(db, h)
        except Exception as ex:
            log.warning("twitter %s failed: %s", h, ex)
    db.commit()


def account_days(m):
    j = m.get("tw_joined")
    return (utcnow() - datetime.fromisoformat(j).replace(tzinfo=timezone.utc)).days if j else None


# ---------- Telegram ----------

def tg(method, **params):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    return json.loads(http(url, urllib.parse.urlencode(params).encode(), timeout=60))["result"]


def send(db, chat_id, text, buttons=None):
    params = dict(chat_id=chat_id, text=text, parse_mode="HTML", disable_web_page_preview="true")
    if buttons:
        params["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    for attempt in (0, 1):
        try:
            tg("sendMessage", **params)
        except urllib.error.HTTPError as ex:
            if ex.code == 429 and attempt == 0:  # flood limit: wait as told, retry once
                time.sleep(json.loads(ex.read() or b"{}").get("parameters", {}).get("retry_after", 5))
                continue
            if ex.code == 403:  # user blocked the bot
                db.execute("DELETE FROM subs WHERE chat_id=?", (chat_id,))
                db.commit()
            else:
                log.warning("send to %s failed: %s", chat_id, ex)
        except OSError as ex:  # DNS / connection blip: one retry, then give up on this message
            if attempt == 0:
                time.sleep(5)
                continue
            log.warning("send to %s failed: %s", chat_id, ex)
        except Exception as ex:
            log.warning("send to %s failed: %s", chat_id, ex)
        break
    time.sleep(0.05)  # stay under Telegram's ~30 msg/s


def subs(db):
    return db.execute("SELECT chat_id, chains, quality, quiet FROM subs").fetchall()


def send_cards(db, chat_id, rows, tag, header=None):
    """Batch cards into as few messages as fit in 4096 chars, with a 🔔 button per dated mint."""
    chunks, cur, btns = [], [header] if header else [], []
    for r in rows:
        card = fmt(r[1], r[2], tag)
        if sum(len(c) + 2 for c in cur) + len(card) > 3800 or len(btns) >= 10:
            chunks.append((cur, btns))
            cur, btns = [], []
        cur.append(card)
        if r[1].get("start"):
            btns.append([{"text": f"🔔 Remind: {r[1]['name'][:30]}", "callback_data": f"r:{r[0]}"}])
    if cur:
        chunks.append((cur, btns))
    for i, (cards, b) in enumerate(chunks):
        if i:
            time.sleep(1)  # ~1 msg/s per chat
        send(db, chat_id, "\n\n".join(cards), b)


def notify(db, keys, tag, event, loud_only=False):
    """Send these mints to every subscriber whose filters match (loud_only: skip /quiet ones) and to webhooks."""
    if not keys:
        return
    webhook(db, event, keys)
    rows = load(db, f"key IN ({','.join('?' * len(keys))})", keys)
    for sub in subs(db):
        if loud_only and sub[3]:
            continue
        mine = [r for r in rows if wants(sub, r)]
        if mine:
            send_cards(db, sub[0], mine, tag)


# ---------- webhook + JSON feed ----------

def export(db, where, args=(), order="first_seen DESC", limit=200):
    """Mints as plain JSON objects: the shape both the webhook and the feed use."""
    rows = db.execute(f"SELECT key, data, sources, chain, first_seen FROM mints WHERE {where} ORDER BY {order} LIMIT ?",
                      (*args, limit)).fetchall()
    out = []
    for k, data, sources, chain, first_seen in rows:
        m, srcs = json.loads(data), sources.split(",")
        f = m.get("followers")
        out.append({
            "id": k, "name": m["name"], "chain": chain, "start": m.get("start"),
            "date_only": dayonly(m.get("start")), "price": m.get("price"), "supply": m.get("supply"),
            "contract": m.get("contract"), "verified": bool(m.get("verified")),
            "twitter_followers": None if f == -1 else f, "twitter_dead": f == -1,
            "twitter_joined": m.get("tw_joined"), "sources": srcs, "score": round(score(m, len(srcs)), 2),
            "first_seen": first_seen,
            "links": {x: link(m.get(y)) for x, y in LINKS if link(m.get(y))},
        })
    return out


EVENTS = {"new": ("New mint", 0x5865F2), "date_changed": ("Date changed", 0xE0A030), "hot": (f"Now on {HOT} calendars", 0xE05A47)}
DISCORD = re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/")


def post(url, body, headers):
    """POST with one retry; a Discord 429 waits its retry_after first."""
    host = urllib.parse.urlsplit(url).netloc  # never log the URL itself: webhook URLs carry their secret
    for attempt in (0, 1):
        try:
            return http(url, data=body, timeout=10, headers={"Content-Type": "application/json", **headers})
        except urllib.error.HTTPError as ex:
            wait = json.loads(ex.read() or b"{}").get("retry_after", 2) if ex.code == 429 else 2
            log.warning("webhook %s failed: %s", host, ex)
            if ex.code < 500 and ex.code != 429:
                return  # our payload is wrong; retrying won't help
        except Exception as ex:  # ponytail: one retry, no queue; /feed.json covers anything missed
            log.warning("webhook %s failed: %s", host, ex)
            wait = 2
        if attempt == 0:
            time.sleep(min(float(wait), 30))


def chain_label(c):
    return "Chain unknown" if not c else c.upper() if len(c) <= 3 else c.title()


def discord_embed(m, color):
    """One mint as a Discord embed. <t:…> timestamps render in each reader's own timezone."""
    when_ = "date TBA" if not m["start"] else ts(m["start"]).strftime("%d %b %Y") if m["date_only"] else \
        f"<t:{int(ts(m['start']).timestamp())}:f> · <t:{int(ts(m['start']).timestamp())}:R>"
    fields = [("Price", m["price"]), ("Supply", m["supply"]),
              ("Calendars", f"{len(m['sources'])}: {', '.join(m['sources'])}" if len(m["sources"]) > 1 else None)]
    f, joined = m["twitter_followers"], m["twitter_joined"]
    if m["twitter_dead"]:
        fields.append(("X", "account not found"))
    elif f is not None:
        days = account_days({"tw_joined": joined})
        age = f" · account {days} days old" if days is not None and days < NEW_ACCOUNT_DAYS else \
            f" · since {joined[:7]}" if joined else ""
        fields.append(("X followers", f"{f:,}{age}"))
    if m["contract"]:
        fields.append(("Contract", f"`{m['contract']}`"))
    names = {"source": m["sources"][0], "website": "Website", "twitter": "X", "discord": "Discord", "market": "Market"}
    links = " · ".join(f"[{names[k]}]({u})" for k, u in m["links"].items())
    embed = {"title": m["name"][:256], "url": m["links"].get("source"), "color": color,
             "description": "\n".join(x for x in (f"{chain_label(m['chain'])} · {when_}",
                                                  "Verified by its submitter" if m["verified"] else None, links) if x),
             "fields": [{"name": n, "value": str(v)[:1024], "inline": n not in ("Contract", "Calendars")}
                        for n, v in fields if v not in (None, "")]}
    return {k: v for k, v in embed.items() if v not in (None, [])}  # Discord rejects nulls


def discord(url, event, mints):
    """Discord webhooks only take their own format: <= 10 embeds and 6000 embed chars per message."""
    title, color = EVENTS[event]
    chunks, size = [[]], 0
    for m in mints:
        e = discord_embed(m, color)
        n = len(e["title"]) + len(e["description"]) + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", []))
        if len(chunks[-1]) == 10 or size + n > 5500:
            chunks.append([])
            size = 0
        chunks[-1].append(e)
        size += n
    for i, embeds in enumerate(chunks):
        if i:
            time.sleep(1)  # webhooks allow ~5 requests / 2 s
        body = {"content": f"**{title}**" + (f" · {len(embeds)}" if len(embeds) > 1 else ""), "embeds": embeds,
                "allowed_mentions": {"parse": []}}  # a mint called "@everyone" must not ping the server
        post(url, json.dumps(body).encode(), {})


def webhook(db, event, keys):
    """POST {"event", "mints"} to every WEBHOOK_URLS entry (signed with WEBHOOK_SECRET when set);
    Discord webhook URLs get Discord embeds instead."""
    urls = [u.strip() for u in os.environ.get("WEBHOOK_URLS", "").split(",") if u.strip()]
    if not urls:
        return
    mints = export(db, f"key IN ({','.join('?' * len(keys))})", keys, "start IS NULL, start", len(keys))
    body = json.dumps({"event": event, "mints": mints}).encode()
    headers = {}
    if os.environ.get("WEBHOOK_SECRET"):
        headers["X-Signature"] = "sha256=" + hmac.new(os.environ["WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
    for u in urls:
        if DISCORD.match(u):
            discord(u, event, mints)
        else:
            post(u, body, headers)


def feed(db, query):
    """JSON Feed 1.1 (jsonfeed.org) of upcoming, enriched mints, newest first. ?chain=solana&limit=50"""
    q = urllib.parse.parse_qs(query)
    where, args = future_or_tba()
    where += " AND enriched=1"
    if q.get("chain"):
        where, args = where + " AND chain=?", (*args, chain_of(q["chain"][0]))
    mints = export(db, where, args, limit=max(1, min(int((q.get("limit") or ["200"])[0]), 500)))
    return {"version": "https://jsonfeed.org/version/1.1", "title": "Upcoming NFT mints",
            "home_page_url": "https://github.com/Chikh124/nftscrapper",
            "items": [{"id": m["id"], "url": m["links"].get("source"), "title": m["name"], "date_published": m["first_seen"],
                       "content_text": f'{m["chain"] or "?"} · {m["start"] or "date TBA"} · on {len(m["sources"])} calendars',
                       "_mint": m} for m in mints]}


class FeedHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path, _, query = self.path.partition("?")
        token = os.environ.get("FEED_TOKEN")
        given = urllib.parse.parse_qs(query).get("token", [""])[0] or \
            self.headers.get("Authorization", "").removeprefix("Bearer ")
        if path != "/feed.json":
            return self.send_error(404)
        if token and not hmac.compare_digest(given, token):
            return self.send_error(401)
        db = connect()
        try:
            body = json.dumps(feed(db, query)).encode()
        except ValueError:
            return self.send_error(400)
        finally:
            db.close()
        self.send_response(200)
        self.send_header("Content-Type", "application/feed+json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def serve_feed():
    """GET /feed.json on FEED_PORT (off when unset)."""
    if os.environ.get("FEED_PORT"):
        addr = (os.environ.get("FEED_HOST", "127.0.0.1"), int(os.environ["FEED_PORT"]))
        threading.Thread(target=ThreadingHTTPServer(addr, FeedHandler).serve_forever, daemon=True).start()
        log.info("feed on http://%s:%d/feed.json", *addr)


def admin(db, text):
    """Health alerts go to ADMIN_CHAT_ID, or to everyone if it isn't set."""
    ids = [int(os.environ["ADMIN_CHAT_ID"])] if os.environ.get("ADMIN_CHAT_ID") else [s[0] for s in subs(db)]
    for cid in ids:
        send(db, cid, text)


def flush(db):
    """Outbox: announce queued new mints, then mark them. A crash before the UPDATE re-sends, never loses."""
    keys = [k for (k,) in db.execute("SELECT key FROM mints WHERE notified=0 AND enriched=1")]
    notify(db, keys, "🆕 New mint", "new", loud_only=True)
    db.executemany("UPDATE mints SET notified=1 WHERE key=?", [(k,) for k in keys])
    db.commit()


def remind(db):
    """🔔 watches: 1h and 15m before a timed mint; 09:00 local on the day of a date-only mint."""
    now, local = utcnow(), datetime.now(TZ)
    for cid, k, sent, start, data, srcs in db.execute(
            "SELECT w.chat_id, w.key, w.sent, m.start, m.data, m.sources FROM watch w JOIN mints m ON m.key=w.key "
            "WHERE m.start IS NOT NULL").fetchall():
        st = ts(start)
        if dayonly(start):
            level = 2 if local.date() == st.date() and local.hour >= 9 else 0
            over = local.date() > st.date()
            label = "today"
        else:
            mins = (st - now).total_seconds() / 60
            level = 2 if mins <= 15 else 1 if mins <= 60 else 0
            over = mins < -30
            label = f"in {max(int(mins), 0)} min"
        if over:
            db.execute("DELETE FROM watch WHERE chat_id=? AND key=?", (cid, k))
        elif level > sent:
            send(db, cid, fmt(json.loads(data), srcs.split(","), tag=f"⏰ Mint {label}"))
            db.execute("UPDATE watch SET sent=? WHERE chat_id=? AND key=?", (level, cid, k))
    db.commit()


def top(db, sub, hours=48, n=10):
    w, a = future_or_tba()
    horizon = (utcnow() + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M")
    rows = [r for r in load(db, f"{w} AND (start IS NULL OR start <= ?)", (*a, horizon)) if wants(sub, r)]
    return sorted(rows, key=lambda r: -score(r[1], len(r[2])))[:n]


def digest(db):
    """Once a day after 09:00 local: top mints for the next 48h by hype score."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    if datetime.now(TZ).hour < 9 or db.execute("SELECT v FROM kv WHERE k='digest'").fetchone() == (today,):
        return
    db.execute("INSERT OR REPLACE INTO kv VALUES('digest', ?)", (today,))
    db.commit()
    for sub in subs(db):
        rows = top(db, sub)
        if rows:
            send_cards(db, sub[0], rows, "", header=f"<b>Daily digest, {datetime.now(TZ):%d %b}</b>\n"
                                                     "Top mints of the next 48 hours, ranked by calendars and followers")


# ---------- bot commands ----------

HELP = (f"New NFT mints from {len(SOURCES)} calendars, with chain, date, price, supply and X followers. "
        "Each calendar is checked every 15 minutes to 2 hours.\n\n"
        "/upcoming · next mints\n/today, /week · dated mints in that window\n"
        "/hot · ranked by calendars listing it and X followers\n/search name · find a mint\n"
        "/chains solana base · only these chains, /chains all to reset\n"
        "/quality on · skip mints with no socials, under 500 followers or an X account younger than 30 days\n"
        "/quiet on · only the daily digest, 🔥 alerts and reminders\n"
        "/status · source health\n/stop · unsubscribe\n\n"
        "Tap 🔔 under a mint for a reminder before it starts")


def sub_of(db, cid):
    return db.execute("SELECT chat_id, chains, quality, quiet FROM subs WHERE chat_id=?", (cid,)).fetchone() \
        or (cid, None, 0, 0)


def listing(db, cid, rows, empty="Nothing found"):
    rows = [r for r in rows if wants(sub_of(db, cid), r)][:10]
    if rows:
        send_cards(db, cid, rows, "")
    else:
        send(db, cid, empty)


def status_text(db):
    out = []
    for s in SOURCES:
        r = db.execute("SELECT at, items, new, error FROM runs WHERE source=? ORDER BY at DESC LIMIT 1",
                       (s.NAME,)).fetchone()
        if not r:
            out.append(f"• {s.NAME}: not run yet")
            continue
        ago = int((time.time() - r[0]) / 60)
        out.append(f"• {s.NAME}: {'❌ ' + r[3][:80] if r[3] else f'✅ {r[1]} items, {r[2]} new'} ({ago} min ago)")
    total = db.execute("SELECT COUNT(*) FROM mints").fetchone()[0]
    return f"<b>Sources</b>\n{html.escape(chr(10).join(out))}\n\nTracked mints: {total}"


def handle(db, msg):
    cid = msg["chat"]["id"]
    cmd, _, arg = (msg.get("text") or "").strip().partition(" ")
    cmd, arg = cmd.split("@")[0].lower(), arg.strip()
    w, a = future_or_tba()
    if cmd == "/start":
        db.execute("INSERT OR IGNORE INTO subs(chat_id) VALUES(?)", (cid,))
        db.commit()
        send(db, cid, "Subscribed\n\n" + HELP)
    elif cmd == "/stop":
        db.execute("DELETE FROM subs WHERE chat_id=?", (cid,))
        db.commit()
        send(db, cid, "Unsubscribed · /start to subscribe again")
    elif cmd == "/upcoming":
        listing(db, cid, load(db, w, a), "Nothing tracked yet, the first poll takes a few minutes")
    elif cmd in ("/today", "/week"):
        end = datetime.now(TZ).replace(hour=0, minute=0, second=0) + timedelta(days=1 if cmd == "/today" else 7)
        listing(db, cid, load(db, f"start IS NOT NULL AND {w} AND start < ?",
                              (*a, end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M"))),
                "No dated mints in this window")
    elif cmd == "/hot":
        rows = sorted(load(db, w, a), key=lambda r: -score(r[1], len(r[2])))
        listing(db, cid, rows)
    elif cmd == "/search":
        listing(db, cid, load(db, "name LIKE ?", (f"%{arg}%",), order="first_seen DESC") if arg else [],
                "Usage: /search name" if not arg else "Nothing found")
    elif cmd == "/chains":
        if arg:
            chains = None if arg.lower() == "all" else ",".join(chain_of(c) for c in re.split(r"[\s,]+", arg) if c)
            db.execute("INSERT OR IGNORE INTO subs(chat_id) VALUES(?)", (cid,))
            db.execute("UPDATE subs SET chains=? WHERE chat_id=?", (chains, cid))
            db.commit()
        have = [c for (c,) in db.execute("SELECT DISTINCT chain FROM mints WHERE chain IS NOT NULL ORDER BY 1")]
        send(db, cid, f"Chains: <b>{html.escape(sub_of(db, cid)[1] or 'all')}</b>\n"
                      f"Known: {html.escape(', '.join(have))}\nSet: /chains solana base · reset: /chains all")
    elif cmd in ("/quality", "/quiet"):
        if arg in ("on", "off"):
            db.execute("INSERT OR IGNORE INTO subs(chat_id) VALUES(?)", (cid,))
            db.execute(f"UPDATE subs SET {cmd[1:]}=? WHERE chat_id=?", (int(arg == "on"), cid))
            db.commit()
        on = sub_of(db, cid)[2 if cmd == "/quality" else 3]
        send(db, cid, f"{cmd[1:].title()} mode: <b>{'on' if on else 'off'}</b> · {cmd} on|off")
    elif cmd == "/status":
        send(db, cid, status_text(db))
    elif cmd.startswith("/"):
        send(db, cid, HELP)


def callback(db, cq):
    cid, data = cq["message"]["chat"]["id"], cq.get("data", "")
    text = "?"
    if data.startswith("r:"):
        row = db.execute("SELECT key, name, start FROM mints WHERE rowid=?", (int(data[2:]),)).fetchone()
        if row:
            db.execute("INSERT OR IGNORE INTO watch(chat_id, key) VALUES(?, ?)", (cid, row[0]))
            db.commit()
            text = f"🔔 {row[1]}: " + ("morning reminder on the day" if dayonly(row[2]) else "reminder 1h and 15m before")
    try:
        tg("answerCallbackQuery", callback_query_id=cq["id"], text=text)
    except Exception as ex:
        log.warning("answerCallbackQuery failed: %s", ex)


def poll_bot(db, timeout=30):
    """Long-poll Telegram; doubles as the scheduler's sleep."""
    offset = int((db.execute("SELECT v FROM kv WHERE k='offset'").fetchone() or [0])[0])
    try:
        updates = tg("getUpdates", offset=offset, timeout=timeout, allowed_updates='["message","callback_query"]')
    except Exception as ex:
        log.warning("getUpdates failed: %s", ex)
        time.sleep(10)
        return
    for u in updates:
        db.execute("INSERT OR REPLACE INTO kv VALUES('offset', ?)", (str(u["update_id"] + 1),))
        db.commit()
        try:
            if "message" in u:
                handle(db, u["message"])
            elif "callback_query" in u:
                callback(db, u["callback_query"])
        except Exception:
            log.exception("handler failed")


# ---------- scheduler ----------

def run_source(db, s):
    """Fetch + parse + store one source. Returns (new_count, moved, hot) or raises."""
    seed = db.execute("SELECT 1 FROM runs WHERE source=? AND error IS NULL", (s.NAME,)).fetchone() is None
    try:
        if not allowed(s.URL):
            raise RuntimeError("disallowed by robots.txt")
        raw = s.fetch(http) if hasattr(s, "fetch") else http(s.URL)  # fetch(): sources needing >1 request
        items = [m for m in s.parse(raw) if m.get("name") and m.get("url")]
        # first run only seeds the DB, otherwise we'd dump the whole backlog
        new, moved, hot = ingest(db, s.NAME, items, seed=seed)
        db.execute("INSERT INTO runs VALUES(?,?,?,?,NULL)", (s.NAME, time.time(), len(items), new))
        db.commit()
        log.info("%s: %d items, %d new, %d moved, %d hot", s.NAME, len(items), new, len(moved), len(hot))
        return new, moved, hot
    except Exception as ex:
        db.execute("INSERT INTO runs VALUES(?,?,0,0,?)", (s.NAME, time.time(), f"{type(ex).__name__}: {ex}"))
        db.commit()
        log.warning("%s failed: %s", s.NAME, ex)
        raise


def next_due(db, s):
    r = db.execute("SELECT MAX(at) FROM runs WHERE source=?", (s.NAME,)).fetchone()[0]
    return (r or 0) + s.INTERVAL * random.uniform(0.8, 1.2)  # +-20% jitter


def health(db, s):
    """Alert once when a source fails 3 runs in a row, or goes from items to 0 items twice (parser broke)."""
    last = db.execute("SELECT items, error FROM runs WHERE source=? ORDER BY at DESC LIMIT 4", (s.NAME,)).fetchall()
    if len(last) >= 3 and all(e for _, e in last[:3]) and (len(last) == 3 or not last[3][1]):
        admin(db, f"⚠️ {html.escape(s.NAME)} failed 3 runs in a row: {html.escape(last[0][1][:200])}")
    elif len(last) >= 3 and all(i == 0 and not e for i, e in last[:2]) and last[2][0]:
        admin(db, f"⚠️ {html.escape(s.NAME)} returned 0 items twice after {last[2][0]}, its layout probably changed")


def tick(db, due):
    for s in SOURCES:
        if time.time() < due[s.NAME]:
            continue
        try:
            _, moved, hot = run_source(db, s)
            notify(db, moved, "🔁 Date changed", "date_changed", loud_only=True)
            notify(db, hot, f"🔥 Now on {HOT} calendars", "hot")
        except Exception:
            pass  # logged + recorded in runs; health() decides whether to alert
        health(db, s)
        due[s.NAME] = next_due(db, s)
    enrich(db)
    flush(db)
    refresh_twitter(db)
    remind(db)
    digest(db)


def load_env(path=".env"):
    if os.path.exists(path):
        for line in open(path):
            k, _, v = line.strip().partition("=")
            if k and not k.startswith("#"):
                os.environ.setdefault(k, v)


def main():
    global TZ
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_env()
    TZ = ZoneInfo(os.environ.get("BOT_TZ", "Europe/Kyiv"))
    db = connect()
    if sys.argv[1:] == ["once"]:
        for s in SOURCES:
            try:
                print(f"{s.NAME}: {run_source(db, s)[0]} new")
            except Exception as ex:
                print(f"{s.NAME}: ERROR {ex}")
        return
    serve_feed()
    due = {s.NAME: next_due(db, s) for s in SOURCES}
    log.info("started; %d sources", len(SOURCES))
    while True:
        tick(db, due)
        poll_bot(db)
