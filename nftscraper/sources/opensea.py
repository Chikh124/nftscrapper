"""OpenSea drops. SSR page streams Apollo results as JSON strings in `$R[n].next("...")` (TanStack Router)."""
import json
import re
from datetime import datetime, timezone

NAME = "OpenSea Drops"
URL = "https://opensea.io/drops"
INTERVAL = 15 * 60


def parse(text):
    now = datetime.now(timezone.utc).isoformat()[:19]
    out, seen = [], set()
    for m in re.finditer(r'\.next\(("(?:[^"\\]|\\.)*")\)', text):
        data = json.loads(json.loads(m.group(1))).get("value", {}).get("data") or {}
        for it in (data.get("dropCalendar") or {}).get("items", []):
            c = it.get("collection") or {}
            d = c.get("drop") or it  # featured: collection.drop; upcoming: the item is the Drop
            stages = d.get("stages") or []
            ends = [s["endTime"][:19] for s in stages if s.get("endTime")]
            if not c.get("slug") or c["slug"] in seen or d.get("mintStatus") == "MINTED_OUT" or (ends and max(ends) < now):
                continue
            seen.add(c["slug"])
            p = ((d.get("activeDropStage") or (stages[0] if stages else {})).get("price") or {}).get("token")
            sup = (d.get("erc721") or {}).get("maxSupply") or ((d.get("erc1155") or {}).get("tokenSupply") or {}).get("maxSupply")
            chain = ((it.get("identifier") or {}).get("chain") or (c.get("previewItems") or [{}])[0].get("chain") or {}).get("identifier")
            start = stages[0].get("startTime") if stages else None
            out.append({
                "id": c["slug"],
                "name": c["name"],
                "chain": chain,
                "start": start[:19] + "Z" if start else None,
                "price": f'{p["unit"]} {p["symbol"]}' if p else None,
                "supply": sup,
                "url": f'https://opensea.io/collection/{c["slug"]}',
                "twitter": None,
                "website": None,
            })
    return out
