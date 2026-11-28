"""LaunchMyNFT featured collections from Next.js __NEXT_DATA__ (self-serve Solana launchpad; no public upcoming list)."""
import json
import re
from datetime import datetime, timezone

NAME = "LaunchMyNFT"
URL = "https://launchmynft.io/"
INTERVAL = 30 * 60


def parse(text):
    data = json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', text, re.S).group(1))
    out = []
    for c in data["props"]["pageProps"]["featuredCollections"]:
        if c.get("soldOut"):
            continue
        ts = c.get("startTime") or c.get("launchDate")  # always null in practice
        out.append({
            "id": c["id"],
            "name": c["collectionName"],
            "chain": c.get("type"),
            "start": datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(ts, (int, float)) else None,
            "price": f'{c["cost"]} {"SOL" if c.get("type") == "Solana" else ""}'.strip() if c.get("cost") is not None else None,
            "supply": c.get("maxSupply"),
            "url": f'https://launchmynft.io/mint/{c["customOverride"]}' if c.get("customOverride") else f'https://launchmynft.io/sol/{c["globalCount"]}',
            "twitter": f'https://twitter.com/{c["twitter"]}' if c.get("twitter") else None,
            "website": None,
            "discord": (c["discord"] if "/" in c["discord"] else f'https://discord.gg/{c["discord"]}') if c.get("discord") else None,
        })
    return out
