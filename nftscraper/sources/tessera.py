"""Tessera mint calendar (tesserapp.org/calendar): next 7 days, heavy on Robinhood Chain. Server-rendered (RSC)
list; anonymous view has name + chain + day only (exact times/links need sign-in). Row keys tell the origin:
"tessera:<x handle>:<UTC time>", "os:<opensea slug>", "cal:<alphabot id>"."""
import json
import re
import urllib.parse
from datetime import date, datetime, timezone

from . import alphabot, opensea

NAME = "Tessera"
URL = "https://tesserapp.org/calendar"
INTERVAL = 30 * 60
CHAINS = {"rh": "Robinhood", "robinhood": "Robinhood", "eth": "Ethereum", "ethereum": "Ethereum", "sol": "Solana",
          "solana": "Solana", "base": "Base", "btc": "Bitcoin", "bitcoin": "Bitcoin", "ape": "ApeChain", "abs": "Abstract"}
MON = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
WD = "Mon Tue Wed Thu Fri Sat Sun".split()


def day(label, near):
    """'Sat, Nov 28' -> date; the weekday picks the year (around the fetch year)."""
    wd, mon, d = re.match(r"(\w{3}), (\w{3}) (\d+)", label).groups()
    for y in (near, near + 1, near - 1):
        try:
            dt = date(y, MON[mon], int(d))
        except ValueError:
            continue
        if WD[dt.weekday()] == wd:
            return dt
    return None


def chain(label):
    """Last row on the page can pick up footer text ("Sign in to see exact UTC mint times...") as its chain."""
    return CHAINS.get(label.lower()) or (label if re.fullmatch(r"[A-Za-z][\w .-]{0,19}", label) else None)


def parse(text):
    rsc = "".join(json.loads(f'"{c}"') for c in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', text, re.S))
    near = int((re.search(r'"(20\d\d)-\d\d-\d\dT', rsc) or re.search(r"© (20\d\d)", text)).group(1))
    out, cur = [], None
    for m in re.finditer(r'"children":\["(\w{3}, \w{3} \d{1,2})"," · ",\d+\]|\["\$","li","([^"]+)",\{', rsc):
        if m.group(1):
            cur = day(m.group(1), near)
            continue
        key = m.group(2)
        texts = re.findall(r'"children":"([^"]*)"', rsc[m.end():m.end() + 1500].split('["$","li"', 1)[0])
        if not texts or not cur or ":" not in key:
            continue
        src, _, rest = key.partition(":")
        handle, _, hhmm = rest.partition(":")
        t = hhmm[11:16] if src == "tessera" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", hhmm) else None
        out.append({
            "id": key,
            "name": texts[0],
            "chain": chain(texts[1]) if len(texts) > 1 else None,
            "start": f"{hhmm[:10]}T{t}:00Z" if t else f"{cur.isoformat()}T00:00:00Z",  # day-only: midnight UTC
            "price": None,
            "supply": None,
            "url": f"https://opensea.io/collection/{rest}" if src == "os" else URL,
            "twitter": f"https://x.com/{handle}" if src == "tessera" else None,
            "website": None,
        })
    return out


def price(p, chain):
    try:
        v = float(p)
    except (TypeError, ValueError):  # already "Free" / "0.0003 ETH" (or missing)
        return p or None
    return "Free" if v == 0 else f"{v:.8f}".rstrip("0").rstrip(".") + (" SOL" if chain == "Solana" else " ETH")


def detail(http, m):
    """os:<slug> -> OpenSea collection page; cal:<id> -> Alphabot's public search by name; tessera:<x>:<time> ->
    /daily-mints (public, but lists only today's mints with price/supply/links)."""
    src, _, rest = m["id"].partition(":")
    if src == "os":
        return opensea.detail(http, {"id": rest})
    if src == "cal":
        url = alphabot.API.replace("search=&", f'search={urllib.parse.quote(m["name"])}&').format(0)
        rows = [d for d in json.loads(http(url)) if d.get("_id") == rest]
        if not rows:
            return {}
        r = alphabot.parse(json.dumps(rows))[0]
        if not rows[0].get("hasTime"):
            r["start"] = None  # date-only on Alphabot too; keep ours
        return {k: r[k] for k in ("chain", "start", "price", "supply", "twitter", "website", "discord") if r.get(k)}
    if (m.get("start") or "")[:10] != datetime.now(timezone.utc).strftime("%Y-%m-%d"):
        return {}
    text = http(URL.replace("/calendar", "/daily-mints"))
    rsc = "".join(json.loads(f'"{c}"') for c in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', text, re.S))
    i = rsc.find('{"id":%s,"title"' % json.dumps(m["id"]))
    if i < 0:
        return {}
    d = json.JSONDecoder().raw_decode(rsc, i)[0]
    ev = d.get("ev") or {}
    out = {
        "start": (ev.get("startsAt") or "")[:19] + "Z" if ev.get("startsAt") else None,
        "price": price(d.get("price"), d.get("chain")),
        "supply": d.get("supply") if isinstance(d.get("supply"), int) else None,
        "twitter": ev.get("twitterUrl"),
        "website": ev.get("websiteUrl"),
        "discord": ev.get("discordUrl"),
    }
    return {k: v for k, v in out.items() if v}
