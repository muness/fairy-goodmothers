"""End-to-end tests of the Claude Desktop MCP server over real stdio, with synthetic data only.

The server runs as a subprocess, exactly as Claude Desktop starts it. A stdlib MCP client
initializes, lists tools and calls them. Browser Recipes is replaced by tests/fake-browser-recipes
(which logs every call, so fetches can be counted, and returns picture bytes like the real
fetch-shared-album-photo recipe), and the retailer lookup by tests/fakes/enrichment.py.
"""
import csv
import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from mcp_support import FAKE_BRIDGE, FIXTURES, ROOT, McpStdioClient, images_of, text_of
from xlsx_support import read as read_xlsx

FAKES = ROOT / "tests" / "fakes"
ALBUM = "https://photos.google.com/share/SYNTH-ALBUM-B"
TOOL_NAMES = ["check_setup", "connect_browser", "sync_album", "list_pending", "view_photo", "save_observation",
              "review_batch", "build_inventory_csv", "sheet_directions", "download_sheet_file", "update_sheet_file", "list_batches"]


class DesktopServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data = self.tmp / "inventory"
        self.log = self.tmp / "bridge.log"
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def server(self, fixture="mcp-account-album.json", **env):
        base = {"FGM_DATA_DIR": str(self.data), "BROWSER_RECIPES_BIN": str(FAKE_BRIDGE),
                "FAKE_BRIDGE_FIXTURE": str(FIXTURES / fixture), "FAKE_BRIDGE_LOG": str(self.log),
                "TZ": "America/New_York"}
        base.update(env)
        client = McpStdioClient(env=base, extra_pythonpath=[FAKES])
        client.initialize()
        self.clients.append(client)
        return client

    def fetches(self, photo_id=None):
        if not self.log.exists():
            return 0
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return sum(1 for c in calls if c["command"] == "run" and c["args"]["recipeId"] == "fetch-shared-album-photo"
                   and (photo_id is None or c["args"]["inputs"]["photo-url"].endswith("/" + photo_id)))

    def ok(self, result):
        self.assertFalse(result["isError"], text_of(result))
        return result

    def sync(self, client):
        return self.ok(client.call("sync_album", {"album_link": ALBUM, "batch_name": "test batch"}))

    def do_photo(self, client, position, **observation):
        self.ok(client.call("view_photo", {"position": position}))
        return self.ok(client.call("save_observation", {"position": position, **observation}))

    # ------------------------------------------------------------------ protocol

    def test_handshake_lists_tools_and_prompts(self):
        client = McpStdioClient(env={"FGM_DATA_DIR": str(self.data)})
        self.clients.append(client)
        init = client.initialize()
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertEqual(init["serverInfo"]["name"], "fairy-goodmothers")
        self.assertIn("save_observation", init["instructions"])
        tools = client.request("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], TOOL_NAMES)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])
        prompts = client.request("prompts/list")["result"]["prompts"]
        self.assertEqual([p["name"] for p in prompts], ["catalog_donation_album", "update_google_sheet"])
        got = client.request("prompts/get", {"name": "catalog_donation_album",
                                             "arguments": {"album_link": ALBUM}})["result"]
        self.assertIn(ALBUM, got["messages"][0]["content"]["text"])
        self.assertEqual(client.request("ping")["result"], {})
        self.assertEqual(client.request("no/such/method")["error"]["code"], -32601)
        self.assertEqual(client.request("tools/call", {"name": "nope"})["error"]["code"], -32602)

    def test_unknown_protocol_version_gets_latest_and_bad_json_is_answered(self):
        client = McpStdioClient(env={"FGM_DATA_DIR": str(self.data)})
        self.clients.append(client)
        reply = client.request("initialize", {"protocolVersion": "1999-01-01", "capabilities": {},
                                              "clientInfo": {"name": "t", "version": "0"}})
        self.assertEqual(reply["result"]["protocolVersion"], "2025-11-25")
        client.proc.stdin.write("{not json\n")
        client.proc.stdin.flush()
        self.assertEqual(json.loads(client.lines.get(timeout=10))["error"]["code"], -32700)
        self.assertEqual(client.request("ping")["result"], {})

    # ------------------------------------------------------------------ the normal path

    def test_full_batch_produces_enriched_csv_with_source_links(self):
        client = self.server()
        synced = self.sync(client)["structuredContent"]
        self.assertEqual((synced["listed_now"], synced["new"], synced["pending"]), (4, 4, 4))
        self.assertEqual(synced["listing_complete"], "unknown")
        self.assertIn("may not be the whole album", text_of(client.call("sync_album", {"album_link": ALBUM})))
        self.assertEqual(self.fetches(), 0, "sync must not download pictures")

        pending = self.ok(client.call("list_pending"))["structuredContent"]
        self.assertEqual([p["position"] for p in pending["photos"]], [1, 2, 3, 4])
        self.assertEqual(pending["photos"][0]["taken_at"], "2026-01-02 10:00:05")

        shown = self.ok(client.call("view_photo", {"position": 1}))
        self.assertEqual(len(images_of(shown)), 1)
        self.assertEqual(images_of(shown)[0]["mimeType"], "image/jpeg")
        self.ok(client.call("save_observation", {
            "position": 1, "photo_type": "both_tags", "decision": "item", "role": "tag",
            "inventory_number": "9001", "style": "SYNTH STYLE", "tagged_color": "TEAL", "us_size": "6",
            "retail_id": "000123", "code128_value": "SY0001", "field_sources": {"style": "retail tag"}}))
        overall = client.call("save_observation", {"position": 2, "decision": "item", "item_key": "inv-9001",
                                                   "role": "overall"})
        self.assertTrue(overall["isError"], "a photo without both tags never goes into the inventory")
        self.assertIn("both the Fairy Goodmothers number tag and the maker's tag", text_of(overall))
        self.do_photo(client, 2, photo_type="dress_only", note="the dress on a hanger", inventory_number="9001")
        self.do_photo(client, 3, decision="no_inventory", note="empty rack")  # the earlier name still works
        self.ok(client.call("save_observation", {"position": 4, "decision": "needs_review",
                                                 "note": "two dresses in one shot"}))
        self.assertEqual(self.fetches(), 3)

        review = self.ok(client.call("review_batch"))["structuredContent"]
        self.assertEqual((review["pending"], review["processed"], review["review"]), (0, 3, 1))
        self.assertEqual(review["items"][0]["inventory_number"], "9001")
        self.assertEqual([p["position"] for p in review["items"][0]["photos"]], [1])
        self.assertEqual(review["items"][0]["photos"][0]["association"], "confirmed")
        self.assertEqual([(e["position"], e["photo_type"], e["inventory_number"]) for e in review["not_processable"]],
                         [(2, "dress_only", "9001"), (3, "other", "")])
        self.assertIn("Not processable, 2 photo(s)", text_of(client.call("review_batch")))

        built_call = self.ok(client.call("build_inventory_csv"))
        built = built_call["structuredContent"]
        self.assertIn("photo 2 (dress, no tags, tag 9001: the dress on a hanger)", text_of(built_call))
        self.assertEqual(len(built["not_processable"]), 2)
        self.assertTrue(built["enriched"])
        self.assertIn("PARTIAL", built["coverage"])  # one photo still needs a person
        path = Path(built["file"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with open(path, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["inventory_number"], "9001")
        self.assertEqual(row["donation_batch"], "test-batch")
        self.assertEqual(row["retail_id"], "000123")
        self.assertEqual(row["tag_photo_url"], ALBUM + "/photo/SYNTH-B1")
        self.assertEqual(row["overall_photo_url"], "", "a photo without both tags isn't linked to the dress")
        self.assertEqual(row["photo_links"].split(), [ALBUM + "/photo/SYNTH-B1"])
        self.assertEqual(row["retailer_product_url"], "https://retailer.example/p/synth style")
        self.assertEqual(list(row)[:12], ["inventory_number", "donation_batch", "style", "tagged_color", "us_size",
                                          "retail_id", "code128_value", "tag_photo_url", "tag_photo_taken",
                                          "overall_photo_url", "tag_qr_url", "review_note"])
        # The workbook is the primary file: Inventory tab (seven columns) and Metadata tab (every CSV value).
        self.assertEqual(built["primary_file"], built["workbook"])
        self.assertEqual(Path(built["workbook"]).name, "test-batch-inventory.xlsx")
        self.assertEqual(stat.S_IMODE(Path(built["workbook"]).stat().st_mode), 0o600)
        self.assertEqual((built["rows_to_check"], built["rows_without_flags"]), (0, 1))
        text = text_of(client.call("build_inventory_csv"))
        self.assertTrue(text.startswith("Inventory workbook (open this): "), text)
        self.assertIn("not a verification", text)
        sheets = read_xlsx(built["workbook"])
        self.assertEqual(sheets["Inventory"]["rows"], [
            ["Tag number", "Brand", "Style", "Tagged color", "US size", "Check", "Photo"],
            ["9001", sheets["Inventory"]["rows"][1][1], "SYNTH STYLE", "TEAL", "6", "No flags", "Tag photo"]])
        self.assertEqual(sheets["Inventory"]["links"], {"G2": ALBUM + "/photo/SYNTH-B1"})
        meta = sheets["Metadata"]["rows"]
        self.assertEqual(meta[0][3:], list(row))
        self.assertEqual(meta[1][3:], list(row.values()))
        self.assertEqual(meta[1][1], "")
        self.assertEqual(built["file"], str(path))  # the CSV API is unchanged
        # Links stay in the private file, never in what Claude is told.
        self.assertNotIn("photos.google.com/share", "".join(client.raw_stdout))

    def test_fetch_counts_first_run_resume_second_run_and_forced_retry(self):
        client = self.server()
        self.sync(client)
        self.do_photo(client, 1, photo_type="both_tags", decision="item", inventory_number="9001", role="tag", association="confirmed")
        self.ok(client.call("view_photo", {"position": 2}))
        self.ok(client.call("view_photo", {"position": 2}))  # seeing it again reuses the download
        client.close()
        self.assertEqual(self.fetches(), 2)

        resumed = self.server()  # a new Desktop session: photo 2 was viewed but never saved, so it's still to do
        self.sync(resumed)
        todo = self.ok(resumed.call("list_pending"))["structuredContent"]
        self.assertEqual([p["position"] for p in todo["photos"]], [2, 3, 4])
        for position in (2, 3, 4):
            self.do_photo(resumed, position, decision="no_inventory")
        self.assertEqual(self.fetches("SYNTH-B1"), 1)
        self.assertEqual(self.fetches("SYNTH-B2"), 1, "the cached download is reused across sessions")
        self.assertEqual(self.fetches(), 4)

        again = self.server()
        self.sync(again)
        self.assertEqual(self.ok(again.call("list_pending"))["structuredContent"]["pending_total"], 0)
        refused = again.call("view_photo", {"position": 3})
        self.assertTrue(refused["isError"])
        self.assertIn("already done", text_of(refused))
        self.assertEqual(self.fetches(), 4, "a second run makes no fetches")

        self.ok(again.call("view_photo", {"position": 3, "retry": True}))
        self.assertEqual(self.fetches(), 5, "a forced retry makes exactly one fetch")
        self.assertEqual(self.ok(again.call("list_pending"))["structuredContent"]["pending_total"], 1)

    def test_failed_download_stays_pending_and_is_retried(self):
        client = self.server(FAKE_BRIDGE_FAIL_ONCE="SYNTH-B2")
        self.sync(client)
        failed = client.call("view_photo", {"position": 2})
        self.assertTrue(failed["isError"])
        self.assertIn("stays on the to-do list", text_of(failed))
        todo = self.ok(client.call("list_pending"))["structuredContent"]
        self.assertIn(2, [p["position"] for p in todo["photos"]])
        entry = next(p for p in todo["photos"] if p["position"] == 2)
        self.assertEqual(entry["attempts"], 1)
        self.assertIn("TARGET_UNAVAILABLE", entry["last_error"])
        not_viewed = client.call("save_observation", {"position": 2, "decision": "no_inventory"})
        self.assertTrue(not_viewed["isError"], "can't mark a photo done without looking at it")
        self.do_photo(client, 2, decision="no_inventory")
        self.assertEqual(self.fetches("SYNTH-B2"), 2)

    def test_picture_failure_keeps_the_browsers_reason(self):
        client = self.server(FAKE_BRIDGE_FETCH_FAIL="SYNTH-B3", FAKE_BRIDGE_FETCH_REASON="the photo tile has no picture yet")
        self.sync(client)
        failed = client.call("view_photo", {"position": 3})
        self.assertTrue(failed["isError"])
        self.assertIn("IMAGE_UNAVAILABLE: the photo tile has no picture yet", text_of(failed))
        todo = self.ok(client.call("list_pending"))["structuredContent"]
        self.assertIn("no picture yet", next(p for p in todo["photos"] if p["position"] == 3)["last_error"])

    def test_picture_not_rendered_counts_as_failure(self):
        client = self.server(FAKE_BRIDGE_FETCH_FAIL="SYNTH-B3")
        self.sync(client)
        failed = client.call("view_photo", {"position": 3})
        self.assertTrue(failed["isError"])
        self.assertIn("IMAGE_UNAVAILABLE", text_of(failed))
        todo = self.ok(client.call("list_pending"))["structuredContent"]
        self.assertEqual(next(p for p in todo["photos"] if p["position"] == 3)["attempts"], 1)
        needs_person = self.ok(client.call("save_observation", {"position": 3, "decision": "needs_review",
                                                                "note": "picture never loads"}))
        self.assertEqual(needs_person["structuredContent"]["review"], 1)

    def test_fetch_passes_the_listed_link_unchanged(self):
        client = self.server()
        self.sync(client)
        self.ok(client.call("view_photo", {"position": 1}))
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        fetch = [c for c in calls if c["command"] == "run" and c["args"]["recipeId"] == "fetch-shared-album-photo"]
        self.assertEqual(fetch[0]["args"], {"tabId": 301, "adapterId": "google-photos",
                                            "recipeId": "fetch-shared-album-photo",
                                            "inputs": {"photo-url": ALBUM + "/photo/SYNTH-B1"}})

    def test_scrolled_listing_adds_photos_and_keeps_earlier_ones(self):
        self.sync(self.server())
        later = self.server("mcp-account-album-scrolled.json")
        result = self.sync(later)["structuredContent"]
        self.assertEqual((result["listed_now"], result["new"], result["known"]), (3, 2, 6))
        self.assertTrue(any("weren't in this listing" in n for n in result["notes"]))

    def test_sync_without_a_link_continues_the_album_in_progress(self):
        self.sync(self.server())
        again = self.server().call("sync_album", {})
        self.assertFalse(again["isError"], text_of(again))
        self.assertEqual(again["structuredContent"]["known"], 4)

    def test_conflicting_readings_are_flagged_not_overwritten(self):
        client = self.server()
        self.sync(client)
        self.do_photo(client, 1, photo_type="both_tags", inventory_number="9001", us_size="6")
        self.do_photo(client, 2, photo_type="both_tags", decision="item", item_key="inv-9001", us_size="8",
                      role="tag", association="confirmed")
        item = self.ok(client.call("review_batch"))["structuredContent"]["items"][0]
        self.assertEqual(item["us_size"], "6")
        self.assertEqual(item["conflicts"], ["us_size: '6' vs '8' (photo 2)"])
        self.ok(client.call("save_observation", {"position": 2, "photo_type": "both_tags", "decision": "item",
                                                 "item_key": "inv-9001", "us_size": "6", "role": "tag",
                                                 "association": "confirmed",
                                                 "corrected_by_volunteer": True}))
        item = self.ok(client.call("review_batch"))["structuredContent"]["items"][0]
        self.assertEqual(item["conflicts"], [])

    # ------------------------------------------------------------------ clear errors

    def test_bridge_without_google_photos_access_gives_the_next_step(self):
        client = self.server("mcp-no-adapters.json")
        result = client.call("sync_album", {"album_link": ALBUM})
        self.assertFalse(result["isError"], "a setup step is guidance, not a failure")
        # No Google Photos recipes installed at all: install them first, then allow the site.
        self.assertEqual(result["structuredContent"]["stage"], "recipes_missing")
        self.assertIn("Community catalog", text_of(result))
        self.assertIn("photos.google.com", text_of(result))
        self.assertTrue((self.data / "pending-album.json").exists(), "the album link is kept for later")
        self.assertFalse((self.data / "albums.json").exists())
        self.assertIn("recipes_missing", text_of(client.call("check_setup")))

    def test_no_album_tab_is_explained(self):
        result = self.server("mcp-no-album-tab.json").call("sync_album", {"album_link": ALBUM})
        self.assertTrue(result["isError"])
        self.assertIn("no Google Photos tab is open", text_of(result))

    def test_missing_fetch_recipe_is_explained(self):
        client = self.server("mcp-list-only-catalog.json")
        result = client.call("sync_album", {"album_link": ALBUM})
        self.assertEqual(result["structuredContent"]["stage"], "recipes_missing")
        self.assertIn("chrome://extensions", text_of(result))

    def test_missing_browser_recipes_program(self):
        result = self.server(BROWSER_RECIPES_BIN=str(self.tmp / "missing")).call("sync_album", {"album_link": ALBUM})
        self.assertTrue(result["isError"])
        self.assertIn("wasn't found", text_of(result))

    def test_bad_links_and_wrong_album(self):
        client = self.server()
        self.assertIn("isn't a Google Photos link",
                      text_of(client.call("sync_album", {"album_link": "https://example.com/x"})))
        wrong = client.call("sync_album", {"album_link": "https://photos.google.com/share/OTHER-ALBUM-Z"})
        self.assertTrue(wrong["isError"])
        self.assertIn("none shows this album", text_of(wrong))
        self.assertIn("No album yet", text_of(client.call("list_pending")))

    def test_build_before_any_items(self):
        client = self.server()
        self.sync(client)
        self.assertIn("No dresses recorded yet", text_of(client.call("build_inventory_csv")))

    # ------------------------------------------------------------------ enrichment contract

    def _one_item(self, client):
        self.sync(client)
        self.do_photo(client, 1, photo_type="both_tags", decision="item", inventory_number="9001", style="SYNTH", role="tag",
                      association="confirmed")

    def test_enrichment_cannot_change_observed_values(self):
        client = self.server(FAKE_ENRICH_MODE="mutate")
        self._one_item(client)
        built = self.ok(client.call("build_inventory_csv"))["structuredContent"]
        self.assertTrue(built["warnings"])
        with open(built["file"], newline="", encoding="utf-8") as handle:
            self.assertEqual(next(csv.DictReader(handle))["style"], "SYNTH")

    def test_enrichment_printing_cannot_corrupt_protocol(self):
        client = self.server(FAKE_ENRICH_MODE="print")
        self._one_item(client)
        self.ok(client.call("build_inventory_csv"))
        for line in client.raw_stdout:
            json.loads(line)
        self.assertIn("stray output", "".join(client.stderr))

    def test_slow_enrichment_reports_working_then_finishes(self):
        client = self.server(FAKE_ENRICH_MODE="slow", FAKE_ENRICH_SECONDS="2")
        self._one_item(client)
        first = self.ok(client.call("build_inventory_csv", {"wait_seconds": 0.2}, progress_token="p1"))
        self.assertEqual(first["structuredContent"]["status"], "working")
        done = self.ok(client.call("build_inventory_csv", {"wait_seconds": 20}))
        self.assertEqual(done["structuredContent"]["status"], "done")

    def test_enrichment_failure_is_an_error_with_the_observed_file(self):
        client = self.server(FAKE_ENRICH_MODE="raise")
        self._one_item(client)
        result = client.call("build_inventory_csv")
        self.assertTrue(result["isError"])
        self.assertIn("observed.csv", text_of(result))
        observed = self.ok(client.call("build_inventory_csv", {"enrich": False}))["structuredContent"]
        self.assertFalse(observed["enriched"])
        self.assertEqual(Path(observed["workbook"]).name, Path(observed["file"]).stem + ".xlsx")
        self.assertTrue(observed["workbook"].endswith("-observed.xlsx"))

    def test_private_files_and_folders(self):
        client = self.server()
        self._one_item(client)
        self.ok(client.call("build_inventory_csv"))
        for path in self.data.rglob("*"):
            mode = stat.S_IMODE(path.stat().st_mode)
            if path.is_dir():
                self.assertEqual(mode, 0o700, path)
            elif not path.name.endswith(("-wal", "-shm")):
                self.assertEqual(mode & 0o077, 0, path)


if __name__ == "__main__":
    unittest.main()
