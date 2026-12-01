from __future__ import annotations

import math
import unittest
from datetime import datetime, timedelta, timezone
from statistics import mean
from unittest.mock import patch

from src.analytics.scorer import _performance, select_best_candidates
from src.config import ROOT
from src.models import NewsItem
from src.scraper import load_sources

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def example(source="base", views=1000, age=10, fmt="short", public=0):
    return dict(source_id=source, category=source, title="Cantora anuncia música",
                view_count=views, public_view_count=public, content_format=fmt,
                context={"published_at": (NOW - timedelta(days=age)).isoformat()})


class SourceLearningTests(unittest.TestCase):
    def parts(self, rows, source="target", stage="fresh:video"):
        store = unittest.mock.Mock()
        store.analytics_examples.return_value = rows
        candidate = NewsItem(source_id=source, source_name=source, category=source,
                             title="Anitta anuncia música", url="https://example.com/news")
        with patch("src.analytics.scorer.datetime") as clock, patch(
            "src.analytics.scorer.settings"
        ) as settings:
            clock.now.return_value = NOW
            settings.analytics_enabled = True
            settings.analytics_candidate_pool = 40
            settings.drama_signal_weight = 1.0
            select_best_candidates([candidate], store, limit=1, stage=stage)
        reason = store.record_candidate_scores.call_args.kwargs["scores"][0][2]
        return {key: value for part in reason.split()
                for key, value in [part.split("=", 1)]
                if key in {"source", "source_n", "category"}}

    def test_small_source_shrinks_and_large_source_approaches_own_mean(self):
        rows = [example() for _ in range(100)] + [example("target", 10000)]
        base = mean(_performance(row) for row in rows)
        part = self.parts(rows)
        expected = (math.log1p(10000) + 8 * base) / 9
        self.assertAlmostEqual(float(part["source"]), expected, places=2)
        self.assertAlmostEqual(float(part["category"]), expected, places=2)
        self.assertLess(abs(float(part["source"]) - base), 0.3)
        self.assertEqual(part["source_n"], "1")
        rows += [example("target", 10000) for _ in range(199)]
        self.assertLess(abs(float(self.parts(rows)["source"]) - math.log1p(10000)), 0.1)

    def test_age_window_and_missing_upload_do_not_move_parts(self):
        rows = [example() for _ in range(20)] + [example("target", 2000)]
        expected = self.parts(rows)
        for age in (-1, 0, 2.99, 120.01, 200):
            self.assertEqual(self.parts(rows + [example("target", 999999, age)]), expected)
        for context in ({}, {"published_at": "invalid"}, None):
            self.assertEqual(self.parts(rows + [{**example("target", 999999), "context": context}]), expected)
        for age in (3, 120):
            self.assertEqual(self.parts(rows + [example("target", age=age)])["source_n"], "2")

    def test_long_form_excluded_only_for_shorts(self):
        rows = [example() for _ in range(20)]
        long = example("target", 999999, fmt="long")
        self.assertEqual(self.parts(rows + [long]), self.parts(rows))
        for stage in ("daily_multinews", "other"):
            part = self.parts(rows + [long], stage=stage)
            self.assertAlmostEqual(float(part["source"]), _performance(long), places=2)
            self.assertAlmostEqual(float(part["category"]), _performance(long), places=2)

    def test_fewer_than_twenty_usable_rows_uses_old_behavior(self):
        rows = [example() for _ in range(18)] + [example("target", 5000, public=999999)]
        rows += [example("target", 100, age=1, fmt="long")]
        expected = mean(_performance(row) for row in rows if row["source_id"] == "target")
        for stage in ("fresh", "fallback:photo"):
            part = self.parts(rows, stage=stage)
            self.assertAlmostEqual(float(part["source"]), expected, places=2)
            self.assertEqual(part["source_n"], "2")

    def test_public_counter_used_without_changing_performance(self):
        rows = [example() for _ in range(20)] + [example("target", 10, public=10000)]
        public_rows = [example() for _ in range(20)] + [example("target", 10000)]
        self.assertEqual(self.parts(rows), self.parts(public_rows))
        self.assertEqual(_performance(rows[-1]), math.log1p(10))
        self.assertEqual(self.parts(rows, stage="fallback:photo"), self.parts(public_rows))

    def test_short_feeds_and_daily_g1(self):
        shorts = {source.id for source in load_sources(ROOT / "config" / "shorts_sources.yaml")}
        self.assertNotIn("ego", shorts)
        self.assertTrue({"quem", "metropoles", "leodias", "popline", "papelpop", "otvfoco"} <= shorts)
        self.assertIn("ego", {source.id for source in load_sources(ROOT / "config" / "sources.yaml")})
