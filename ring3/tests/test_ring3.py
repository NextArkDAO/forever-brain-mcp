"""Unit tests for Forever Brain Ring 2 House Map, Ring 3 Cartridges & Epistemic Resolver."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from forever_brain_ring3.cartridge import Cartridge, CartridgeRecord, utc_now_iso
from forever_brain_ring3.epistemic_router import EpistemicResolver, classify_query
from forever_brain_ring3.house_map import build_house_map_cartridge, render_preturn_atlas
from forever_brain_ring3.mcp_server import Ring3MCPApp, ingest_markdown_directory


class TestForeverBrainRing3(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        self._tmp = tempfile.TemporaryDirectory(prefix="fb_ring3_test_")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ring1_airlock_blocks_live_network_fetch(self) -> None:
        called = {"n": 0}
        def spy_fetcher(_q: str):
            called["n"] += 1
            return []

        resolver = EpistemicResolver(
            web_cache_pack=self.root / "cache.fbpack",
            live_fetcher=spy_fetcher,
        )
        dec = resolver.resolve("Check my tax return and api key in private vault", allow_live_fetch=True)
        self.assertEqual(dec.route, "ring1_private_airlock")
        self.assertEqual(dec.decision, "airlock_local_only")
        self.assertFalse(dec.live_fetch_used)
        self.assertEqual(called["n"], 0, "Ring 1 private query MUST NEVER trigger Ring 3 live fetch!")

    def test_cartridge_readonly_and_ring1_rejection(self) -> None:
        pack = self.root / "world.fbpack"
        now = utc_now_iso()
        with Cartridge(pack, read_only=False) as c:
            c.set_meta("world-test", "ring3_world", "Test pack")
            # Forbid Ring 1 records in .fbpack
            with self.assertRaises(ValueError):
                c.upsert(CartridgeRecord(
                    record_id="bad.1", ring="ring1_private", title="Secret",
                    content="top secret", source_url="local", source_kind="private",
                    tags=["secret"], valid_from=now, recorded_at=now,
                ))
            c.upsert(CartridgeRecord(
                record_id="world.1", ring="ring3_world", title="Muse Glimmer 1.5",
                content="Meta released Muse Glimmer 1.5 (30B) on Dec 18, 2026 with ECI 156.3.",
                source_url="https://epoch.ai/", source_kind="web_cache",
                tags=["meta", "muse", "glimmer", "eci"], valid_from=now, recorded_at=now,
            ))

        # Read-only mount refuses writes
        with Cartridge(pack, read_only=True) as ro:
            hits = ro.search("Muse Glimmer 1.5 ECI score")
            self.assertEqual(len(hits), 1)
            self.assertIn("156.3", hits[0]["content"])
            with self.assertRaises(PermissionError):
                ro.upsert(CartridgeRecord(
                    record_id="world.2", ring="ring3_world", title="Poison",
                    content="bad", source_url="http://x", source_kind="web_cache",
                    tags=[], valid_from=now, recorded_at=now,
                ))

    def test_bitemporal_expiry_and_self_healing_crystallization(self) -> None:
        cache_path = self.root / "web_cache.fbpack"
        past = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with Cartridge(cache_path, read_only=False) as c:
            c.set_meta("cache", "ring3_world", "cache")
            c.upsert(CartridgeRecord(
                record_id="world.stale", ring="ring3_world", title="Epoch AI Laptop Gap",
                content="Old stale estimate 10 months.",
                source_url="https://old.example", source_kind="web_cache",
                tags=["epoch", "laptop", "gap"], valid_from=past, recorded_at=past, expires_at=past,
            ))

        calls = {"n": 0}
        def mock_live(_q: str):
            calls["n"] += 1
            now = utc_now_iso()
            return [CartridgeRecord(
                record_id="world.fresh", ring="ring3_world", title="Epoch AI Laptop Gap Dec 2026",
                content="Epoch AI Dec 22, 2026 reported a 28-month factual recall gap for sub-40B models.",
                source_url="https://epoch.ai/dec-2026", source_kind="web_cache",
                tags=["epoch", "laptop", "gap", "recall", "2026"], valid_from=now, recorded_at=now,
            )]

        resolver = EpistemicResolver(web_cache_pack=cache_path, live_fetcher=mock_live)
        # First call: stale entry expired -> live fetch -> crystallized into cache!
        d1 = resolver.resolve("What factual recall gap did Epoch AI report in Dec 2026?", allow_live_fetch=True)
        self.assertEqual(d1.decision, "grounded_live_crystallized")
        self.assertTrue(d1.live_fetch_used and d1.crystallized)
        self.assertEqual(calls["n"], 1)

        # Second call: served 100% locally from Ring 3 cache with ZERO live fetches!
        d2 = resolver.resolve("What factual recall gap did Epoch AI report in Dec 2026?", allow_live_fetch=True)
        self.assertEqual(d2.decision, "grounded_local")
        self.assertFalse(d2.live_fetch_used)
        self.assertEqual(calls["n"], 1)

    def test_epistemic_abstention_on_unverifiable_query(self) -> None:
        resolver = EpistemicResolver(
            web_cache_pack=self.root / "empty.fbpack",
            live_fetcher=lambda _q: [],
        )
        dec = resolver.resolve("Who won the 2099 Martian Chess Championship?", allow_live_fetch=True)
        self.assertEqual(dec.decision, "abstain")
        self.assertIn("ABSTAIN", dec.grounding_block)

    def test_house_map_and_mcp_roundtrip(self) -> None:
        app = Ring3MCPApp(self.root / "mcp_data")
        init_r = app.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init_r["result"]["serverInfo"]["name"], "forever-brain-ring3")

        list_r = app.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in list_r["result"]["tools"]}
        self.assertEqual(names, {
            "ring3_recall_or_resolve",
            "house_map_lookup",
            "house_map_refresh",
            "cartridge_status",
            "cartridge_ingest_markdown_dir",
        })

        ref_r = app.handle_message({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "house_map_refresh", "arguments": {"probe_ports": False}},
        })
        self.assertFalse(ref_r["result"]["isError"])
        ref_data = json.loads(ref_r["result"]["content"][0]["text"])
        self.assertGreaterEqual(ref_data["records_indexed"], 1)

        # Lookup local service endpoint
        hm_r = app.handle_message({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "house_map_lookup", "arguments": {"query": "where is local GPU server port 8088"}},
        })
        self.assertFalse(hm_r["result"]["isError"])
        hm_data = json.loads(hm_r["result"]["content"][0]["text"])
        self.assertIn("8088", hm_data["atlas"])

        # Ingest markdown directory into swappable cartridge
        md_dir = self.root / "briefs"
        md_dir.mkdir()
        (md_dir / "robotics.md").write_text(
            "# MuJoCo 4.2 Physics\nSource: https://mujoco.org\nMuJoCo 4.2 runs real 1G locomotion.\n",
            encoding="utf-8",
        )
        ing_r = app.handle_message({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "cartridge_ingest_markdown_dir", "arguments": {"source_dir": str(md_dir), "pack_name": "test-stem"}},
        })
        self.assertFalse(ing_r["result"]["isError"])
        ing_data = json.loads(ing_r["result"]["content"][0]["text"])
        self.assertEqual(ing_data["ingested_records"], 1)


    def test_tfidf_sentence_extractor_preserves_deep_predicate_facts(self) -> None:
        from forever_brain_ring3.epistemic_router import _extract_best_sentences
        article = (
            "Ormond Beach is a coastal city in Florida. "
            + "Ormond Beach has sunny parks and beaches. " * 25
            + "Ormond Beach was officially incorporated in 1880 as a town in Volusia County. "
            + "Ormond Beach hosts annual community events every summer."
        )
        out = _extract_best_sentences(article, "In what exact year was Ormond Beach incorporated?", max_chars=400)
        self.assertIn("1880", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
