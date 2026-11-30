"""Browser onboarding from inside Claude, with synthetic data only.

A fake home folder stands in for the volunteer's Mac (Chrome's Library folder, its profiles and
NativeMessagingHosts). The store identity comes from synthetic files. The last test runs the bundled
Browser Recipes connection program exactly as Chrome would (via the native-host launcher that
connect_browser installs), answers its native messages as a fake extension, and drives the MCP
server through check_setup -> sync_album (resuming the saved link) -> view_photo.
"""
import base64
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from mcp_support import FIXTURES, ROOT, TINY_JPEG, McpStdioClient, images_of, text_of

sys.path.insert(0, str(ROOT / "desktop" / "server"))
from fgm import onboarding  # noqa: E402

EXT_ID = "abcdefghijklmnopabcdefghijklmnop"  # synthetic, 32 letters a-p
STORE_URL = f"https://chromewebstore.google.com/detail/browser-recipes/{EXT_ID}"
ALBUM = "https://photos.google.com/share/SYNTH-ALBUM-C"
CHROME = Path("Library/Application Support/Google/Chrome")
HOST = "org.openhorizonlabs.tab_recipes"


def identity(path, **changes):
    data = {"status": "published", "chrome_web_store_id": EXT_ID, "chrome_web_store_url": STORE_URL,
            "native_host_name": HOST, "minimum_extension_version": None}
    data.update(changes)
    path.write_text(json.dumps(data))
    return path


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.identity = identity(self.tmp / "identity.json")
        self.runtime = Path(tempfile.mkdtemp(prefix="fgm-rt-"))
        self.env = {"HOME": str(self.home), "FGM_TEST_PLATFORM": "darwin", "FGM_STORE_IDENTITY": str(self.identity),
                    "XDG_RUNTIME_DIR": str(self.runtime), "FGM_DATA_DIR": str(self.tmp / "inventory")}
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.runtime, ignore_errors=True)

    def chrome(self, profiles=("Default",), with_extension=("Default",)):
        base = self.home / CHROME
        for folder in profiles:
            (base / folder).mkdir(parents=True, exist_ok=True)
        info = {f: {"name": "Volunteer" if f == "Default" else f"Person {f[-1]}"} for f in profiles}
        (base / "Local State").write_text(json.dumps({"profile": {"info_cache": info}}))
        for folder in with_extension:
            version = base / folder / "Extensions" / EXT_ID / "1.2.0_0"
            version.mkdir(parents=True)
            (version / "manifest.json").write_text('{"name": "Browser Recipes"}')
        return base

    def server(self):
        client = McpStdioClient(env=self.env)
        client.initialize()
        self.clients.append(client)
        return client


class IdentityTest(Fixture):
    def test_published_identity(self):
        ident = onboarding.identity()
        self.assertTrue(ident["published"])
        self.assertEqual((ident["extension_id"], ident["store_url"]), (EXT_ID, STORE_URL))

    def test_only_real_store_ids_are_accepted(self):
        for changes in ({"status": "pending"}, {"status": "in_review"}, {"chrome_web_store_id": "*"},
                        {"chrome_web_store_id": "ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"},
                        {"chrome_web_store_id": "abcdefghijklmnopabcdefghijklmnoq"},
                        {"chrome_web_store_url": "https://example.com/" + EXT_ID},
                        {"chrome_web_store_url": STORE_URL.replace(EXT_ID, "p" * 32)},
                        {"native_host_name": ""}):
            identity(self.identity, **changes)
            ident = onboarding.identity()
            self.assertFalse(ident["published"], changes)
            self.assertIsNone(ident["extension_id"], changes)
            self.assertIsNone(ident["store_url"], changes)

    def test_shipped_identity_is_gated_until_the_listing_is_published(self):
        path = ROOT / "desktop" / "store-identity.json"
        shipped = json.loads(path.read_text())
        self.assertEqual(shipped["native_host_name"], HOST)
        ext_id = shipped["chrome_web_store_id"]
        if ext_id is not None:  # a store-issued draft ID may be recorded before publication
            self.assertRegex(ext_id, onboarding.EXTENSION_ID)
            self.assertEqual(onboarding.STORE_URL.match(shipped["chrome_web_store_url"]).group(1), ext_id)
        with mock.patch.dict(os.environ, {"FGM_STORE_IDENTITY": str(path)}):
            ident = onboarding.identity()
        if shipped["status"] != "published":
            self.assertFalse(ident["published"])
            self.assertIsNone(ident["extension_id"], "an unpublished ID must not reach onboarding")
            self.assertIsNone(ident["store_url"], "an unpublished store link must not reach the volunteer")


class StagesTest(Fixture):
    def stage(self):
        return onboarding.assess(None)

    def test_publisher_pending_is_a_clear_hard_stop(self):
        # Before the store issues an ID, after it issues one for a draft, and while the listing is in review.
        for changes in ({"status": "pending", "chrome_web_store_id": None, "chrome_web_store_url": None},
                        {"status": "pending"}, {"status": "in_review"}):
            identity(self.identity, **changes)
            self.chrome()
            result = self.stage()
            self.assertEqual((result["stage"], result["blocker"], result["store_url"]),
                             ("publisher_pending", True, None), changes)
            with self.assertRaises(onboarding.SetupError) as caught:
                onboarding.plan()
            self.assertIn("isn't available from the Chrome Web Store yet", str(caught.exception))
            self.assertNotIn(EXT_ID, json.dumps(result))
            shutil.rmtree(self.home / CHROME)

    def test_fresh_mac_without_chrome(self):
        self.assertEqual(self.stage()["stage"], "chrome_missing")

    def test_chrome_without_the_extension_gets_the_store_link(self):
        self.chrome(with_extension=())
        result = self.stage()
        self.assertEqual(result["stage"], "extension_missing")
        self.assertIn(STORE_URL, result["steps"][0])

    def test_unpacked_or_other_ids_dont_count(self):
        base = self.chrome(with_extension=())
        (base / "Default" / "Extensions" / ("p" * 32) / "1.0.0_0").mkdir(parents=True)
        (base / "Default" / "Extensions" / ("p" * 32) / "1.0.0_0" / "manifest.json").write_text("{}")
        self.assertEqual(self.stage()["stage"], "extension_missing")

    def test_installed_extension_needs_consent_to_connect(self):
        self.chrome(profiles=("Default", "Profile 2"), with_extension=("Profile 2",))
        result = self.stage()
        self.assertEqual(result["stage"], "connection_missing")
        self.assertTrue(result["consent_needed"])
        steps = onboarding.plan()
        self.assertEqual(steps["profiles"], [{"name": "Person 2", "extension_version": "1.2.0_0"}])
        self.assertEqual(steps["allowed_extension"], f"chrome-extension://{EXT_ID}/")
        self.assertFalse((self.home / CHROME / "NativeMessagingHosts").exists(), "planning writes nothing")

    def test_connect_writes_exactly_one_manifest_for_the_store_id(self):
        base = self.chrome()
        done = onboarding.connect()
        manifest = json.loads((base / "NativeMessagingHosts" / f"{HOST}.json").read_text())
        self.assertEqual(manifest["allowed_origins"], [f"chrome-extension://{EXT_ID}/"])
        self.assertEqual(manifest["name"], HOST)
        self.assertEqual(manifest["type"], "stdio")
        launcher = Path(manifest["path"])
        self.assertTrue(launcher.is_relative_to(self.home) if hasattr(launcher, "is_relative_to")
                        else str(launcher).startswith(str(self.home)))
        self.assertTrue(os.access(launcher, os.X_OK))
        folder = launcher.parent
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for name in onboarding.HOST_FILES:
            self.assertEqual((folder / name).read_bytes(), (onboarding.VENDOR / name).read_bytes())
        self.assertIsNone(done["backup"])
        self.assertEqual(self.stage()["stage"], "connection_off", "connected but not switched on yet")
        self.assertIn("Allow programs on this computer", self.stage()["steps"][0])
        # Nothing else under Chrome's folder was created or changed.
        written = sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file())
        self.assertEqual(written, ["Default/Extensions/" + EXT_ID + "/1.2.0_0/manifest.json", "Local State",
                                   f"NativeMessagingHosts/{HOST}.json"])

    def test_existing_connection_file_is_backed_up_and_reconnect_is_idempotent(self):
        base = self.chrome()
        hosts = base / "NativeMessagingHosts"
        hosts.mkdir()
        (hosts / f"{HOST}.json").write_text('{"name": "%s", "path": "/elsewhere", "allowed_origins": '
                                            '["chrome-extension://%s/"]}' % (HOST, "p" * 32))
        self.assertTrue(onboarding.plan()["replaces_existing"])
        done = onboarding.connect()
        self.assertIn("/elsewhere", Path(done["backup"]).read_text())
        self.assertIsNone(onboarding.connect()["backup"], "same content: no new backup")
        self.assertTrue(onboarding.plan()["already_current"])

    def test_extension_update_marks_the_connection_outdated(self):
        self.chrome()
        onboarding.connect()
        version_file = onboarding.connection_dir() / "VERSION.json"
        data = json.loads(version_file.read_text())
        data["fingerprint"] = "from-an-older-extension"
        version_file.write_text(json.dumps(data))
        result = self.stage()
        self.assertEqual(result["stage"], "connection_outdated")
        self.assertTrue(result["consent_needed"])

    def test_identity_change_requires_reconnect(self):
        self.chrome()
        onboarding.connect()
        other = "p" * 32
        identity(self.identity, chrome_web_store_id=other, chrome_web_store_url=STORE_URL.replace(EXT_ID, other))
        base = self.home / CHROME
        (base / "Default" / "Extensions" / other / "2.0.0_0").mkdir(parents=True)
        (base / "Default" / "Extensions" / other / "2.0.0_0" / "manifest.json").write_text("{}")
        self.assertEqual(self.stage()["stage"], "connection_outdated")


class WindowsSetupTest(Fixture):
    """The same setup on Windows: Chrome under %LOCALAPPDATA%, the connection found through the registry."""

    def setUp(self):
        super().setUp()
        self.local = self.tmp / "AppData" / "Local"
        self.registry = self.tmp / "registry.json"
        extra = {"FGM_TEST_PLATFORM": "win32", "LOCALAPPDATA": str(self.local), "FGM_TEST_REGISTRY": str(self.registry),
                 # A runner (or a developer's PC) may have Chrome installed: look only in the fake folders.
                 "PROGRAMFILES": str(self.tmp / "Program Files"), "PROGRAMFILES(X86)": str(self.tmp / "Program Files (x86)"),
                 "USERPROFILE": str(self.home)}  # what Python's home folder is on real Windows
        self.env.update(extra)
        patch = mock.patch.dict(os.environ, extra)
        patch.start()
        self.addCleanup(patch.stop)

    def chrome(self, profiles=("Default",), with_extension=("Default",)):
        base = self.local / "Google" / "Chrome" / "User Data"
        for folder in profiles:
            (base / folder).mkdir(parents=True, exist_ok=True)
        (base / "Local State").write_text(json.dumps({"profile": {"info_cache": {f: {"name": f} for f in profiles}}}))
        for folder in with_extension:
            version = base / folder / "Extensions" / EXT_ID / "1.2.0_0"
            version.mkdir(parents=True)
            (version / "manifest.json").write_text("{}")
        return base

    def stage(self):
        return onboarding.assess(None)

    def registered(self):
        data = json.loads(self.registry.read_text()) if self.registry.exists() else {}
        return data.get("Software\\Google\\Chrome\\NativeMessagingHosts\\" + HOST)

    def test_stages_on_windows(self):
        self.assertEqual(self.stage()["stage"], "chrome_missing")
        self.chrome(with_extension=())
        self.assertEqual(self.stage()["stage"], "extension_missing")

    def test_connect_writes_the_manifest_and_one_registry_entry(self):
        base = self.chrome()
        steps = onboarding.plan()
        self.assertEqual(steps["registry_key"], "HKEY_CURRENT_USER\\Software\\Google\\Chrome\\NativeMessagingHosts\\" + HOST)
        self.assertIn("Windows user settings", onboarding.describe(steps))
        self.assertIsNone(self.registered(), "planning writes nothing")
        onboarding.connect()
        folder = self.home / ".fairy-goodmothers" / "browser-connection"  # outside AppData
        self.assertEqual(Path(self.registered()), folder / f"{HOST}.json")
        manifest = json.loads((folder / f"{HOST}.json").read_text())
        self.assertEqual(manifest["allowed_origins"], [f"chrome-extension://{EXT_ID}/"])
        self.assertEqual(Path(manifest["path"]), folder / "native-host.bat")
        launcher = (folder / "native-host.bat").read_text()
        self.assertTrue(launcher.startswith("@echo off"))
        self.assertIn('set "LOCALAPPDATA=' + str(self.home / ".fairy-goodmothers" / "bridge") + '"', launcher)
        self.assertFalse((folder / "Connect Browser Recipes to Claude.reg").exists(), "not packaged: registry written")
        self.assertIn('"' + str(folder / "browser-recipes") + '" %*', launcher)
        self.assertFalse((base / "NativeMessagingHosts").exists(), "nothing is written under Chrome's folder")
        self.assertEqual(self.stage()["stage"], "connection_off")
        self.assertTrue(onboarding.plan()["already_current"])

    def test_another_programs_registration_is_backed_up_and_replaced(self):
        self.chrome()
        other = self.tmp / "elsewhere.json"
        other.write_text(json.dumps({"name": HOST, "path": "C:/other/host.exe",
                                     "allowed_origins": [f"chrome-extension://{'p' * 32}/"]}))
        self.registry.write_text(json.dumps({"Software\\Google\\Chrome\\NativeMessagingHosts\\" + HOST: str(other)}))
        self.assertEqual(self.stage()["stage"], "connection_missing")
        self.assertTrue(onboarding.plan()["replaces_existing"])
        done = onboarding.connect()
        backup = json.loads(Path(done["backup"]).read_text())
        self.assertEqual(backup["registered_manifest"], str(other))
        self.assertIn("C:/other/host.exe", backup["content"])
        self.assertTrue(other.exists(), "the other program's file is left alone")
        self.assertNotEqual(Path(self.registered()), other)

    def test_connection_needs_redoing_only_when_its_python_is_gone(self):
        self.chrome()
        onboarding.connect()
        self.assertTrue(onboarding.launcher_python())
        self.assertEqual(self.stage()["stage"], "connection_off")
        launcher = onboarding.launcher_path()
        launcher.write_text(launcher.read_text().replace(sys.executable, str(self.tmp / "gone" / "python.exe")))
        self.assertEqual(onboarding.launcher_python(), str(self.tmp / "gone" / "python.exe"))
        self.assertEqual(self.stage()["stage"], "connection_outdated")

    def test_packaged_claude_gets_a_registration_file_to_double_click(self):
        self.chrome()
        with mock.patch.dict(os.environ, {"FGM_TEST_PACKAGED": "1"}):
            steps = onboarding.plan()
            self.assertIn("double-click", onboarding.describe(steps))
            onboarding.connect()
            self.assertIsNone(self.registered(), "a packaged Claude's registry writes would stay private: none made")
            folder = self.home / ".fairy-goodmothers" / "browser-connection"
            reg = (folder / "Connect Browser Recipes to Claude.reg").read_bytes()
            self.assertTrue(reg.startswith(b"\xff\xfe"), "UTF-16 with a byte-order mark, as regedit expects")
            text = reg.decode("utf-16")
            self.assertTrue(text.startswith("Windows Registry Editor Version 5.00\r\n"))
            self.assertIn("[HKEY_CURRENT_USER\\Software\\Google\\Chrome\\NativeMessagingHosts\\" + HOST + "]", text)
            self.assertIn('@="' + str(folder / f"{HOST}.json").replace("\\", "\\\\") + '"', text)
            # Its own registry view can't tell whether she double-clicked, so it relies on the files and asks.
            result = self.stage()
            self.assertEqual(result["stage"], "connection_off")
            self.assertIn("double-click", result["steps"][0])

    def test_redirected_appdata_is_detected_by_where_a_test_file_lands(self):
        local = self.tmp / "AppData" / "Local"
        self.assertFalse(onboarding.appdata_redirected(local, probe_name="probe-1"), "lands where written")
        copy = local / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Local" / "Fairy Goodmothers" / "probe-2"
        copy.parent.mkdir(parents=True)
        copy.write_text("probe")  # as Windows would put it for a packaged Claude
        self.assertTrue(onboarding.appdata_redirected(local, probe_name="probe-2"))
        self.assertFalse((local / "Fairy Goodmothers" / "probe-2").exists(), "the test file is removed")

    def test_packaged_connection_whose_python_is_in_appdata_is_redone(self):
        self.chrome()
        with mock.patch.dict(os.environ, {"FGM_TEST_PACKAGED": "1", "APPDATA": str(self.tmp / "AppData" / "Roaming")}):
            onboarding.connect()
            self.assertEqual(self.stage()["stage"], "connection_off")
            hidden = self.tmp / "AppData" / "Roaming" / "uv" / "python" / "python.exe"
            hidden.parent.mkdir(parents=True)
            hidden.write_text("")
            launcher = onboarding.launcher_path()
            launcher.write_text(launcher.read_text().replace(sys.executable, str(hidden)))
            self.assertEqual(self.stage()["stage"], "connection_outdated", "Chrome can't see a Python in AppData")
            with mock.patch.object(onboarding, "_python", return_value=str(hidden)):
                with self.assertRaisesRegex(onboarding.SetupError, "inside AppData"):
                    onboarding.plan()

    def test_launcher_escapes_percent_signs(self):
        text = onboarding.launcher_text("C:/Py 100%/python.exe", "C:/x/browser-recipes")
        self.assertIn('"C:/Py 100%%/python.exe"', text)


class SwitchFromPluginServerTest(Fixture):
    """Moving from the Cowork plugin's own server (up to 0.3.8) to the Desktop extension keeps everything."""

    def stage(self):
        return onboarding.assess(None)

    def test_extension_default_folder_continues_earlier_progress(self):
        from fgm import intake
        earlier = self.home / "Documents" / "Fairy Goodmothers"
        earlier.mkdir(parents=True)
        (earlier / "intake.sqlite3").write_bytes(b"")
        fresh = self.tmp / "OneDrive" / "Documents" / "Fairy Goodmothers"  # Claude's Documents, elsewhere
        with mock.patch.dict(os.environ, {"FGM_DATA_DIR": str(fresh)}):
            self.assertEqual(intake.data_dir(), earlier)
            client = McpStdioClient(env={**self.env, "FGM_DATA_DIR": str(fresh)})
            self.clients.append(client)
            client.initialize()
            setup = client.call("check_setup")
            self.assertIn("Using the progress already saved in", text_of(setup))
            self.assertEqual(setup["structuredContent"]["inventory_folder"], str(earlier))
        (fresh / "intake.sqlite3").parent.mkdir(parents=True)
        (fresh / "intake.sqlite3").write_bytes(b"")
        with mock.patch.dict(os.environ, {"FGM_DATA_DIR": str(fresh)}):
            self.assertEqual(intake.data_dir(), fresh, "a folder with its own progress is used as is")
        chosen = self.tmp / "My dresses"
        with mock.patch.dict(os.environ, {"FGM_DATA_DIR": str(chosen)}):
            self.assertEqual(intake.data_dir(), chosen, "a folder she named herself is never second-guessed")

    def test_connection_carries_over_until_its_python_is_gone(self):
        self.chrome()
        onboarding.connect()
        self.assertEqual(self.stage()["stage"], "connection_off", "same connection: nothing to redo")
        launcher = onboarding.launcher_path()
        launcher.write_text(launcher.read_text().replace(sys.executable, str(self.tmp / "gone" / "python3")))
        self.assertEqual(self.stage()["stage"], "connection_outdated", "its Python was removed: reconnect")


class ConversationTest(Fixture):
    """The volunteer's path through the tools, starting with just the album link."""

    def test_album_link_first_then_store_link_then_consent(self):
        self.chrome(with_extension=())
        client = self.server()
        first = client.call("sync_album", {"album_link": ALBUM})
        self.assertFalse(first["isError"])
        self.assertEqual(first["structuredContent"]["stage"], "extension_missing")
        self.assertIn(STORE_URL, text_of(first))
        self.assertTrue((self.tmp / "inventory" / "pending-album.json").exists())

        version = self.home / CHROME / "Default" / "Extensions" / EXT_ID / "1.2.0_0"
        version.mkdir(parents=True)
        (version / "manifest.json").write_text("{}")
        setup = client.call("check_setup")
        self.assertEqual(setup["structuredContent"]["browser"]["stage"], "connection_missing")
        self.assertTrue(setup["structuredContent"]["saved_album_link"])

        asked = client.call("connect_browser")
        self.assertEqual(asked["structuredContent"]["status"], "needs_consent")
        self.assertIn("With your OK", text_of(asked))
        self.assertFalse((self.home / CHROME / "NativeMessagingHosts").exists())
        done = client.call("connect_browser", {"confirm": True})
        self.assertEqual(done["structuredContent"]["status"], "connected")
        self.assertIn("Allow programs on this computer", text_of(done))
        self.assertEqual(client.call("check_setup")["structuredContent"]["browser"]["stage"], "connection_off")

    def test_publisher_pending_keeps_the_link_and_stops(self):
        identity(self.identity, status="pending", chrome_web_store_id=None, chrome_web_store_url=None)
        client = self.server()
        result = client.call("sync_album", {"album_link": ALBUM})
        self.assertTrue(result["isError"])
        self.assertIn("isn't available from the Chrome Web Store yet", text_of(result))
        self.assertNotIn("chromewebstore", text_of(result))
        self.assertTrue((self.tmp / "inventory" / "pending-album.json").exists())
        refused = client.call("connect_browser", {"confirm": True})
        self.assertTrue(refused["isError"])
        self.assertFalse((self.home / CHROME / "NativeMessagingHosts").exists())

    def test_sheet_directions_are_editable(self):
        client = self.server()
        first = client.call("sheet_directions")
        path = Path(first["structuredContent"]["directions_file"])
        self.assertTrue(first["structuredContent"]["created"])
        self.assertIn("Size: column B, written \"Size (B)\"", text_of(first))
        self.assertIn("Are dress numbers ever reused", text_of(first))
        path.write_text("# Our sheet\nUse tab 'Spring'.\n")
        again = client.call("sheet_directions")
        self.assertFalse(again["structuredContent"]["created"])
        self.assertIn("Use tab 'Spring'.", text_of(again))


class FakeExtension:
    """Plays Chrome + the Browser Recipes extension: starts the native host and answers its messages."""

    HEADER = struct.Struct("=I")

    def __init__(self, launcher, env):
        self.proc = subprocess.Popen([str(launcher), f"chrome-extension://{EXT_ID}/"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.requests = []
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            header = self.proc.stdout.read(4)
            if len(header) < 4:
                return
            body = json.loads(self.proc.stdout.read(self.HEADER.unpack(header)[0]))
            self.requests.append(body)
            self._send({"id": body["id"], "result": self._answer(body["command"], body["args"])})

    def _send(self, value):
        data = json.dumps(value).encode()
        self.proc.stdin.write(self.HEADER.pack(len(data)) + data)
        self.proc.stdin.flush()

    @staticmethod
    def _answer(command, args):
        if command == "catalog":
            return [{"id": "google-photos", "recipes": [{"id": "list-shared-album-photos"},
                                                        {"id": "fetch-shared-album-photo"}]}]
        if command == "tabs":
            return [{"tabId": 7, "adapterIds": ["google-photos"]}]
        if args.get("recipeId") == "list-shared-album-photos":
            return {"outputs": {"photos": [{"attributes": {
                "href": f"{ALBUM}/photo/SYNTH-C{n}", "aria-label": f"Photo - Jan 3, 2026, 9:0{n}:00 AM"}}
                for n in (1, 2)]}}
        return {"outputs": {"image": {"kind": "file", "mimeType": "image/jpeg",
                                      "base64": base64.b64encode(TINY_JPEG).decode()}}}

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        for stream in (self.proc.stdout, self.proc.stderr):
            stream.close()


class BundledConnectionTest(Fixture):
    def test_bundled_host_and_client_carry_a_whole_session(self):
        self.chrome()
        client = self.server()
        self.assertEqual(client.call("sync_album", {"album_link": ALBUM})["structuredContent"]["stage"],
                         "connection_missing")
        self.assertEqual(client.call("connect_browser", {"confirm": True})["structuredContent"]["status"], "connected")
        launcher = onboarding.launcher_path()
        # The volunteer switches the connection on: Chrome starts the program the manifest names.
        extension = FakeExtension(launcher, {**os.environ, **self.env, "PATH": "/usr/bin:/bin"})
        self.addCleanup(extension.close)
        for _ in range(100):
            if (self.runtime / "tab-recipes" / "bridge.sock").exists():
                break
            threading.Event().wait(0.05)
        setup = client.call("check_setup")
        self.assertEqual(setup["structuredContent"]["browser"]["stage"], "ready", text_of(setup))
        self.assertIn("album link is saved", text_of(setup))
        synced = client.call("sync_album")  # resumes with the link given before setup
        self.assertFalse(synced["isError"], text_of(synced))
        self.assertEqual(synced["structuredContent"]["listed_now"], 2)
        shown = client.call("view_photo", {"position": 1})
        self.assertFalse(shown["isError"], text_of(shown))
        self.assertEqual(len(images_of(shown)), 1)
        fetches = [r for r in extension.requests if r["args"].get("recipeId") == "fetch-shared-album-photo"]
        self.assertEqual(len(fetches), 1)
        self.assertEqual(fetches[0]["args"]["inputs"], {"photo-url": f"{ALBUM}/photo/SYNTH-C1"})
        self.assertFalse((self.tmp / "inventory" / "pending-album.json").exists(), "saved link used up")


@unittest.skipUnless(sys.platform == "win32", "needs real Windows: registry, .bat launcher, named pipes")
class RealWindowsTest(unittest.TestCase):
    """On Windows only: connect_browser writes a real per-user registry entry and a .bat launcher; a simulated
    extension starts the bundled host through that launcher, and the server talks to it over its named pipe."""

    HOST = "org.example.fgm_windows_test"  # a test-only connection name, so a real one is never touched

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.local = self.tmp / "AppData" / "Local"
        self.identity = identity(self.tmp / "identity.json", native_host_name=self.HOST)
        self.env = {"LOCALAPPDATA": str(self.local), "FGM_STORE_IDENTITY": str(self.identity),
                    "FGM_DATA_DIR": str(self.tmp / "inventory"), "USERPROFILE": str(self.tmp / "home")}
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(self._remove_key)
        base = self.local / "Google" / "Chrome" / "User Data" / "Default" / "Extensions" / EXT_ID / "1.2.0_0"
        base.mkdir(parents=True)
        (base / "manifest.json").write_text("{}")

    def _remove_key(self):
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, onboarding.registry_key(self.HOST))
        except OSError:
            pass

    def test_bundled_client_fails_fast_without_a_connection(self):
        from fgm import bridge
        try:
            done = subprocess.run(bridge.find_cli() + ["catalog", "{}"], capture_output=True, text=True,
                                  timeout=30, env={**os.environ, **self.env}, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as error:
            self.fail(f"the client hung with nothing listening: {error.stdout!r} {error.stderr!r}")
        self.assertIn("Bridge disconnected", done.stdout + done.stderr)

    def test_registry_launcher_and_pipe_carry_a_session(self):
        self._session()

    def test_packaged_claude_registration_file_carries_a_session(self):
        # As under a packaged Claude: setup saves a .reg file instead of writing the registry; `reg import` does
        # what her double-click does, outside the package.
        self.env["FGM_TEST_PACKAGED"] = "1"
        self._session(register=lambda: subprocess.run(
            ["reg", "import", str(Path(self.env["USERPROFILE"]) / ".fairy-goodmothers" / "browser-connection"
                                  / "Connect Browser Recipes to Claude.reg")], check=True, capture_output=True))

    def _session(self, register=None):
        import winreg
        client = McpStdioClient(env=self.env)
        self.addCleanup(client.close)
        client.initialize()
        try:
            first = client.call("sync_album", {"album_link": ALBUM})
        except Exception:  # noqa: BLE001 — show what the server said while it hung
            self.fail("sync_album didn't answer; server stderr:\n" + "".join(client.stderr[-40:]))
        self.assertEqual(first["structuredContent"]["stage"], "connection_missing", text_of(first))
        connected = client.call("connect_browser", {"confirm": True})
        self.assertEqual(connected["structuredContent"]["status"], "connected", text_of(connected))
        if register:
            register()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, onboarding.registry_key(self.HOST)) as key:
            registered = Path(winreg.QueryValueEx(key, "")[0])
        manifest = json.loads(registered.read_text())
        self.assertEqual(Path(manifest["path"]).name, "native-host.bat")
        extension = FakeExtension(Path(manifest["path"]), {**os.environ, **self.env})
        self.addCleanup(extension.close)
        stage = None
        for _ in range(100):
            stage = client.call("check_setup")["structuredContent"]["browser"]["stage"]
            if stage == "ready":
                break
            threading.Event().wait(0.1)
        self.assertEqual(stage, "ready")
        synced = client.call("sync_album")
        self.assertFalse(synced["isError"], text_of(synced))
        self.assertEqual(synced["structuredContent"]["listed_now"], 2)
        shown = client.call("view_photo", {"position": 1})
        self.assertFalse(shown["isError"], text_of(shown))
        self.assertEqual(len(images_of(shown)), 1)


class VendoredBridgeTest(unittest.TestCase):
    def test_vendored_files_match_the_recorded_upstream_hashes(self):
        import hashlib
        vendor = ROOT / "desktop" / "server" / "vendor" / "browser_recipes"
        record = json.loads((vendor / "VENDOR.json").read_text())
        self.assertEqual(record["license"], "Apache-2.0")
        self.assertFalse(record["modified"])
        self.assertEqual(record["native_host_name"], HOST)
        for name, digest in record["sha256"].items():
            self.assertEqual(hashlib.sha256((vendor / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual(sorted(record["sha256"]), sorted(p.name for p in vendor.iterdir()
                                                          if p.is_file() and p.name != "VENDOR.json"))


if __name__ == "__main__":
    unittest.main()
