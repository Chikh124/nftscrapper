"""Offline checks: every adapter parses its saved fixture; dedupe/outbox/alerts/bot logic. Run: python -m unittest"""
import hashlib
import hmac
import json
import os
import pathlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from nftscraper import main
from nftscraper.sources import SOURCES

FIX = pathlib.Path(__file__).parent / "fixtures"
KEYS = {"id", "name", "chain", "start", "price", "supply", "url", "twitter", "website"}
EMPTY_OK = {"OpenSea Drops"}  # no upcoming OpenSea drops at fixture time
FROZEN = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)  # fixture date: date-filtering parsers see this as "now"


def fixture(s):
    mod = s.__name__.rsplit(".", 1)[1]
    return next(FIX.glob(f"{mod}.*")).read_text()


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN.astimezone(tz) if tz else FROZEN.replace(tzinfo=None)


class Adapters(unittest.TestCase):
    def test_parse_fixtures(self):
        for s in SOURCES:
            with self.subTest(s.NAME), mock.patch.object(s, "datetime", FrozenDatetime, create=True):
                items = s.parse(fixture(s))
                self.assertTrue(items or s.NAME in EMPTY_OK, "parsed nothing")
                self.assertGreaterEqual(s.INTERVAL, 10 * 60)  # politeness floor
                for m in items:
                    self.assertTrue(KEYS <= set(m) <= KEYS | {"followers", "discord"}, set(m) ^ KEYS)
                    self.assertTrue(m["name"] and m["url"])
                    if m["start"]:
                        self.assertRegex(m["start"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
                self.assertEqual(len({m["id"] for m in items}), len(items), "duplicate ids")


def mint(name, start=None, chain="Ethereum", **kw):
    return {"id": name, "name": name, "chain": chain, "start": start, "price": None,
            "supply": None, "url": "https://x.test", "twitter": None, "website": None, **kw}


class Base(unittest.TestCase):
    def setUp(self):
        self.db = main.connect(":memory:")
        self.sent = []  # (chat_id, text, buttons)
        patches = [mock.patch.object(main, "send", lambda db, cid, text, b=None: self.sent.append((cid, text, b))),
                   mock.patch.object(main, "http", return_value=""),
                   mock.patch.object(main, "allowed", return_value=True),
                   mock.patch.object(main.time, "sleep")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def sub(self, cid=1, **cols):
        self.db.execute("INSERT INTO subs(chat_id) VALUES(?)", (cid,))
        for k, v in cols.items():
            self.db.execute(f"UPDATE subs SET {k}=? WHERE chat_id=?", (v, cid))

    def fake(self, name, items):
        src = mock.Mock(spec=["NAME", "URL", "INTERVAL", "parse"], NAME=name, URL="https://f.test/", INTERVAL=600)
        src.parse.return_value = items
        return src

    def run_tick(self, *srcs):
        with mock.patch.object(main, "SOURCES", list(srcs)), mock.patch.object(main, "digest"):
            main.tick(self.db, {s.NAME: 0 for s in srcs})


class Pipeline(Base):
    def test_dedupe_and_idempotent(self):
        self.assertEqual(main.ingest(self.db, "A", [mint("Cool Cats!"), mint("Other")])[0], 2)
        self.assertEqual(main.ingest(self.db, "B", [mint("cool cats"), mint("Other")]), (0, [], []))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM mints").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT sources FROM mints WHERE key='coolcats'").fetchone()[0], "A,B")

    def test_date_rules(self):
        main.ingest(self.db, "A", [mint("X", "2026-12-01T00:00:00Z")])  # day-only
        self.assertEqual(main.ingest(self.db, "B", [mint("X", "2026-12-01T18:00:00Z")])[1], [])  # precision: no move
        self.assertEqual(main.ingest(self.db, "A", [mint("X", "2026-12-01T00:00:00Z")])[1], [])  # no flip back
        self.assertEqual(main.ingest(self.db, "C", [mint("X", "2026-12-09T10:00:00Z")])[1], [])  # other source: ignored
        self.assertEqual(main.ingest(self.db, "B", [mint("X", "2026-12-02T18:00:00Z")])[1], ["x"])  # owner moved it
        self.assertEqual(self.db.execute("SELECT start FROM mints").fetchone()[0], "2026-12-02T18:00:00Z")

    def test_same_name_twice_in_one_source_does_not_flip_flop(self):
        twice = [mint("Fomo", "2026-12-01T13:00:00Z"), mint("Fomo", "2026-12-01T12:00:00Z")]
        main.ingest(self.db, "A", twice)
        for _ in range(3):
            self.assertEqual(main.ingest(self.db, "A", twice)[1], [])
        self.assertEqual(self.db.execute("SELECT start FROM mints").fetchone()[0], "2026-12-01T13:00:00Z")

    def test_merge_fills_gaps(self):
        main.ingest(self.db, "A", [mint("X")])
        main.ingest(self.db, "B", [mint("X", twitter="https://x.com/x", followers=5000)])
        data = json.loads(self.db.execute("SELECT data FROM mints").fetchone()[0])
        self.assertEqual((data["twitter"], data["followers"], data["url"]), ("https://x.com/x", 5000, "https://x.test"))

    def test_seed_silently_then_notify_once_batched(self):
        self.sub()
        src = self.fake("Fake", [mint("Old")])
        self.run_tick(src)
        self.assertEqual(self.sent, [])
        src.parse.return_value = [mint("Old"), mint("Brand New", "2026-12-24T10:00:00Z"), mint("Also New")]
        self.run_tick(src)
        self.assertEqual(len(self.sent), 1)  # both cards in one message
        self.assertIn("Brand New", self.sent[0][1])
        self.assertIn("Also New", self.sent[0][1])
        self.assertEqual(len(self.sent[0][2]), 1)  # 🔔 button only for the dated one
        self.run_tick(src)
        self.assertEqual(len(self.sent), 1)  # outbox drained, nothing re-sent

    def test_filters_chain_quality_quiet(self):
        self.sub(1, chains="solana")
        self.sub(2, quality=1)
        self.sub(3, quiet=1)
        src = self.fake("Fake", [])
        self.run_tick(src)
        src.parse.return_value = [mint("SolThing", chain="SOL"), mint("EthThing", twitter="https://x.com/e")]
        self.run_tick(src)
        got = {cid: text for cid, text, _ in self.sent}
        self.assertEqual(set(got), {1, 2})
        self.assertIn("SolThing", got[1])
        self.assertNotIn("EthThing", got[1])
        self.assertIn("EthThing", got[2])
        self.assertNotIn("SolThing", got[2])

    def test_hot_alert_on_third_calendar(self):
        self.sub()
        for name in "ABC":
            self.run_tick(self.fake(name, [mint("Hyped")]))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("🔥", self.sent[0][1])

    def test_alert_once_after_three_failures(self):
        self.sub()
        src = self.fake("Bad", [])
        src.parse.side_effect = ValueError("layout changed")
        for _ in range(5):
            self.run_tick(src)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("layout changed", self.sent[0][1])

    def test_reminders(self):
        self.sub()
        start = (datetime.now(timezone.utc) + timedelta(minutes=50)).strftime("%Y-%m-%dT%H:%M:%SZ")
        main.ingest(self.db, "A", [mint("Soon", start)], seed=True)
        rowid = self.db.execute("SELECT rowid FROM mints").fetchone()[0]
        with mock.patch.object(main, "tg"):
            main.callback(self.db, {"id": "q", "data": f"r:{rowid}", "message": {"chat": {"id": 1}}})
        main.remind(self.db)
        main.remind(self.db)
        self.assertEqual(len(self.sent), 1)  # 1h reminder, once
        self.assertIn("⏰", self.sent[0][1])

    def test_commands(self):
        main.ingest(self.db, "A", [mint("Alpha Pass", (datetime.now(timezone.utc) + timedelta(hours=2))
                                         .strftime("%Y-%m-%dT%H:%M:%SZ"), chain="solana")], seed=True)
        for text in ("/start", "/chains sol, base", "/week", "/search alpha", "/quality on", "/hot", "/status"):
            main.handle(self.db, {"chat": {"id": 7}, "text": text})
        out = [t for _, t, _ in self.sent]
        self.assertIn("solana,base", out[1])
        self.assertIn("Alpha Pass", out[2])
        self.assertIn("Alpha Pass", out[3])
        self.assertIn("on", out[4])
        self.assertIn("Nothing found", out[5])  # quality on + no socials -> filtered out


class Integrations(Base):
    def test_webhook_signed_payload_per_event(self):
        posted = []
        main.http.side_effect = lambda url, data=None, **k: data and posted.append((url, data, k["headers"])) or ""
        src = self.fake("A", [])
        self.run_tick(src)  # seed
        src.parse.return_value = [mint("Hook Me", "2026-12-24T10:00:00Z", chain="base")]
        env = {"WEBHOOK_URLS": "https://a.test/h, https://b.test/h", "WEBHOOK_SECRET": "s3"}
        with mock.patch.dict(os.environ, env):
            self.run_tick(src)
        self.assertEqual([u for u, _, _ in posted], ["https://a.test/h", "https://b.test/h"])
        url, body, headers = posted[0]
        self.assertEqual(headers["X-Signature"], "sha256=" + hmac.new(b"s3", body, hashlib.sha256).hexdigest())
        ev = json.loads(body)
        self.assertEqual(ev["event"], "new")
        self.assertEqual((ev["mints"][0]["name"], ev["mints"][0]["chain"], ev["mints"][0]["start"]),
                         ("Hook Me", "base", "2026-12-24T10:00:00Z"))

    def test_discord_embeds(self):
        posted = []
        main.http.side_effect = lambda url, data=None, **k: data and posted.append((url, json.loads(data))) or ""
        names = ["@everyone party"] + [f"Mint {i}" for i in range(11)]
        main.ingest(self.db, "A", [mint(n, "2026-12-24T10:00:00Z", website="javascript:alert(1)",
                                        twitter="https://x.com/a", followers=12500, contract="0x" + "a" * 40)
                                   for n in names], seed=True)
        main.ingest(self.db, "B", [mint("Mint 0", "2026-12-24T00:00:00Z")])  # 2 calendars
        hook = "https://discord.com/api/webhooks/123/secret-token"
        with mock.patch.dict(os.environ, {"WEBHOOK_URLS": hook}), self.assertLogs("nftscraper", "WARNING") as logs:
            main.webhook(self.db, "new", [main.key({"name": n}, "A") for n in names])
            main.log.warning("end")
        self.assertEqual([len(b["embeds"]) for _, b in posted], [10, 2])  # max 10 embeds per message
        self.assertTrue(all(u == hook and b["allowed_mentions"] == {"parse": []} for u, b in posted))
        e = next(e for _, b in posted for e in b["embeds"] if e["title"] == "Mint 0")
        self.assertIn("<t:1798106400:f>", e["description"])  # reader's own timezone
        self.assertNotIn("javascript", json.dumps(posted))
        self.assertEqual({f["name"]: f["value"] for f in e["fields"]}["X followers"], "12,500")
        self.assertIn("A, B", {f["name"]: f["value"] for f in e["fields"]}["Calendars"])
        self.assertLessEqual(max(len(json.dumps(b)) for _, b in posted), 6000 + 2000)
        self.assertNotIn("secret-token", "\n".join(logs.output))

    def test_links_are_absolute_http_only(self):
        for u, ok in [("https://a.io/x?y=1", True), ("/out/foo/", False), ("javascript:alert(1)", False),
                      ('https://a.io/"><b>', False), (None, False)]:
            self.assertEqual(bool(main.link(u)), ok, u)

    def test_tessera_chain_ignores_footer_text(self):
        from nftscraper.sources import tessera
        self.assertEqual(tessera.chain("RH"), "Robinhood")
        self.assertEqual(tessera.chain("Monad"), "Monad")
        self.assertIsNone(tessera.chain("Sign in to see exact UTC mint times, phases, prices, mint links"))

    def test_nftcalendar_out_page(self):
        from nftscraper.sources import nftcalendar
        page = 'You are heading to <span class="text-gray-500">https://www.etherarchive.xyz/</span>'
        self.assertEqual(nftcalendar.out_target(page), "https://www.etherarchive.xyz/")
        self.assertIsNone(nftcalendar.out_target("<html>changed layout</html>"))

    def test_feed(self):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        main.ingest(self.db, "A", [mint("Sol One", future, chain="solana"), mint("Eth One", future, chain="ethereum"),
                                   mint("Gone", "2020-01-01T10:00:00Z", chain="solana")], seed=True)
        self.db.execute("UPDATE mints SET enriched=1")
        f = main.feed(self.db, "")
        self.assertEqual(f["version"], "https://jsonfeed.org/version/1.1")
        self.assertEqual({i["title"] for i in f["items"]}, {"Sol One", "Eth One"})  # past mint dropped
        self.assertEqual([i["title"] for i in main.feed(self.db, "chain=sol")["items"]], ["Sol One"])
        self.assertEqual(main.feed(self.db, "limit=1")["items"][0]["_mint"]["links"]["source"], "https://x.test")


class Enrichment(Base):
    def test_tw_handle(self):
        for url, h in [("https://x.com/Quackedops", "quackedops"), ("https://twitter.com/foo_bar?s=21", "foo_bar"),
                       ("https://x.com/intent/follow?screen_name=a", None), (None, None), ("https://site.io", None)]:
            self.assertEqual(main.tw_handle(url), h, url)

    def test_nftcalendar_detail_fixture(self):
        from nftscraper.sources import nftcalendar
        d = nftcalendar.parse_detail((FIX / "nftcalendar_detail.html").read_text())
        self.assertEqual(d, {"twitter": "https://x.com/Quackedops", "discord": "https://discord.gg/RE5U9ynTN",
                             "contract": "0x5c324f601dc72404b005de5f35081285d076e2dd", "verified": True})

    def test_new_mint_is_enriched_before_announcing(self):
        self.sub()
        src = self.fake("Fake", [])
        src.detail = mock.Mock(return_value={"start": "2026-12-24T18:30:00Z", "discord": "https://discord.gg/x",
                                             "twitter": "https://x.com/should_not_override", "supply": 777})
        self.run_tick(src)  # seed
        src.parse.return_value = [mint("Fresh", "2026-12-24T00:00:00Z", twitter="https://x.com/FreshNFT")]
        joined = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%a %b %d %H:%M:%S +0000 %Y")
        api = {"user": {"followers": 12400, "joined": joined}}
        with mock.patch.object(main, "http", side_effect=lambda url, *a, **k: json.dumps(api) if "fxtwitter" in url else ""):
            self.run_tick(src)
        self.assertEqual(len(self.sent), 1)
        text = self.sent[0][1]
        for want in ("12.4k", "account 5d old", "discord.gg/x", "supply 777"):
            self.assertIn(want, text)
        self.assertIn("24 Dec 2026 20:30 EET", text)  # exact time adopted from the detail page, shown in Kyiv time
        self.assertIn("x.com/FreshNFT", text)  # parse() value kept, detail() only fills gaps
        self.assertEqual(self.db.execute("SELECT tw, enriched FROM mints WHERE key='fresh'").fetchone(), ("freshnft", 1))

    def test_dead_account_and_quality(self):
        main.ingest(self.db, "A", [mint("Ghost", twitter="https://x.com/ghost"), mint("Legit", twitter="https://x.com/legit")], seed=True)
        def fake_http(url, *a, **k):
            if url.endswith("/ghost") or "fxtwitter.com/legit" in url:  # fx 404s spuriously; vx confirms legit
                raise main.urllib.error.HTTPError(url, 404, "nf", {}, None)
            if "vxtwitter" in url:
                return json.dumps({"followers_count": 900, "created_at": "Thu Dec 28 02:57:47 +0000 2017"})
            return json.dumps({"user": {"followers": 900, "joined": "Thu Dec 28 02:57:47 +0000 2017"}})
        with mock.patch.object(main, "http", side_effect=fake_http):
            main.enrich(self.db)
        rows = {r[1]["name"]: r for r in main.load(self.db)}
        self.assertIn("X account not found", main.fmt(rows["Ghost"][1], rows["Ghost"][2]))
        self.assertIn("since 2017-12", main.fmt(rows["Legit"][1], rows["Legit"][2]))
        q = (1, None, 1, 0)
        self.assertEqual([main.wants(q, rows[n]) for n in ("Ghost", "Legit")], [False, True])

    def test_followers_refresh_after_ttl(self):
        main.ingest(self.db, "A", [mint("Live", "2099-01-01T10:00:00Z", twitter="https://x.com/live")], seed=True)
        counts = iter([100, 250])
        fake = lambda url, *a, **k: json.dumps({"user": {"followers": next(counts), "joined": "Thu Dec 28 02:57:47 +0000 2017"}})
        with mock.patch.object(main, "http", side_effect=fake):
            main.enrich(self.db)
            self.db.execute("UPDATE twitter SET fetched=0")
            main.refresh_twitter(self.db)
        self.assertEqual(main.load(self.db)[0][1]["followers"], 250)


if __name__ == "__main__":
    unittest.main()
