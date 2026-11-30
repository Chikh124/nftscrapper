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


def merge(a, b):  # deep merge: the page streams the same collection in several partial query results
    if isinstance(a, dict) and isinstance(b, dict):
        return {**a, **{k: merge(a.get(k), v) for k, v in b.items()}}
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [merge(x, y) for x, y in zip(a, b)]
    return a if b is None else b


def detail(http, m):
    """Collection page (same SSR stream): socials, chain, exact stage times, public price, max supply."""
    c = {}
    for x in re.finditer(r'\.next\(("(?:[^"\\]|\\.)*")\)', http(f'https://opensea.io/collection/{m["id"]}/overview')):
        c = merge(c, (json.loads(json.loads(x.group(1))).get("value", {}).get("data") or {}).get("collectionBySlug") or {})
    d = c.get("drop") or {}
    stages = sorted((s for s in d.get("stages") or [] if s.get("startTime")), key=lambda s: s["startTime"])
    pub = next((s for s in stages if (s.get("stageType") or "").upper() == "PUBLIC_SALE"), stages[-1] if stages else {})
    p = ((pub.get("price") or {}).get("token")) or {}
    u = None if p.get("unit") is None else float(p["unit"])
    sup = (d.get("erc721") or {}).get("maxSupply") or ((d.get("erc1155") or {}).get("tokenSupply") or {}).get("maxSupply")
    out = {
        "chain": (c.get("chain") or {}).get("identifier"),
        "start": stages[0]["startTime"][:19] + "Z" if stages else None,
        "price": None if u is None else "Free" if not u else f"{u:.8f}".rstrip("0").rstrip(".") + f' {p.get("symbol", "")}'.rstrip(),
        "supply": sup if isinstance(sup, int) and sup < 10 ** 9 else None,  # open editions report ~2^64
        "twitter": f'https://x.com/{c["twitterUsername"]}' if c.get("twitterUsername") else None,
        "website": c.get("externalUrl") or None,
        "discord": c.get("discordUrl") or None,
    }
    return {k: v for k, v in out.items() if v}
