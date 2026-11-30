# Sources

Checked live on 2026-11-30. Every source below returns mints dated in the future or still minting.

## In use

| Source | Endpoint | Typical items | Notes |
|---|---|---|---|
| nftcalendar.io | `/events/` + `/b/<chain>/` HTML, event pages for details | ~80 | Cloudflare JS challenge. Headless Chrome with a normal User-Agent passes it once, then plain HTTP reuses the `cf_clearance` cookie until a 403. Dates are day-only. Website buttons go through a `/out/<slug>/` warning page, and the real URL is read from it |
| NXT Drop | `base44.app/api/apps/<id>/entities/{ExternalProject,Project}` | ~13 | Found in the page's HAR. A server-side `mint_date >= now - 12h` filter keeps each call around 5 KB. Some projects are listed twice, and the newest listing wins |
| Alphabot | `/api/projectData/search?sort=mintDate` | ~20 | Projects added in the last two weeks, many on Robinhood Chain |
| Tessera | `/calendar` HTML | ~13 | robots.txt disallows `/api/`. Name, chain and day without login. Details come from OpenSea or Alphabot when the row links there |
| NFT Drop List | `/collections?status=upcoming`, embedded JSON | ~6 | Low volume |
| OpenSea Drops | `/drops`, embedded query results | 0 to 5 | Often empty. Details from `/collection/<slug>/overview` |
| LaunchMyNFT | `__NEXT_DATA__.featuredCollections` | ~7 | Collections already minting |
| Highlight | `api.highlight.xyz/collection/discover?sort=recent` | ~50 | Open editions, mostly on Base. Few creators link an X account |
| Stargaze | `launchpad-api.cosmos.stargaze-apis.com/api/v1/minters` | ~4 | Curated Cosmos launches. No socials published anywhere |
| objkt | `data.objkt.com/v3/graphql`, open editions | ~30 | Tezos art. X handle taken from the artist's profile |

## Dropped

| Source | Reason |
|---|---|
| CoinMarketCap upcoming | Newest of 361 entries is from March 2025 |
| Magic Eden launchpad API | Last launch on 2026-02-20 |
| NFTdroops, NFT Solana Calendar, Minty Score | Stale, Minty frozen since 2024-06-14 |
| Syndic Labs | Their server fails to render the calendar |
| kyzzen.io, nftradius.com | Nothing new since October 2026 |
| rarity.tools | Shut down, redirects to X |
| nftgo, DappRadar, CoinGecko | Bot checks on pages without calendar data we need |
| raritysniper, nftdropscalendar, upcomingnft.net, drops.xyz, superful, mintify | Dead, broken TLS or 404 |
| nftmintradar.com | Redirects to an unrelated casino site |
| PREMINT | Mint dates need sign-in |

## Ideas not built

- **X and Discord announcements.** Mints are often announced there first, but reading them needs paid API access or a bot in each server
- **On-chain detection.** New ERC-721/1155 contracts with a public mint function, via an RPC webhook. Catches a mint when the contract deploys, which is usually too late to count as upcoming
