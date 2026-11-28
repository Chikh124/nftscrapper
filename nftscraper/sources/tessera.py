"""Tessera mint calendar (tesserapp.org/calendar): next 7 days, heavy on Robinhood Chain. Server-rendered (RSC)
list; anonymous view has name + chain + day only (exact times/links need sign-in). Row keys tell the origin:
"tessera:<x handle>:<UTC time>", "os:<opensea slug>", "cal:<alphabot id>"."""
import json
import re
from datetime import date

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
            "chain": CHAINS.get(texts[1].lower(), texts[1]) if len(texts) > 1 else None,
            "start": f"{hhmm[:10]}T{t}:00Z" if t else f"{cur.isoformat()}T00:00:00Z",  # day-only: midnight UTC
            "price": None,
            "supply": None,
            "url": f"https://opensea.io/collection/{rest}" if src == "os" else URL,
            "twitter": f"https://x.com/{handle}" if src == "tessera" else None,
            "website": None,
        })
    return out
