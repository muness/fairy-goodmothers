"""Browser setup from inside the Claude conversation: find where the volunteer is, say the next step, connect.

The normal path has two installs, both done the usual way by the volunteer:
  1. This Claude Desktop extension (double-click the .mcpb).
  2. Browser Recipes from the Chrome Web Store (click the link Claude gives, then "Add to Chrome").
Everything in between is handled here, with the volunteer's consent:
  - connect(): copies the bundled Browser Recipes connection program (the native messaging host,
    vendor/browser_recipes, upstream commit in VENDOR.json) to a stable folder and adds Chrome's
    native messaging manifest for it, allowing exactly the store-issued extension ID. Nothing in
    Chrome's settings or the extension's settings is touched; the volunteer turns things on herself.
  - assess(): works out the current stage (publisher pending, Chrome missing, extension missing,
    connection missing/outdated, connection off, Google Photos access missing, ready) and the steps.

The store identity comes only from store-identity.json, filled in by the publisher. Until it says
"published" with a real 32-letter Chrome Web Store ID, setup hard-fails with "publisher pending".
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
from pathlib import Path

from . import bridge

HERE = Path(__file__).resolve().parent
VENDOR = HERE.parent / "vendor" / "browser_recipes"
HOST_FILES = ("browser_recipes.py", "bridge_transport.py", "browser-recipes")
EXTENSION_ID = re.compile(r"^[a-p]{32}$")
STORE_URL = re.compile(r"^https://chromewebstore\.google\.com/detail/(?:[A-Za-z0-9._%-]+/)?([a-p]{32})/?$")
STATUSES = ("pending", "in_review", "published")
CHROME = {
    "darwin": {"data": "Library/Application Support/Google/Chrome",
               "apps": ("/Applications/Google Chrome.app", "~/Applications/Google Chrome.app")},
    "linux": {"data": ".config/google-chrome", "apps": ()},
    # Windows: under %LOCALAPPDATA%, and Chrome finds the connection through the registry, not a folder.
    "win32": {"data": "Google/Chrome/User Data", "apps": ()},
}
CONNECTION_DIR = {"darwin": "Library/Application Support/Fairy Goodmothers/browser-connection",
                  "linux": ".local/share/fairy-goodmothers/browser-connection"}
WINDOWS_HOSTS_KEY = r"Software\Google\Chrome\NativeMessagingHosts"


class SetupError(Exception):
    pass


def platform():
    return os.environ.get("FGM_TEST_PLATFORM") or ("darwin" if sys.platform == "darwin" else sys.platform)


def home():
    return Path(os.path.expanduser("~"))


def windows():
    return platform() == "win32"


_PACKAGED = None


def packaged():
    """True when this process runs inside a packaged (MSIX) app's container, such as Claude for Windows installed
    as a package. Windows then keeps its writes to AppData and to the registry in a private copy that Chrome never
    sees, so the connection has to live elsewhere and be registered from outside the container.

    The package API alone isn't enough: on a volunteer's PC the tools had no package identity of their own, yet
    their AppData and registry writes were redirected. So it also writes a small test file to AppData and looks for
    it in the package's private copy (%LOCALAPPDATA%\\Packages\\<package>\\LocalCache), as Claude itself does.
    """
    global _PACKAGED
    flag = os.environ.get("FGM_TEST_PACKAGED")
    if flag is not None:
        return flag == "1"
    if sys.platform != "win32":
        return False
    if _PACKAGED is None:
        _PACKAGED = _package_identity() or appdata_redirected(local_appdata())
    return _PACKAGED


def _package_identity():
    import ctypes
    length = ctypes.c_uint32(0)
    try:
        result = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
    except (AttributeError, OSError):
        return False
    return result != 15700  # APPMODEL_ERROR_NO_PACKAGE


def appdata_redirected(local, probe_name=None):
    """True when a file written under `local` (LOCALAPPDATA) lands in some package's LocalCache copy instead."""
    name = probe_name or f".probe-{os.getpid()}-{time.time_ns()}"
    probe = local / "Fairy Goodmothers" / name
    try:
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("probe", encoding="utf-8")
    except OSError:
        return False
    try:
        packages = local / "Packages"
        return packages.is_dir() and any((package / "LocalCache" / "Local" / "Fairy Goodmothers" / name).exists()
                                         for package in packages.iterdir())
    except OSError:
        return False
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def under_appdata(path):
    """Windows: whether a path is inside AppData, which a packaged Claude redirects."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    roots = [os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")]
    for root in filter(None, roots):
        try:
            resolved.relative_to(Path(root).resolve())
            return True
        except ValueError:
            continue
    return False


def local_appdata():
    return Path(os.environ.get("LOCALAPPDATA") or home() / "AppData" / "Local")


def registry_key(host_name):
    return WINDOWS_HOSTS_KEY + "\\" + host_name


def registered_manifest(host_name):
    """Windows: the manifest file Chrome's per-user registry entry names for this connection, or None."""
    fake = os.environ.get("FGM_TEST_REGISTRY")
    if fake:
        try:
            return json.loads(Path(fake).read_text(encoding="utf-8")).get(registry_key(host_name))
        except (OSError, ValueError):
            return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_key(host_name)) as key:
            return winreg.QueryValueEx(key, "")[0] or None
    except OSError:
        return None


def register_manifest(host_name, path):
    """Windows: point Chrome's per-user registry entry for this connection at the manifest. No admin rights."""
    fake = os.environ.get("FGM_TEST_REGISTRY")
    if fake:
        try:
            data = json.loads(Path(fake).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data[registry_key(host_name)] = str(path)
        Path(fake).write_text(json.dumps(data), encoding="utf-8")
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, registry_key(host_name)) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(path))


# --------------------------------------------------------------------------- store identity

def identity_path():
    override = os.environ.get("FGM_STORE_IDENTITY")
    if override:
        return Path(override)
    return HERE.parent.parent / "store-identity.json"


def identity():
    """Load and validate the publisher's store identity. Never guesses or falls back to another ID."""
    try:
        data = json.loads(identity_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    status = data.get("status") if data.get("status") in STATUSES else "pending"
    ext_id, url = data.get("chrome_web_store_id"), data.get("chrome_web_store_url")
    host = data.get("native_host_name") or ""
    problems = []
    if status == "published":
        if not (isinstance(ext_id, str) and EXTENSION_ID.match(ext_id)):
            problems.append("the store ID isn't a 32-letter Chrome Web Store ID")
        match = STORE_URL.match(url or "")
        if not match or match.group(1) != ext_id:
            problems.append("the store link isn't a Chrome Web Store link for that ID")
        if not re.match(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$", host):
            problems.append("the connection name is missing")
    published = status == "published" and not problems
    return {"status": status, "published": published, "extension_id": ext_id if published else None,
            "store_url": url if published else None, "host_name": host or "org.openhorizonlabs.tab_recipes",
            "minimum_version": data.get("minimum_extension_version"), "problems": problems}


PUBLISHER_PENDING = ("Browser Recipes isn't available from the Chrome Web Store yet: its publisher is still "
                     "getting the listing approved. Until then I can't give you a link to install it or connect "
                     "Claude to Chrome. Nothing is wrong on your computer, and your album link is saved, so we "
                     "can pick up right here once it's available.")


# --------------------------------------------------------------------------- Chrome and its profiles

def chrome_dir():
    entry = CHROME.get(platform())
    if not entry:
        return None
    return (local_appdata() if windows() else home()) / entry["data"]


def chrome_apps():
    if windows():
        roots = [os.environ.get(v) for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        return [Path(r) / "Google" / "Chrome" / "Application" / "chrome.exe" for r in roots if r]
    return [Path(os.path.expanduser(a)) for a in CHROME.get(platform(), {}).get("apps", ())]


def chrome_installed():
    if platform() not in CHROME:
        return False
    return chrome_dir().is_dir() or any(a.exists() for a in chrome_apps())


def profiles(extension_id=None):
    """Chrome profiles (read-only): folder, display name, and the store-installed version of the extension.

    A version is reported only when Chrome itself installed the extension from the store into the profile's
    Extensions/<id>/<version>/ folder — the browser-issued identity. Unpacked copies never appear there.
    """
    base = chrome_dir()
    if not base or not base.is_dir():
        return []
    names = {}
    try:
        cache = json.loads((base / "Local State").read_text(encoding="utf-8"))["profile"]["info_cache"]
        names = {k: (v or {}).get("name") or k for k, v in cache.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    folders = sorted(set(names) | {p.name for p in base.iterdir()
                                   if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile "))})
    found = []
    for folder in folders:
        path = base / folder
        if not path.is_dir():
            continue
        version = None
        if extension_id:
            ext = path / "Extensions" / extension_id
            versions = sorted((v.name for v in ext.iterdir() if (v / "manifest.json").is_file()),
                              key=_version_key) if ext.is_dir() else []
            version = versions[-1] if versions else None
        found.append({"folder": folder, "name": names.get(folder, folder), "extension_version": version})
    return found


def _version_key(text):
    return [int(p) if p.isdigit() else 0 for p in re.split(r"[._]", text.split("_")[0])]


# --------------------------------------------------------------------------- the connection program

def connection_dir():
    # Windows: in the user folder, not AppData, which Windows redirects for a packaged Claude.
    if windows():
        return home() / ".fairy-goodmothers" / "browser-connection"
    return home() / CONNECTION_DIR.get(platform(), CONNECTION_DIR["linux"])


def registration_file():
    """Windows, packaged Claude: the file the volunteer double-clicks to register the connection with Chrome."""
    return connection_dir() / "Connect Browser Recipes to Claude.reg"


def registration_text(host_name, manifest):
    escaped = str(manifest).replace("\\", "\\\\").replace('"', '\\"')
    return ("Windows Registry Editor Version 5.00\r\n\r\n"
            f"[HKEY_CURRENT_USER\\{registry_key(host_name)}]\r\n"
            f'@="{escaped}"\r\n')


def manifest_path(host_name):
    # Windows reads the manifest from wherever the registry points; keep it with the connection program.
    if windows():
        return connection_dir() / f"{host_name}.json"
    return chrome_dir() / "NativeMessagingHosts" / f"{host_name}.json"


def launcher_path():
    return connection_dir() / ("native-host.bat" if windows() else "native-host")


def launcher_text(python, script):
    if windows():
        quote = lambda p: '"' + str(p).replace("%", "%%") + '"'
        # The host and the server's client find each other through a key file under LOCALAPPDATA. Point both at
        # the same folder outside AppData, so a packaged Claude's private copy of AppData can't split them.
        state = str(bridge.bridge_state_dir()).replace("%", "%%")
        return ('@echo off\nset "LOCALAPPDATA=' + state + '"\n'
                + quote(python) + " " + quote(script) + " %*\n")
    return "#!/bin/sh\nexec " + " ".join(shlex.quote(str(p)) for p in (python, script)) + ' "$@"\n'


def bundled_fingerprint():
    digest = hashlib.sha256()
    for name in HOST_FILES:
        digest.update(name.encode() + b"\0" + (VENDOR / name).read_bytes())
    return digest.hexdigest()


def _python():
    # Chrome starts the host with a minimal environment, so name the interpreter by its full path: the one
    # running this server. Under Claude's uv runtime that's the extension's own environment, so the volunteer
    # needs no Python of her own (not even macOS's /usr/bin/python3, which asks to install developer tools).
    # A virtual environment's python can move or go when the environment is rebuilt; its base interpreter stays.
    return getattr(sys, "_base_executable", None) or sys.executable


def launcher_python():
    """The interpreter the installed launcher starts, or None if it can't be read."""
    try:
        text = launcher_path().read_text(encoding="utf-8")
    except OSError:
        return None
    if windows():
        match = re.search(r'^"([^"]+)"', text, re.M)
        return match.group(1).replace("%%", "%") if match else None
    match = re.search(r"^exec (.+)$", text, re.M)
    try:
        return shlex.split(match.group(1))[0] if match else None
    except ValueError:
        return None


def connection_state(ident):
    """What Chrome would start today, compared with what this extension bundles."""
    state = {"manifest": None, "ours": False, "origin_ok": False, "current": False, "foreign": False}
    if not chrome_dir():
        return state
    path = manifest_path(ident["host_name"])
    if windows() and not packaged():  # a packaged Claude reads its own private registry, not what Chrome reads
        registered = registered_manifest(ident["host_name"])
        if not registered:
            return state
        if Path(registered) != path:  # another program's registration: not ours, whatever it says
            state.update(manifest=registered, foreign=True)
            return state
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    state["manifest"] = str(path)
    state["ours"] = manifest.get("path") == str(launcher_path())
    state["foreign"] = not state["ours"]
    expected = [f"chrome-extension://{ident['extension_id']}/"] if ident["extension_id"] else None
    state["origin_ok"] = expected is not None and manifest.get("allowed_origins") == expected
    try:
        installed = json.loads((connection_dir() / "VERSION.json").read_text(encoding="utf-8"))
        # The connection keeps working across installs (the Cowork plugin's own server, then the Desktop
        # extension) as long as the interpreter its launcher names is still there.
        python = launcher_python()
        # Under a packaged Claude, a Python inside AppData exists only in Claude's private copy: Chrome can't
        # start it, even though it looks fine from here. Such a connection needs redoing.
        hidden = windows() and packaged() and python is not None and under_appdata(python)
        state["current"] = (state["ours"] and installed.get("fingerprint") == bundled_fingerprint()
                            and launcher_path().is_file() and (python is None or os.path.exists(python))
                            and not hidden)
    except (OSError, ValueError):
        pass
    return state


def plan(ident=None):
    """Describe exactly what connect() would do. Raises SetupError when setup can't proceed."""
    ident = ident or identity()
    if not ident["published"]:
        raise SetupError(PUBLISHER_PENDING + (" (Store details are incomplete: " + "; ".join(ident["problems"]) + ".)"
                                              if ident["problems"] else ""))
    if platform() not in CHROME:
        raise SetupError("Setting up the browser connection is supported for Google Chrome on a Mac, Windows or "
                         "Linux computer.")
    if not chrome_installed():
        raise SetupError("Google Chrome isn't installed on this computer. Install it from google.com/chrome, "
                         "then add Browser Recipes from the Chrome Web Store: " + ident["store_url"])
    with_ext = [p for p in profiles(ident["extension_id"]) if p["extension_version"]]
    if not with_ext:
        raise SetupError("Browser Recipes isn't installed in Chrome yet. Open this link in Chrome and click "
                         f"\"Add to Chrome\": {ident['store_url']}")
    if windows() and packaged() and under_appdata(_python()):
        raise SetupError("Claude runs as a packaged app here, and the Python these tools run on is inside AppData, "
                         f"which Windows keeps private to Claude ({_python()}). Chrome couldn't start it. Update the "
                         "Fairy Goodmothers plugin, quit and reopen Claude, and try again: it keeps its Python in "
                         "your user folder.")
    state = connection_state(ident)
    return {
        "extension_id": ident["extension_id"],
        "profiles": [{"name": p["name"], "extension_version": p["extension_version"]} for p in with_ext],
        "program_folder": str(connection_dir()),
        "chrome_file": str(manifest_path(ident["host_name"])),
        "registry_key": ("HKEY_CURRENT_USER\\" + registry_key(ident["host_name"])) if windows() else None,
        "registration_file": str(registration_file()) if windows() and packaged() else None,
        "allowed_extension": f"chrome-extension://{ident['extension_id']}/",
        "replaces_existing": bool(state["manifest"]) and not (state["ours"] and state["origin_ok"]),
        "already_current": state["ours"] and state["origin_ok"] and state["current"],
        "bridge_commit": json.loads((VENDOR / "VENDOR.json").read_text())["commit"][:7],
    }


def describe(steps):
    lines = ["With your OK, I'll set up the connection between Claude and Browser Recipes:",
             f"1. Put the Browser Recipes connection program in {steps['program_folder']}.",
             (f"2. Add one file Chrome reads, {steps['chrome_file']}, which lets only the Browser Recipes extension "
              f"from the Chrome Web Store ({steps['extension_id']}) start that program. Claude runs as a packaged "
              f"app here, so Windows won't let it record that file in your Windows user settings itself. Instead "
              f"I'll save a small registration file, {steps['registration_file']}, for you to double-click once: "
              f"Windows asks you to confirm, then adds {steps['registry_key']}, which is where Chrome looks."
              if steps.get("registration_file") else
              f"2. Add one file Chrome reads, {steps['chrome_file']}, and record where it is in your Windows user "
              f"settings ({steps['registry_key']}), which is where Chrome looks. It lets only the Browser Recipes "
              f"extension from the Chrome Web Store ({steps['extension_id']}) start that program."
              if steps.get("registry_key") else
              f"2. Add one file Chrome reads, {steps['chrome_file']}, which lets only the Browser Recipes "
              f"extension from the Chrome Web Store ({steps['extension_id']}) start that program."),
             "Nothing else in Chrome or Browser Recipes changes; you'll switch the connection on yourself."]
    if steps["replaces_existing"]:
        lines.append("A Browser Recipes connection file is already there; I'll keep a backup copy of it in the "
                     "program folder before replacing it.")
    lines.append("Browser Recipes found in Chrome profile(s): "
                 + ", ".join(f"{p['name']} (version {p['extension_version']})" for p in steps["profiles"]) + ".")
    return "\n".join(lines)


def _atomic_write(path, text, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def connect(ident=None):
    """Install the connection program and Chrome's manifest for it. Call only after the volunteer agreed."""
    ident = ident or identity()
    steps = plan(ident)
    folder = connection_dir()
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    if windows():  # the host's LOCALAPPDATA (see launcher_text); Browser Recipes makes only its own folder inside
        bridge.bridge_state_dir().mkdir(parents=True, exist_ok=True)
    for name in HOST_FILES:
        _atomic_write(folder / name, (VENDOR / name).read_text(encoding="utf-8"),
                      0o700 if name == "browser-recipes" else 0o600)
    shutil.copyfile(VENDOR / "LICENSE", folder / "LICENSE")
    _atomic_write(launcher_path(), launcher_text(_python(), folder / "browser-recipes"), 0o700)
    target = manifest_path(ident["host_name"])
    manifest = {"name": ident["host_name"], "description": "Browser Recipes connection for Fairy Goodmothers (Claude)",
                "path": str(launcher_path()), "type": "stdio", "allowed_origins": [steps["allowed_extension"]]}
    text = json.dumps(manifest, indent=2) + "\n"
    backup = None
    existing = target
    if windows() and not packaged():  # back up whatever the registry pointed at before, even if it's elsewhere
        registered = registered_manifest(ident["host_name"])
        existing = Path(registered) if registered else target
    if existing.exists():
        old = existing.read_text(encoding="utf-8", errors="replace")
        if existing != target:
            old = json.dumps({"registered_manifest": str(existing), "content": old}, indent=2)
        if old != text:
            backups = folder / "backups"
            backups.mkdir(mode=0o700, exist_ok=True)
            backup = backups / f"{target.stem}-{time.strftime('%Y%m%d-%H%M%S')}.json"
            _atomic_write(backup, old, 0o600)
    _atomic_write(target, text, 0o644)
    if windows() and packaged():
        path = registration_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-16", newline="") as handle:  # regedit wants UTF-16 with CRLF as written
            handle.write(registration_text(ident["host_name"], target))
    elif windows():
        register_manifest(ident["host_name"], target)
    _atomic_write(folder / "VERSION.json", json.dumps({
        "fingerprint": bundled_fingerprint(), "bridge_commit": steps["bridge_commit"],
        "extension_id": ident["extension_id"], "installed_at": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=2), 0o600)
    return {**steps, "backup": str(backup) if backup else None}


# --------------------------------------------------------------------------- where is the volunteer?

ALLOW_PROGRAMS = ("In Chrome, click the Browser Recipes icon (puzzle-piece menu if it's hidden), open its Settings, "
                  "and turn on \"Allow programs on this computer to run recipes\". If it was already on, turn it off "
                  "and on again so it picks up the new connection.")


def assess(cli, recipes=(bridge.RECIPE_ID, bridge.FETCH_RECIPE_ID)):
    """Return {stage, ready, steps, store_url, blocker} for the browser side."""
    ident = identity()
    store = ident["store_url"]
    catalog_error = None
    if cli:
        try:
            catalog = bridge.call(cli, "catalog", {})
            status = bridge.recipe_status(cli, bridge.ADAPTER_ID, list(recipes), catalog=catalog)
            if status == "ready":
                return {"stage": "ready", "ready": True, "steps": [], "store_url": store, "blocker": False}
            if status == "unknown":  # an older Browser Recipes without definitions.list
                steps = bridge.recipe_steps(bridge.ADAPTER_ID, "not_installed")
            else:
                steps = bridge.recipe_steps(bridge.ADAPTER_ID, status)
            if not bridge.has_recipe(catalog, bridge.FETCH_RECIPE_ID) and bridge.has_recipe(catalog, bridge.RECIPE_ID):
                steps.append("Your Browser Recipes is missing the photo recipe, so it may be out of date: open "
                             "chrome://extensions and click Update.")
            stage = "recipes_missing" if status == "not_installed" else "google_photos_access"
            return {"stage": stage, "ready": False, "steps": steps, "store_url": store, "blocker": False}
        except bridge.BridgeError as error:
            catalog_error = str(error)
    if not ident["published"]:
        return {"stage": "publisher_pending", "ready": False, "steps": [PUBLISHER_PENDING], "store_url": None,
                "blocker": True, "detail": catalog_error}
    if platform() not in CHROME:
        return {"stage": "unsupported", "ready": False, "blocker": True, "store_url": store,
                "steps": ["The browser connection is set up for Google Chrome on a Mac, Windows or Linux computer."]}
    if not chrome_installed():
        return {"stage": "chrome_missing", "ready": False, "blocker": False, "store_url": store,
                "steps": ["Install Google Chrome from google.com/chrome and sign in to the Google account the album "
                          "was shared with.", f"Then add Browser Recipes from the Chrome Web Store: {store}"]}
    if not any(p["extension_version"] for p in profiles(ident["extension_id"])):
        return {"stage": "extension_missing", "ready": False, "blocker": False, "store_url": store,
                "steps": [f"Open this link in Chrome and click \"Add to Chrome\": {store}",
                          "Use the Chrome profile that's signed in to the Google account the album was shared with. "
                          "Tell me when it's added."]}
    state = connection_state(ident)
    if not (state["ours"] and state["origin_ok"] and state["current"]):
        stage = "connection_outdated" if state["ours"] else "connection_missing"
        return {"stage": stage, "ready": False, "blocker": False, "store_url": store, "consent_needed": True,
                "steps": [("Browser Recipes is installed. " if stage == "connection_missing" else
                           "This Claude extension was updated and its browser connection needs the matching update. ")
                          + "I need your OK to connect Claude to it (connect_browser shows exactly what changes)."]}
    steps = [ALLOW_PROGRAMS]
    if windows() and packaged():
        steps.insert(0, "If you haven't yet: open File Explorer, go to " + str(connection_dir()) + ", double-click "
                     "\"" + registration_file().name + "\", and click Yes when Windows asks. That tells Chrome where "
                     "the connection program is. (Claude runs as a packaged app here, so it can't do this itself.)")
    return {"stage": "connection_off", "ready": False, "blocker": False, "store_url": store,
            "steps": steps, "detail": catalog_error}
