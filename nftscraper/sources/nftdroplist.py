"""NFT Drop List upcoming collections (nftdroplist.com). Next.js RSC page; rows are embedded as JSON objects in
the self.__next_f payload (its /api/ is disallowed by robots.txt, the page is not). Low volume (~5 new/week)."""
import json
import re
from datetime import datetime, timezone

NAME = "NFT Drop List"
URL = "https://www.nftdroplist.com/collections?status=upcoming"
INTERVAL = 60 * 60
SYM = {"Solana": "SOL", "Polygon": "POL", "Binance Chain": "BNB", "Cardano": "ADA", "Polkadot": "DOT"}


def parse(text):
    rsc = "".join(json.loads(f'"{c}"') for c in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', text, re.S))
    dec, rows = json.JSONDecoder(), {}
    for m in re.finditer(r'\{"id":"[0-9a-f-]{36}","name"', rsc):
        try:
            d = dec.raw_decode(rsc, m.start())[0]
        except ValueError:
            continue
        if "mint_date" in d and d.get("status") == "approved":
            rows[d["id"]] = d
    out = []
    for d in rows.values():
        start = d.get("mint_date") and datetime.fromisoformat(d["mint_date"]).astimezone(timezone.utc)
        p = d.get("mint_price")
        out.append({
            "id": d["id"],
            "name": d["name"],
            "chain": d.get("blockchain"),
            "start": start.strftime("%Y-%m-%dT%H:%M:%SZ") if start else None,
            "price": None if p is None else ("Free" if p == 0 else f'{p} {SYM.get(d.get("blockchain"), "ETH")}'),
            "supply": d.get("total_supply") if isinstance(d.get("total_supply"), int) else None,
            "url": f'https://www.nftdroplist.com/collections/{d["slug"]}',
            "twitter": d.get("twitter_url") or None,
            "website": d.get("website_url") or None,
            "discord": d.get("discord_url") or None,
        })
    return out
