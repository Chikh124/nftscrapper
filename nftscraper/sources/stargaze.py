"""Stargaze launchpad (stargaze.zone/launchpad, now on Cosmos Hub, priced in ATOM). Public JSON the page calls.
Curated, low volume (~1-2 launches/month) but with exact per-stage times. Keeps collections with a stage
that is still ACTIVE or UPCOMING (status is computed by their API at fetch time)."""
import json
from datetime import datetime, timezone

NAME = "Stargaze"
URL = "https://launchpad-api.cosmos.stargaze-apis.com/api/v1/minters?limit=60&filterBy=upcoming&category=launchpad&offset=0"
INTERVAL = 2 * 60 * 60


def parse(text):
    out = []
    for c in json.loads(text)["collections"]:
        m = c.get("minter") or {}
        stages = [s for s in m.get("mintStages") or [] if s.get("status") in ("ACTIVE", "UPCOMING")]
        if not stages:
            continue
        s = min(stages, key=lambda s: int(s["startTime"]))
        sp = s.get("salePrice") or {}
        amt = int(sp["amount"]) / 10 ** sp.get("exponent", 6) if sp.get("amount") else 0
        out.append({
            "id": c["contractAddress"],
            "name": c["name"],
            "chain": "Cosmos",
            "start": datetime.fromtimestamp(int(s["startTime"]) / 1e9, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "price": f'{amt:g} {sp.get("symbol", "")}'.strip() if amt else "Free",
            "supply": m.get("numTokens"),
            "url": f'https://stargaze.zone/l/{c["contractAddress"]}',
            "twitter": None,
            "website": None,
        })
    return out
