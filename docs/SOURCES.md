# NFT mint sources — research (2026-11-28)

Every site below was probed directly (plain HTTP with a browser User-Agent, plus a real
browser for the Cloudflare-protected ones). Status is as of 2026-11-28.

**Key finding:** most of the classic "NFT calendar" sites are dead, stale or behind
bot challenges in late 2026. The reliable, fresh signal now comes from the
**marketplaces/launchpads that host the mints** (OpenSea Drops, Magic Eden Launchpad, …),
which also expose proper APIs. Calendars are a secondary layer.

## Tier 1 — official/public APIs (build first)

| Source | Chains | Access | Endpoint | Notes |
|---|---|---|---|---|
| **OpenSea Drops** | ETH, Base, Polygon, Arbitrum, Abstract, ApeChain, … | Free API key (`X-API-KEY`) | `GET https://api.opensea.io/api/v2/drops?type=upcoming` (also `featured`, `recently_minted`; `chains`, `limit`, `cursor`) | Curated, high-quality. Returns 401 without key. Web page `opensea.io/drops` loads fine but use the API. |
| **Magic Eden Launchpad** | Solana (+ some Abstract, etc.) | Public, no key | `GET https://api-mainnet.magiceden.dev/v2/launchpad/collections?offset=0&limit=200` | JSON with `symbol`, `name`, `price`, `size`, `launchDatetime`, `chainId`, `contractAddress`. Newest launch seen: 2026-02-20 → volume is low; poll infrequently. Website `magiceden.io` is behind Cloudflare — API only. BTC ordinals launchpad endpoint returned 503. |
| **objkt.com** | Tezos | Public GraphQL | `https://data.objkt.com/v3/graphql` (`open_edition`, `open_edition_active`) | Tezos open editions with start/end times. Optional, if client wants Tezos. |
| **Stargaze** | Cosmos | Public GraphQL | `https://graphql.mainnet.stargaze-apis.com/graphql` | Introspection did not answer to a plain POST; needs a closer look. Optional. |

## Tier 2 — HTML/WordPress scraping (allowed, low volume)

| Source | Chains | How | Current state |
|---|---|---|---|
| **CoinMarketCap `/nft/upcoming/`** | multi | Next.js: parse `__NEXT_DATA__` → `props.pageProps.upcomingNFTs.upcomings` | Reachable (200), but list is **empty** right now. Cheap to keep watching. |
| **Syndic Labs calendar** (`syndiclabs.com/calendar`) | ETH | Data is loaded client-side → find the XHR endpoint the page calls | Reachable. Need to capture the JSON endpoint. |
| **LaunchMyNFT** (`launchmynft.io`) | SOL, ETH, Base, Sui, Abstract, … | Next.js `__NEXT_DATA__` / its collections API | Reachable. It is a self-serve launchpad → lots of low-quality launches; needs filtering. |
| **NFT Solana Calendar** (`nftsolana.io`) | SOL | WordPress *The Events Calendar*: `GET /wp-json/tribe/events/v1/events` (JSON) | API works, but **0 upcoming events** — likely abandoned. Keep at a very low interval (daily). |
| **NFTdroops** (`nftdroops.com`) | multi | WordPress HTML (REST API disabled; RSS only has blog posts) | Data looks stale/placeholder (2023 drops in "ended", identical counters). Low priority. |
| **PREMINT** (`premint.xyz`) | ETH/multi | Allowlist platform; mint dates mostly behind sign-in | Useful signal of *pre*-announcement, but needs auth → out of MVP. |

## Tier 3 — blocked or dead (do NOT build in MVP)

| Source | Result | Decision |
|---|---|---|
| **nftcalendar.io** | 403 Cloudflare managed challenge even in a real browser (robots.txt, RSS, wp-json all blocked) | Most-cited calendar, but we will **not** bypass bot protection. Ask them for an API/feed or allowlisted access; otherwise skip. |
| raritysniper.com | DNS does not resolve | Dead. |
| nftmintradar.com | Redirects to an unrelated casino site | Dead / hijacked — never use. |
| nftdropscalendar.com | Cloudflare 525 (origin SSL broken) | Dead. |
| upcomingnft.net, drops.xyz, nftevening.com/nft-drops-calendar | 404 | Dead / removed. |
| scatter.art | Vercel security checkpoint (429) | Blocked; revisit only with permission. |
| superful.xyz | Cloudflare 522 | Down. |
| mintify.com | No response | Down. |
| magiceden.io (website) | Cloudflare challenge | Use the public API instead. |

## Not calendars, but worth discussing with the client

- **X/Twitter & Discord announcements** — where mints are actually announced first. Requires paid API / bots; out of MVP scope unless the client wants it.
- **On-chain detection** (new ERC-721/1155 contracts with a public mint function, e.g. via an RPC/Alchemy webhook) — catches mints at deploy time, not "upcoming"; a possible phase 2.
