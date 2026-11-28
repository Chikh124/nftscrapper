"""Highlight (highlight.xyz/explore, sort "Recent"): newest collections on a self-serve EVM mint platform
(mostly Base art editions). Public JSON the explore page calls; max limit is 60. Listing has no start time."""
import json

NAME = "Highlight"
URL = "https://api.highlight.xyz/collection/discover?sort=recent&limit=60&offset=0"
INTERVAL = 30 * 60
CHAINS = {1: "Ethereum", 10: "Optimism", 137: "Polygon", 324: "zkSync", 360: "Shape", 2741: "Abstract", 5000: "Mantle",
          7560: "Cyber", 8453: "Base", 33139: "ApeChain", 42161: "Arbitrum", 534352: "Scroll", 543210: "Zero",
          7777777: "Zora"}  # testnets (Sepolia, Base Sepolia) left out on purpose


def parse(text):
    out = []
    for d in json.loads(text)["items"]:
        if d.get("mintStatus") not in ("minting", "upcoming", "scheduled") or d.get("chainId") not in CHAINS:
            continue
        p, sym = d.get("price"), (d.get("currency") or {}).get("symbol", "ETH")
        out.append({
            "id": d["collectionId"],
            "name": d["name"],
            "chain": CHAINS[d["chainId"]],
            "start": None,  # live now; the listing carries no schedule
            "price": None if p in (None, "") else ("Free" if float(p) == 0 else f"{p} {sym}"),
            "supply": None,
            "url": f'https://highlight.xyz/mint/{d["collectionId"]}',
            "twitter": None,
            "website": None,
        })
    return out


def detail(http, m):
    """Collection API (sale start, edition size) + creator profile API (X handle, website)."""
    api = URL.split("/collection/")[0]
    c = json.loads(http(f'{api}/collection/{m["id"]}'))
    sales = sorted((s for s in c.get("sales") or [] if s.get("startAt")), key=lambda s: s["startAt"])
    size = (c.get("edition") or c.get("generative") or c.get("series") or {}).get("size") or (sales[0].get("maxTotal") if sales else None)
    out = {"start": sales[0]["startAt"][:19] + "Z" if sales else None, "supply": size or None}  # 0 = open edition
    addr = (c.get("account") or {}).get("primaryAddress")
    if addr:
        p = json.loads(http(f"{api}/user/{addr}/profile"))
        tw = (p.get("profileLinks") or {}).get("twitter")
        out["twitter"] = tw if not tw or tw.startswith("http") else f'https://x.com/{tw.lstrip("@")}'
        out["website"] = p.get("website")
    return {k: v for k, v in out.items() if v}
