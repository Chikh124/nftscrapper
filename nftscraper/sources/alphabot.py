"""Alphabot mint calendar (alphabot.app/projects). Public JSON the page itself calls; found in its HAR.
Vetted projects sorted by mint date; `earliest` filters server-side. Strong Robinhood-chain (RH) coverage."""
import json
import time
from datetime import datetime, timezone

NAME = "Alphabot"
URL = "https://www.alphabot.app/projects"
INTERVAL = 30 * 60
API = ("https://www.alphabot.app/api/projectData/search?sort=mintDate&sortDir=1&pageNum=0&search=&earliest={}"
       "&pageSize=100&includeDescription=false&acceptingOffers=false&acceptingRequests=false&staff=false")
CHAINS = {"ETH": "Ethereum", "RH": "Robinhood", "SOL": "Solana", "BASE": "Base", "BTC": "Bitcoin",
          "APE": "ApeChain", "ABS": "Abstract", "MATIC": "Polygon", "SEI": "Sei", "BERA": "Berachain"}


def fetch(http):
    now = time.time() * 1000
    rows = json.loads(http(API.format(int(now - 12 * 3600e3))))
    # undated "TBA" rows come after dated ones; keep only recently updated ones. Drop 1y+ placeholder dates.
    return json.dumps([d for d in rows if (d.get("mintDate") or 0) < now + 365 * 86400e3
                       and (d.get("mintDate") or (d.get("lastUpdated") or 0) > now - 30 * 86400e3)])


def handle(u):
    return (u or "").rstrip("/").rsplit("/", 1)[-1] or None


def parse(text):
    out = []
    for d in json.loads(text):
        if d.get("denied"):
            continue
        ts, h = d.get("mintDate"), handle(d.get("twitterUrl"))
        price = next((p for p in (d.get("pubPrice"), d.get("wlPrice")) if p not in (None, "", 0, "0")), None)  # 0 = not set
        sym = "SOL" if d.get("blockchain") == "SOL" else "ETH"
        out.append({
            "id": d["_id"],
            "name": d["name"],
            "chain": CHAINS.get(d.get("blockchain"), d.get("blockchain")),
            "start": datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None,
            "price": f"{price} {sym}" if price is not None else None,
            "supply": int(d["supply"]) if str(d.get("supply") or "").strip().isdigit() else None,
            "url": f"https://www.alphabot.app/_/{h}" if h else URL,
            "twitter": d.get("twitterUrl") or None,
            "website": d.get("osUrl") or None,
            "discord": d.get("discordUrl") or None,
        })
    return out
