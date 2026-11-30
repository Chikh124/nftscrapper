"""Record a HAR per calendar page so REA can tell us which XHR/JSON endpoints carry the data.
Usage: python scripts/capture_har.py OUTDIR"""
import sys, asyncio
from pathlib import Path
from playwright.async_api import async_playwright

SITES = {
    "nftcalendar": "https://nftcalendar.io/",
    "cmc": "https://coinmarketcap.com/nft/upcoming/",
    "syndiclabs": "https://syndiclabs.com/calendar",
    "nftsolana": "https://nftsolana.io/",
    "nftdroops": "https://nftdroops.com/",
    "opensea": "https://opensea.io/drops",
    "magiceden": "https://magiceden.io/launchpad",
    "launchmynft": "https://launchmynft.io/",
    "raritytools": "https://rarity.tools/upcoming",
    "nftgo": "https://nftgo.io/nft-drops",
    "mintyscore": "https://mintyscore.com/",
    "alphabot": "https://www.alphabot.app/",
}

async def grab(browser, name, url, out):
    ctx = await browser.new_context(record_har_path=str(out / f"{name}.har"), record_har_content="embed")
    page = await ctx.new_page()
    try:
        r = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(8000)
        print(name, r.status if r else None, (await page.title())[:60])
    except Exception as e:
        print(name, "ERR", str(e)[:100])
    await ctx.close()

async def main(out):
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch()
        await asyncio.gather(*(grab(b, n, u, out) for n, u in SITES.items()))
        await b.close()

asyncio.run(main(Path(sys.argv[1])))
