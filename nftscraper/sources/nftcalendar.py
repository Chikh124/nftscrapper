"""nftcalendar.io. Behind a Cloudflare JS challenge: a real headless Chrome passes it once, then plain HTTP
reuses its cf_clearance cookie + User-Agent until Cloudflare answers 403 again (then Chrome runs again).
Needs Playwright (only to drive Chrome) and Google Chrome/Chromium (CHROME_PATH)."""
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
from datetime import datetime, timezone

NAME = "NFT Calendar"
BASE = "https://nftcalendar.io"
URL = BASE + "/events/"
INTERVAL = 30 * 60
COOKIE_FILE = os.path.join(os.path.dirname(os.environ.get("DB_PATH", "data/mints.db")), "nftcalendar_cookie.json")
CHROME = os.environ.get("CHROME_PATH") or next(
    (p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome"),
                 shutil.which("chromium"), shutil.which("chromium-browser")) if p and os.path.exists(p)), None)


def browser_session():
    """Run Chrome headless, let Cloudflare's check pass, return {"ua", "cookie"}."""
    from playwright.sync_api import sync_playwright  # lazy: only needed on refresh

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Cloudflare rejects the "HeadlessChrome" UA token (overriding it later via CDP is not enough)
    major = re.search(r"(\d+)\.", subprocess.run([CHROME, "--version"], capture_output=True, text=True).stdout).group(1)
    osname = "Macintosh; Intel Mac OS X 10_15_7" if sys.platform == "darwin" else "X11; Linux x86_64"
    ua = f"Mozilla/5.0 ({osname}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    prof = tempfile.mkdtemp()
    proc = subprocess.Popen([CHROME, "--headless=new", f"--user-agent={ua}", f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
                             "--no-first-run", "--no-default-browser-check", "about:blank",
                             *(["--no-sandbox"] if os.getuid() == 0 else []),  # root in Docker
                             *(["--disable-dev-shm-usage"] if sys.platform == "linux" else [])],  # Docker's 64 MB /dev/shm
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with sync_playwright() as p:
            for _ in range(40):  # wait for Chrome's debug port
                try:
                    b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                    break
                except Exception:
                    time.sleep(0.25)
            ctx = b.contexts[0]
            pg = ctx.new_page()
            pg.goto(URL, wait_until="domcontentloaded", timeout=60000)
            for _ in range(45):
                pg.wait_for_timeout(1000)
                try:  # the challenge page reloads itself when it passes
                    if any(c["name"] == "cf_clearance" for c in ctx.cookies(BASE)) and "/event/" in pg.content():
                        break
                except Exception:
                    pass
            else:
                raise RuntimeError("Cloudflare check did not pass in 45 s")
            sess = {"ua": ua,
                    "cookie": "; ".join(f'{c["name"]}={c["value"]}' for c in ctx.cookies(BASE))}
    finally:
        proc.kill()
        shutil.rmtree(prof, ignore_errors=True)
    os.makedirs(os.path.dirname(COOKIE_FILE) or ".", exist_ok=True)
    json.dump(sess, open(COOKIE_FILE, "w"))
    return sess


def get(http, url):
    """GET with the stored Cloudflare session; refresh it via Chrome once on 403."""
    try:
        sess = json.load(open(COOKIE_FILE))
    except (OSError, ValueError):
        sess = browser_session()
    try:
        return http(url, headers={"User-Agent": sess["ua"], "Cookie": sess["cookie"]})
    except urllib.error.HTTPError as ex:
        if ex.code != 403:
            raise
        sess = browser_session()  # clearance expired
        return http(url, headers={"User-Agent": sess["ua"], "Cookie": sess["cookie"]})


def fetch(http):
    pages = {"": get(http, URL)}
    # /events/ caps at 20 items; per-chain pages (/b/<chain>/) list the rest and tell us the chain
    for slug, label in re.findall(r'href="/b/([^/"]+)/">.*?<span[^>]*>\s*([^<]+?)\s*</span>', pages[""], re.S):
        time.sleep(2)
        pages[label] = get(http, f"{BASE}/b/{slug}/")
    return json.dumps(pages)


def detail(http, m):
    d = parse_detail(get(http, m["url"]))
    for k, v in d.items():
        if isinstance(v, str) and v.startswith("/out/"):  # "please be careful" interstitial: read the real target
            time.sleep(2)
            d[k] = out_target(get(http, BASE + v)) or BASE + v
    return d


def out_target(page):
    t = re.search(r"You are heading to\s*<span[^>]*>\s*(https?://[^<\s]+)", page)
    return t and html.unescape(t.group(1))


def parse_detail(page):
    """Event page: website/twitter/discord/marketplace buttons, contract, submitter-verified badge."""
    out = {}
    for url, label in re.findall(r'<a href="\s*([^"]+?)\s*"[^>]*content-button[^>]*>(?:(?!</a>).)*?<span[^>]*>([^<]+)</span>',
                                 page, re.S):
        k = {"Website": "website", "Twitter": "twitter", "Discord": "discord", "Marketplace URL": "market"}.get(label.strip())
        if k:
            out[k] = html.unescape(url)
    if c := re.search(r"\$clipboard\('(0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44})'\)", page):
        out["contract"] = c.group(1)
    if "verified by its submitter" in page:
        out["verified"] = True
    return out


CARD = re.compile(r'href="/event/([^/"]+)/">\s*<h2[^>]*>(.*?)</h2>\s*</a>.*?<div class="py-2[^"]*">(.*?)</div>', re.S)


def day(s):
    return datetime.strptime(s.strip(), "%b %d, %Y").replace(tzinfo=timezone.utc)


def parse(text):
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    out = {}
    for chain, page in json.loads(text).items():
        for slug, name, dates in CARD.findall(page):
            parts = re.findall(r"[A-Z][a-z]{2} \d\d, \d{4}", dates)
            if not parts or day(parts[-1]) < today:  # ended
                continue
            m = out.setdefault(slug, {
                "id": slug, "name": html.unescape(re.sub(r"<[^>]+>", "", name)).strip(), "chain": None,
                "start": day(parts[0]).strftime("%Y-%m-%dT%H:%M:%SZ"), "price": None, "supply": None,
                "url": f"{BASE}/event/{slug}/", "twitter": None, "website": None})
            m["chain"] = m["chain"] or chain or None
    return list(out.values())
