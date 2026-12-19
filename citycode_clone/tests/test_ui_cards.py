#!/usr/bin/env python3
"""Smoke/regression tests for Telegram editorial banner assets."""
from __future__ import annotations

import io
import os
import sys
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import card_art  # noqa: E402


class BannerTests(unittest.TestCase):
    def test_banner_is_valid_telegram_jpeg_and_compact(self):
        for title, kicker in (
            ("Севастополь", "ГОРОДСКОЙ ГИД · 44°36′N 33°31′E"),
            ("Где поесть", "МЕСТА · КАТАЛОГ"),
            ("Локации", "ГОРОД · МЕСТА"),
            ("Маршруты", "ПУТЬ · ГОРОД · ПОБЕРЕЖЬЕ"),
        ):
            with self.subTest(title=title):
                data = card_art.render_banner(title, kicker, plate_seed=title)
                self.assertIsNotNone(data)
                self.assertLess(len(data), 900_000)
                self.assertEqual(data[:3], b"\xff\xd8\xff")
                with Image.open(io.BytesIO(data)) as image:
                    self.assertEqual(image.format, "JPEG")
                    self.assertEqual(image.size, (1080, 620))

    def test_section_banners_use_distinct_curated_photos(self):
        banners = {
            title: card_art.render_banner(title, "ГОРОДСКОЙ ГИД", plate_seed=title)
            for title in ("Где поесть", "Локации", "Маршруты")
        }
        self.assertTrue(all(banners.values()))
        self.assertEqual(len(set(banners.values())), 3)

    def test_widget_card_contains_structured_rows(self):
        data = card_art.render_widget_card(
            "Севастополь", "ГОРОДСКОЙ ГИД · 44°36′N 33°31′E",
            [("ГОРОД", "Севастополь"),
             ("РАЗДЕЛЫ", "Где поесть · Локации · События · Маршруты")],
            plate_seed="Севастополь",
        )
        self.assertIsNotNone(data)
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (1080, 1120))

    def test_unavailable_art_returns_none_not_crash(self):
        original = card_art._load_plate
        try:
            card_art._load_plate = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline"))
            # A missing decorative background should not crash the bot. A paper banner is valid.
            data = card_art.render_banner("Партнёры", "CITY CODE")
            self.assertIsNotNone(data)
            with Image.open(io.BytesIO(data)) as image:
                self.assertEqual(image.size, (1080, 620))
        finally:
            card_art._load_plate = original


if __name__ == "__main__":
    unittest.main(verbosity=2)
