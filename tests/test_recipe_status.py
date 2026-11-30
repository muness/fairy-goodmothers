"""Telling "recipes not installed" from "site access not granted", from the two lists the bridge offers."""
import sys
import unittest
from unittest import mock

from mcp_support import ROOT

sys.path.insert(0, str(ROOT / "desktop" / "server"))
from fgm import bridge, onboarding  # noqa: E402

PHOTOS = [{"id": "google-photos", "recipes": [{"id": "list-shared-album-photos"}, {"id": "fetch-shared-album-photo"}]}]


def bridge_answers(catalog, installed):
    def call(_cli, command, _args):
        if command == "catalog":
            return catalog
        if command == "definitions.list":
            if installed is None:
                raise bridge.BridgeError("Browser Recipes: UNKNOWN_COMMAND: definitions.list")
            return {"recipes": [{"adapterId": a["id"], "id": r["id"]} for a in installed for r in a["recipes"]]}
        raise AssertionError(command)
    return mock.patch.object(bridge, "call", side_effect=call)


class RecipeStatusTest(unittest.TestCase):
    recipes = ["list-shared-album-photos", "fetch-shared-album-photo"]

    def status(self, catalog, installed):
        with bridge_answers(catalog, installed):
            return bridge.recipe_status(["cli"], "google-photos", self.recipes)

    def test_each_case(self):
        self.assertEqual(self.status(PHOTOS, PHOTOS), "ready")
        self.assertEqual(self.status([], PHOTOS), "not_granted")
        self.assertEqual(self.status([], []), "not_installed")
        self.assertEqual(self.status([], None), "unknown", "an older Browser Recipes without definitions.list")

    def test_steps_use_the_settings_page_labels(self):
        install = " ".join(bridge.recipe_steps("google-photos", "not_installed"))
        self.assertIn('Under "Community catalog", find Google Photos (marked Included) and click Install', install)
        self.assertIn('"Grant access" next to https://photos.google.com', install)
        grant = " ".join(bridge.recipe_steps("google-photos", "not_granted"))
        self.assertNotIn("Install", grant)
        docs = " ".join(bridge.recipe_steps("google-docs", "not_granted"))
        self.assertIn("https://docs.google.com and next to https://drive.usercontent.google.com", docs)
        photos = " ".join(bridge.recipe_steps("google-photos", "not_granted"))
        self.assertIn("https://lh3.googleusercontent.com", photos, "Browser Recipes 0.3.0 downloads from the image servers")

    def test_setup_names_the_missing_step(self):
        with mock.patch.object(onboarding, "identity", return_value={"store_url": "u", "published": True}):
            with bridge_answers([], []):
                result = onboarding.assess(["cli"])
            self.assertEqual(result["stage"], "recipes_missing")
            self.assertIn("click Install", result["steps"][0])
            with bridge_answers([], PHOTOS):
                result = onboarding.assess(["cli"])
            self.assertEqual(result["stage"], "google_photos_access")
            self.assertIn("Grant access", result["steps"][0])
            with bridge_answers(PHOTOS, PHOTOS):
                self.assertTrue(onboarding.assess(["cli"])["ready"])


if __name__ == "__main__":
    unittest.main()
