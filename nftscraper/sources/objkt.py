"""objkt.com scheduled open editions (Tezos art). Public Hasura GraphQL used by objkt.com itself.
Only editions whose start_time is still ahead (live ones number in the hundreds)."""
import json
import re
from datetime import datetime, timedelta, timezone

NAME = "objkt"
URL = "https://data.objkt.com/v3/graphql"
INTERVAL = 60 * 60
QUERY = """query($now: timestamptz!, $max: timestamptz!) { open_edition(where: {start_time: {_gt: $now, _lt: $max}}, order_by: {start_time: asc}, limit: 200) {
  start_time price fa_contract fa { name } seller { alias twitter website } token { token_id name } } }"""


def fetch(http):
    now = datetime.now(timezone.utc)
    var = {"now": now.isoformat(), "max": (now + timedelta(days=365)).isoformat()}  # drop year-5555 placeholders
    return http(URL, data=json.dumps({"query": QUERY, "variables": var}).encode(),
                headers={"Content-Type": "application/json"})


def parse(text):
    out = []
    for d in json.loads(text)["data"]["open_edition"]:
        t, s, p = d["token"], d.get("seller") or {}, d.get("price")
        web = s.get("website") or None
        tw = s.get("twitter") or (web if re.match(r"https?://(www\.)?(x|twitter)\.com/", web or "") else None)  # X link put in "website"
        name = t.get("name") or (d.get("fa") or {}).get("name") or f'{d["fa_contract"]}/{t["token_id"]}'
        out.append({
            "id": f'{d["fa_contract"]}/{t["token_id"]}',
            "name": f'{name} by {s["alias"]}' if s.get("alias") else name,
            "chain": "Tezos",
            "start": datetime.fromisoformat(d["start_time"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "price": None if p is None else ("Free" if p == 0 else f"{p / 1e6:g} XTZ"),  # mutez
            "supply": None,  # open edition
            "url": f'https://objkt.com/tokens/{d["fa_contract"]}/{t["token_id"]}',
            "twitter": tw,
            "website": None if web == tw else web,
        })
    return out
