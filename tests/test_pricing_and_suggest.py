from __future__ import annotations

import unittest

from tokencut.pricing import MODEL_PRICING, estimate_costs
from tokencut.scanner import FileStat
from tokencut.suggest import suggest_ignores


class TestPricingAndSuggest(unittest.TestCase):
    def test_pricing_calculations_and_overflow(self) -> None:
        costs = estimate_costs(250_000)
        self.assertEqual(len(costs), len(MODEL_PRICING))
        by_name = {c.name: c for c in costs}

        self.assertTrue(by_name["GPT-5"].fits)
        self.assertAlmostEqual(by_name["GPT-5"].estimated_usd, 0.3125, places=4)
        self.assertFalse(by_name["Claude Sonnet 4"].fits)
        self.assertFalse(by_name["Grok 3"].fits)
        self.assertTrue(by_name["Gemini 2.5 Pro"].fits)

    def test_suggest_ignores_detects_non_code_bloat(self) -> None:
        files = [
            FileStat("src/app.py", 4000, 120, 900, ".py"),
            FileStat("package-lock.json", 320_000, 8000, 85_000, ".json"),
            FileStat("web/static/vendor.min.js", 120_000, 1, 32_000, ".js"),
            FileStat("tests/fixtures/users.json", 40_000, 1200, 10_000, ".json"),
            FileStat("data/export.csv", 25_000, 500, 6_000, ".csv"),
            FileStat("data/blob.json", 60_000, 2, 15_000, ".json"),
        ]
        total = sum(f.tokens for f in files)
        suggestions = suggest_ignores(files, total)
        patterns = [s.pattern for s in suggestions]

        self.assertEqual(patterns[0], "package-lock.json")
        self.assertIn("*.min.js", patterns)
        self.assertIn("tests/fixtures/", patterns)
        self.assertIn("*.csv", patterns)
        self.assertIn("data/blob.json", patterns)
        self.assertNotIn("src/app.py", patterns)

    def test_suggest_ignores_clean_codebase(self) -> None:
        files = [
            FileStat("src/app.py", 1200, 40, 300, ".py"),
            FileStat("README.md", 800, 25, 200, ".md"),
        ]
        self.assertEqual(suggest_ignores(files, 500), [])


if __name__ == "__main__":
    unittest.main()
