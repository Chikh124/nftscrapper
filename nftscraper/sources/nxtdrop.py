"""NXT Drop calendar (nxtdrop.app/NFTCalendar). Base44 app; public entity API found in the page's HAR.
Server-side filter on mint_date keeps each call ~5 KB instead of 3 MB."""
import json
import re
import urllib.parse
from datetime import datetime, timedelta, timezone

NAME = "NXT Drop"
URL = "https://nxtdrop.app/NFTCalendar"
INTERVAL = 20 * 60
API = "https://base44.app/api/apps/68f709c9799e337bd3376161/entities/"
QUERIES = {  # same filters the site's own calendar uses
    "ExternalProject": {"is_blacklisted": False, "is_ready_for_display": True, "oep_status": "optimized",
                        "is_active": True, "quarantined": False},
    "Project": {"status": {"$in": ["approved", "verified"]}, "is_published": True},
}
FIELDS = ("id,slug,name,chain,blockchain,mint_date,stats_floor_price,floor_price,private_mint_price,supply,"
          "stats_supply,twitter_url,twitter,website_url,website,discord_url,discord,mint_date_override")


def fetch(http):
    since = (datetime.now(timezone.utc) - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M")
    out = {}
    for ent, q in QUERIES.items():
        qs = urllib.parse.urlencode({"q": json.dumps({**q, "mint_date": {"$gte": since}}), "limit": 1000, "fields": FIELDS})
        out[ent] = json.loads(http(API + ent + "?" + qs))
    return json.dumps(out)


def iso(s):
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def num(v):
    return int(v) if isinstance(v, (int, float)) and v else None


def parse(text):
    data, out = json.loads(text), []
    for ent, rows in data.items():
        for d in sorted(rows, key=lambda d: d["id"], reverse=True):  # ids grow with time: newest listing wins on dupes
            ep = ent == "ExternalProject"
            slug = re.sub(r"-\d{10,}$", "", d.get("slug") or "")  # external slugs carry a ms timestamp
            price = d.get("private_mint_price") if not ep else None
            out.append({
                "id": d["id"],
                "name": d["name"],
                "chain": (d.get("chain") or d.get("blockchain") or "").capitalize() or None,
                "start": iso(d.get("mint_date_override") or d.get("mint_date")),
                "price": str(price) if price not in (None, "") else None,
                "supply": num(d.get("stats_supply") if ep else d.get("supply")),
                "url": f"https://nxtdrop.app/{'ep' if ep else 'p'}/{slug}-{d['id']}",
                "twitter": d.get("twitter_url" if ep else "twitter") or None,
                "website": d.get("website_url" if ep else "website") or None,
                "discord": d.get("discord_url" if ep else "discord") or None,
            })
    return out
