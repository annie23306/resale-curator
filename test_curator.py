#!/usr/bin/env python3
"""Unit tests for Resale Listing Curator covering edge cases, deduplication, measurements, Light Summer palette, and PWA output."""

from __future__ import annotations

from pathlib import Path
import json
import struct
import tempfile
import unittest

from color_palette import evaluate_color_text, match_hex_to_light_summer
from config_loader import AppSettings, ProfileConfig, UserMeasurements, _simple_yaml_load, load_config
from digest import render_html_digest
from ingestors.email_parser import parse_eml_directory
from ingestors.models import RawListing
from scorer import evaluate_listing, evaluate_measurements, extract_measurements
from store import ListingStore


class TestResaleCurator(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = AppSettings(
            database_path=":memory:",
            default_shipping_estimate=0.0,
            treat_missing_shipping_as_pass=True,
            min_score_to_show=35.0,
        )
        self.measurements = UserMeasurements(
            upper_bust=42.0,
            full_bust=48.0,
            waist_min=40.0,
            waist_max=41.0,
            hips=48.0,
            inseam=28.0,
            rise_min=12.0,
            rise_max=13.0,
            ankle=12.0,
        )
        self.coat_profile = ProfileConfig(
            name="Winter Coats",
            category="outerwear",
            sizes=["18W", "20W", "1X", "2X"],
            excluded_sizes=["3X", "3XL"],
            max_total_price=100.0,
            preferred_colors=["powder blue", "silver gray", "light blue", "soft white"],
            preferred_brands=["L.L.Bean", "Lands' End", "Eddie Bauer", "Columbia"],
            boosted_terms=["down", "feather", "insulated", "wool", "hooded"],
            penalized_terms=["missing belt", "faded"],
            excluded_terms=["damaged", "stain", "bundle only", "broken zipper"],
        )
        self.pants_profile = ProfileConfig(
            name="High-Rise Pants / Bottoms",
            category="bottoms",
            sizes=["18W", "20W", "1X", "2X"],
            excluded_sizes=["3X"],
            max_total_price=55.0,
            preferred_colors=["light denim", "greige", "stone", "dusty blue"],
            preferred_brands=["NYDJ", "Eileen Fisher", "Talbots"],
            boosted_terms=["high rise", "straight leg", "wide leg", "linen"],
            penalized_terms=["low rise", "skinny"],
            excluded_terms=["damaged", "stain", "hole"],
        )

    def test_excluded_size_filtered(self) -> None:
        listing = RawListing(
            marketplace="ebay",
            title="Columbia Down Parka 3X White",
            url="https://www.ebay.com/itm/999000111222",
            price=45.0,
            shipping=0.0,
            size="3X",
            color="White",
            condition="Like new",
            brand="Columbia",
        )
        outcome = evaluate_listing(listing, self.coat_profile, self.settings, self.measurements)
        self.assertIsNone(outcome.accepted)
        self.assertIn("excluded size", outcome.rejection_reason or "")

    def test_excluded_term_word_boundary(self) -> None:
        safe_item = RawListing(
            marketplace="poshmark",
            title="L.L.Bean Down Coat 1X Cream with stainless zipper pulls",
            url="https://poshmark.com/listing/test-safe-65a1b2c3d4e5f60718293a01",
            price=55.0,
            shipping=7.97,
            size="1X",
            color="Cream",
            condition="Excellent",
            brand="L.L.Bean",
        )
        self.assertIsNotNone(evaluate_listing(safe_item, self.coat_profile, self.settings, self.measurements).accepted)

        bad_item = RawListing(
            marketplace="poshmark",
            title="L.L.Bean Down Coat 1X Cream small stain on cuff",
            url="https://poshmark.com/listing/test-bad-65a1b2c3d4e5f60718293a02",
            price=40.0,
            shipping=7.97,
            size="1X",
            color="Cream",
            condition="Good",
            brand="L.L.Bean",
        )
        outcome_bad = evaluate_listing(bad_item, self.coat_profile, self.settings, self.measurements)
        self.assertIsNone(outcome_bad.accepted)
        self.assertIn("stain", outcome_bad.rejection_reason or "")

    def test_missing_shipping_flagged_and_handled(self) -> None:
        listing = RawListing(
            marketplace="vinted",
            title="Lands' End Hooded Insulated Parka 2X Light Blue",
            url="https://www.vinted.com/items/1234567890-test-parka",
            price=42.0,
            shipping=None,
            size="2X",
            color="Light Blue",
            condition="Very good",
            brand="Lands' End",
        )
        outcome = evaluate_listing(listing, self.coat_profile, self.settings, self.measurements)
        self.assertIsNotNone(outcome.accepted)
        assert outcome.accepted is not None
        self.assertTrue(outcome.accepted.shipping_unknown)
        self.assertTrue(any("Shipping TBD" in r for r in outcome.accepted.match_reasons))

        strict_settings = AppSettings(treat_missing_shipping_as_pass=False)
        strict_outcome = evaluate_listing(listing, self.coat_profile, strict_settings, self.measurements)
        self.assertIsNone(strict_outcome.accepted)
        self.assertEqual(strict_outcome.rejection_reason, "missing shipping cost")

    def test_measurement_extraction_and_category_ease(self) -> None:
        parsed = extract_measurements(
            '25" pit to pit, bust 48, waist 40.5, inseam 28, rise 12.5, leg opening 6.5"'
        )
        self.assertEqual(parsed["p2p"], 25.0)
        self.assertEqual(parsed["bust"], 48.0)
        self.assertEqual(parsed["waist"], 40.5)
        self.assertEqual(parsed["inseam"], 28.0)
        self.assertEqual(parsed["rise"], 12.5)
        self.assertEqual(parsed["leg_opening"], 6.5)

        # Coat with 26.5" p2p -> exact layering ease verified
        coat_ok = evaluate_measurements('p2p 26.5" wool parka', "outerwear", self.measurements)
        self.assertFalse(coat_ok.rejected)
        self.assertTrue(any("Fit verified: p2p 26.5" in t for t in coat_ok.tags))
        self.assertGreater(coat_ok.score_bonus, 0)

        # Coat with 22" p2p -> rejected as too small
        coat_small = evaluate_measurements("pit to pit 22", "outerwear", self.measurements)
        self.assertTrue(coat_small.rejected)
        self.assertIn("too small", coat_small.rejection_reason)

        # Coat with 24" p2p -> too snug for outerwear layering (< 24.5" min)
        coat_tight = evaluate_measurements("p2p 24", "outerwear", self.measurements)
        self.assertTrue(coat_tight.rejected)

        # Same 24.5" p2p passes for tops/sweaters
        top_ok = evaluate_measurements("p2p 24.5", "tops", self.measurements)
        self.assertFalse(top_ok.rejected)
        self.assertTrue(any("Fit verified" in t for t in top_ok.tags))

        # Missing measurements -> NEVER rejected, tagged "Check measurements"
        missing = evaluate_measurements("Lovely powder blue cashmere sweater", "tops", self.measurements)
        self.assertFalse(missing.rejected)
        self.assertEqual(missing.tags, ["Check measurements"])

    def test_bottoms_inseam_and_rise(self) -> None:
        good_pants = evaluate_measurements(
            'Waist 40.5", Hips 48", Inseam 28", Rise 12.5", leg opening 6.5"',
            "bottoms",
            self.measurements,
        )
        self.assertFalse(good_pants.rejected)
        self.assertTrue(any("Fit verified" in t for t in good_pants.tags))

        short_pants = evaluate_measurements('Inseam 23", Rise 12"', "bottoms", self.measurements)
        self.assertTrue(short_pants.rejected)
        self.assertIn("inseam", short_pants.rejection_reason)

    def test_light_summer_palette_scoring(self) -> None:
        blue = evaluate_color_text("Powder Blue cashmere sweater")
        neutral = evaluate_color_text("Dove Gray wool coat")
        accent = evaluate_color_text("Soft Rose cardigan")
        warm_cream = evaluate_color_text("Warm Cream knit")
        mustard = evaluate_color_text("Mustard Yellow parka")

        self.assertFalse(blue.rejected)
        self.assertFalse(neutral.rejected)
        self.assertFalse(accent.rejected)
        self.assertFalse(warm_cream.rejected)
        self.assertTrue(mustard.rejected)

        # Blues & cool neutrals outscore secondary accents and caution warm cream
        self.assertGreater(blue.score_norm, accent.score_norm)
        self.assertGreater(neutral.score_norm, accent.score_norm)
        self.assertGreater(accent.score_norm, warm_cream.score_norm)
        self.assertEqual(warm_cream.badge_tone, "caution")

        # Pure-stdlib hex palette matcher check
        ls_hex = match_hex_to_light_summer("#B0C4DE")  # powder blue
        bad_hex = match_hex_to_light_summer("#E1AD01")  # mustard yellow
        self.assertFalse(bool(ls_hex["is_warm_yellow"]))
        self.assertTrue(bool(bad_hex["is_warm_yellow"]))
        self.assertGreater(float(ls_hex["alignment_score"]), float(bad_hex["alignment_score"]))

    def test_deduplication_and_status_preservation(self) -> None:
        item_a = RawListing(
            marketplace="ebay",
            title="L.L.Bean Ultralight Down Hooded Parka 1X Light Blue",
            url="https://www.ebay.com/itm/315829104211?utm_source=email",
            price=64.0,
            shipping=9.5,
            size="1X",
            color="Light Blue",
            condition="Excellent",
            brand="L.L.Bean",
        )
        item_b = RawListing(
            marketplace="ebay",
            title="L.L.Bean Ultralight Down Hooded Parka 1X Light Blue",
            url="https://ebay.com/itm/315829104211?ref=second_alert&utm_campaign=xyz",
            price=64.0,
            shipping=9.5,
            size="1X",
            color="Light Blue",
            condition="Excellent",
            brand="L.L.Bean",
        )
        scored_a = evaluate_listing(item_a, self.coat_profile, self.settings, self.measurements).accepted
        scored_b = evaluate_listing(item_b, self.coat_profile, self.settings, self.measurements).accepted
        assert scored_a and scored_b
        self.assertEqual(scored_a.canonical_id, scored_b.canonical_id)

        with tempfile.TemporaryDirectory() as tmp:
            store = ListingStore(Path(tmp) / "test.db")
            ins1, dup1 = store.upsert_listings([scored_a, scored_b])
            self.assertEqual((ins1, dup1), (1, 1))

            self.assertTrue(store.set_status(scored_a.canonical_id, self.coat_profile.name, "dismissed"))
            ins2, dup2 = store.upsert_listings([scored_b])
            self.assertEqual((ins2, dup2), (0, 1))
            visible = store.get_listings(profile=self.coat_profile.name, statuses=("new", "saved"))
            self.assertEqual(len(visible), 0)
            store.close()

    def test_sample_emails_end_to_end_and_pwa_bundle(self) -> None:
        base = Path(__file__).resolve().parent
        cfg = load_config(base / "config.yaml")
        self.assertEqual(len(cfg.profiles), 3)
        self.assertEqual(cfg.measurements.full_bust, 48.0)

        raw = parse_eml_directory(base / "sample_emails")
        accepted = []
        for item in raw:
            for p in cfg.profiles:
                if item.profile_hint and item.profile_hint.lower() != p.name.lower():
                    continue
                res = evaluate_listing(item, p, cfg.settings, cfg.measurements, cfg.color_palette)
                if res.accepted:
                    self.assertGreaterEqual(res.accepted.score, 0.0)
                    self.assertLessEqual(res.accepted.score, 100.0)
                    accepted.append(res.accepted)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            digest_path = out_dir / "digest.html"
            render_html_digest(accepted, digest_path, stats={"ingested": len(raw), "duplicates": 1, "filtered": 6})

            for fname in ("digest.html", "index.html", "manifest.json", "sw.js", "icon-192.png", "icon-512.png"):
                self.assertTrue((out_dir / fname).exists(), f"Missing PWA asset: {fname}")

            html = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn("Check measurements", html)
            self.assertIn("Fit verified:", html)
            self.assertIn("Light Summer", html)
            self.assertIn("localStorage", html)

            manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["display"], "standalone")

            for expected_size in (192, 512):
                data = (out_dir / f"icon-{expected_size}.png").read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                w, h = struct.unpack(">II", data[16:24])
                self.assertEqual((w, h), (expected_size, expected_size))

    def test_stdlib_yaml_fallback(self) -> None:
        base = Path(__file__).resolve().parent
        parsed = _simple_yaml_load((base / "config.yaml").read_text(encoding="utf-8"))
        self.assertIn("measurements", parsed)
        self.assertIn("color_palette", parsed)
        self.assertEqual(len(parsed["profiles"]), 3)


if __name__ == "__main__":
    unittest.main()
