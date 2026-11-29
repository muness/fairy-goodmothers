"""Checks on recipes/: the optional retailer recipes for Browser Recipes.

- recipes/catalog.json is exactly what recipes/pack.py builds from the sources.
- Every recipe only reads: kind "get", effect "read", read/readList steps, no inputs, no workflows.
- Each adapter is limited to its store's /products/ pages.
- The runtime check (validateBundle plus executeDom on synthetic pages) runs when
  BROWSER_RECIPES_RUNTIME names a browser-recipes checkout and JSDOM_DIR a jsdom
  package directory. Otherwise it is skipped.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECIPES = ROOT / "recipes"
sys.path.insert(0, str(RECIPES))
import pack  # noqa: E402

ORIGINS = {
    "adrianna-papell": "https://www.adriannapapell.com",
    "azazie": "https://www.azazie.com",
}


class RetailerRecipesTest(unittest.TestCase):
    def test_catalog_matches_sources(self):
        self.assertEqual((RECIPES / "catalog.json").read_text(encoding="utf-8"), pack.render(),
                         "Run: python3 recipes/pack.py > recipes/catalog.json")

    def test_only_read_only_product_page_recipes(self):
        catalog = pack.catalog()
        self.assertEqual(catalog["workflows"], [])
        self.assertEqual({a["id"]: a["origin"] for a in catalog["adapters"]}, ORIGINS)
        for adapter in catalog["adapters"]:
            self.assertEqual(adapter["paths"], ["/products/"])
            self.assertNotIn("media", adapter)
            for recipe in adapter["recipes"]:
                with self.subTest(adapter=adapter["id"], recipe=recipe["id"]):
                    self.assertEqual((recipe["kind"], recipe["effect"]), ("get", "read"))
                    self.assertNotIn("inputs", recipe)
                    self.assertTrue(all(step["op"] in ("read", "readList") for step in recipe["steps"]))
                    self.assertTrue(all(step["target"] in adapter["targets"] for step in recipe["steps"]))

    def test_runtime(self):
        runtime, jsdom = os.environ.get("BROWSER_RECIPES_RUNTIME"), os.environ.get("JSDOM_DIR")
        if not (runtime and jsdom and shutil.which("node")):
            self.skipTest("set BROWSER_RECIPES_RUNTIME and JSDOM_DIR to run the Browser Recipes runtime check")
        result = subprocess.run(["node", str(RECIPES / "verify-runtime.mjs"), "--runtime", runtime, "--jsdom", jsdom],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
