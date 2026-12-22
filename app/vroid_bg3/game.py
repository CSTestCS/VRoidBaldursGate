"""Locating Baldur's Gate 3 (Steam) and installing mods into it."""

import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET

STEAM_APP_ID = "1086940"
GAME_FOLDER = "Baldurs Gate 3"


def _steam_roots():
    roots = []
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    for value in ("SteamPath", "InstallPath"):
                        try:
                            roots.append(winreg.QueryValueEx(k, value)[0])
                        except OSError:
                            pass
            except OSError:
                pass
    except ImportError:
        pass
    roots += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam",
              os.path.expanduser("~/.steam/steam"), os.path.expanduser("~/.local/share/Steam")]
    seen, out = set(), []
    for r in roots:
        r = os.path.normpath(r)
        if r.lower() not in seen and os.path.isdir(r):
            seen.add(r.lower())
            out.append(r)
    return out


def _library_folders(steam_root):
    libs = [steam_root]
    vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    if os.path.isfile(vdf):
        with open(vdf, encoding="utf-8", errors="ignore") as f:
            text = f.read()
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            libs.append(m.group(1).replace("\\\\", "\\"))
    return libs


def find_game():
    """Return the game install folder (the one containing 'Data' and 'bin'), or ''."""
    for root in _steam_roots():
        for lib in _library_folders(root):
            path = os.path.join(lib, "steamapps", "common", GAME_FOLDER)
            if os.path.isdir(os.path.join(path, "Data")):
                return path
    for drive in "CDEFGH":
        for sub in (r"SteamLibrary\steamapps\common", r"Games\Steam\steamapps\common", r"Steam\steamapps\common"):
            path = os.path.join(drive + ":\\", sub, GAME_FOLDER)
            if os.path.isdir(os.path.join(path, "Data")):
                return path
    return ""


def data_dir(game_dir):
    return os.path.join(game_dir, "Data")


def bin_dir(game_dir):
    return os.path.join(game_dir, "bin")


def user_dir():
    """%LOCALAPPDATA%\\Larian Studios\\Baldur's Gate 3"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
    return os.path.join(base, "Larian Studios", "Baldur's Gate 3")


def mods_dir():
    return os.path.join(user_dir(), "Mods")


def modsettings_path():
    return os.path.join(user_dir(), "PlayerProfiles", "Public", "modsettings.lsx")


def _short_desc(folder, name, mod_uuid, version64):
    n = ET.Element("node", {"id": "ModuleShortDesc"})
    for aid, typ, val in (("Folder", "LSString", folder), ("MD5", "LSString", ""), ("Name", "LSString", name),
                          ("PublishHandle", "uint64", "0"), ("UUID", "guid", mod_uuid),
                          ("Version64", "int64", str(version64))):
        ET.SubElement(n, "attribute", {"id": aid, "type": typ, "value": val})
    return n


def register_mods(mods):
    """Add mods to modsettings.lsx so they are active. mods: list of (folder, name, uuid, version64).

    A backup of the original file is written next to it. Returns a message.
    """
    path = modsettings_path()
    if not os.path.isfile(path):
        return "modsettings.lsx not found (start the game once first); enable the mods in your mod manager."
    shutil.copy2(path, path + ".vroid-backup")
    tree = ET.parse(path)
    root = tree.getroot()
    mods_node = None
    order_node = None
    for node in root.iter("node"):
        if node.get("id") == "Mods" and mods_node is None:
            mods_node = node
        if node.get("id") == "ModOrder" and order_node is None:
            order_node = node
    if mods_node is None:
        return "Unexpected modsettings.lsx layout; enable the mods in your mod manager."
    container = mods_node.find("children")
    if container is None:
        container = ET.SubElement(mods_node, "children")
    present = {}
    for n in container.findall("node"):
        for a in n.findall("attribute"):
            if a.get("id") == "UUID":
                present[a.get("value")] = n
    added = []
    for folder, name, mod_uuid, version in mods:
        if mod_uuid in present:  # already active: record the installed version
            for a in present[mod_uuid].findall("attribute"):
                if a.get("id") == "Version64":
                    a.set("value", str(version))
            continue
        container.append(_short_desc(folder, name, mod_uuid, version))
        added.append(name)
        if order_node is not None:  # pre-Patch 7 layout
            oc = order_node.find("children")
            if oc is None:
                oc = ET.SubElement(order_node, "children")
            m = ET.SubElement(oc, "node", {"id": "Module"})
            ET.SubElement(m, "attribute", {"id": "UUID", "type": "FixedString", "value": mod_uuid})
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return ("Activated: " + ", ".join(added)) if added else "Mods were already active."


def install_pak(pak_path):
    os.makedirs(mods_dir(), exist_ok=True)
    dest = os.path.join(mods_dir(), os.path.basename(pak_path))
    shutil.copy2(pak_path, dest)
    return dest


def script_extender_installed(game_dir):
    return os.path.isfile(os.path.join(bin_dir(game_dir), "DWrite.dll"))


def unregister_mod(mod_uuid):
    """Remove a mod from modsettings.lsx (backup kept next to it)."""
    path = modsettings_path()
    if not os.path.isfile(path):
        return False
    shutil.copy2(path, path + ".vroid-backup")
    tree = ET.parse(path)
    changed = False
    for parent in tree.getroot().iter():
        for child in list(parent):
            if child.tag == "node" and child.get("id") in ("ModuleShortDesc", "Module"):
                if any(a.get("id") == "UUID" and a.get("value") == mod_uuid for a in child.findall("attribute")):
                    parent.remove(child)
                    changed = True
    if changed:
        tree.write(path, encoding="utf-8", xml_declaration=True)
    return changed


def installed_avatars():
    """Avatar packs in the game's Mods folder: list of dicts (Name, Id, BodyType, ModUUID, Pak)."""
    import json
    from . import lspk
    out = []
    d = mods_dir()
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d)):
        if not (fn.startswith("VRoidAvatar_") and fn.lower().endswith(".pak")):
            continue
        path = os.path.join(d, fn)
        try:
            files = lspk.read_package(path)
            desc = next(json.loads(v) for k, v in files.items() if k.endswith("/VRoidAvatar.json"))
            desc["Pak"] = path
            out.append(desc)
        except Exception:
            out.append({"Name": fn[12:-4], "Id": fn[12:-4], "BodyType": "?", "ModUUID": "", "Pak": path})
    return out


AVATAR_VERSION = str(1 << 55)


def is_outdated(desc):
    """Packs built before the current pack generation must be built again."""
    from .builder import PACK_GENERATION
    return desc.get("Format") is not None and int(desc.get("Generation", 1)) < PACK_GENERATION


def avatar_mod_entry(avatar_id, name, mod_uuid):
    """(folder, name, uuid, version64) of an avatar pack for modsettings.lsx."""
    return ("VRoidAvatar_" + avatar_id, "VRoid Avatar: " + name, mod_uuid, AVATAR_VERSION)


def inactive_avatars():
    """Installed avatar packs that are not switched on in the game's mod list."""
    active = active_mod_uuids()
    if active is None:
        return []
    return [d for d in installed_avatars() if d.get("ModUUID") and d["ModUUID"] not in active]


def upgrade_packs():
    """Remove the dependency that older avatar packs (program 1.2.2 and earlier) declared
    in their meta.lsx: the game switched such packs off. Returns the names changed."""
    from . import lspk
    changed = []
    for d in installed_avatars():
        path = d.get("Pak")
        try:
            files = lspk.read_package(path)
        except Exception:
            continue
        key = next((k for k in files if k.startswith("Mods/") and k.endswith("/meta.lsx")), None)
        if key is None:
            continue
        before = dict(files)
        text = files[key].decode("utf-8")
        files[key] = re.sub(r'<node id="Dependencies">.*?</node>\s*(?=<node id="ModuleInfo")',
                            '<node id="Dependencies"/>\n', text, count=1, flags=re.S).encode("utf-8")
        # 1.2.3 and older put the bank outside a [PAK]_ folder, where the game never loads it
        for k in list(files):
            m = re.match(r"Public/([^/]+)/Content/Assets/VRoid/([^/]+)/_merged\.lsf$", k)
            if m:
                from .builder import bank_path
                files[bank_path(m.group(1), m.group(2))] = files.pop(k)
        if files == before:
            continue
        tmp = path + ".tmp"
        lspk.write_package(tmp, sorted(files.items()))
        os.replace(tmp, path)
        changed.append(d.get("Name", d.get("Id")))
    return changed


def reactivate(runtime_mod):
    """Switch the VRoid Avatars mod and every installed avatar pack (back) on."""
    mods = [runtime_mod] + [avatar_mod_entry(d["Id"], d.get("Name", d["Id"]), d["ModUUID"])
                            for d in installed_avatars() if d.get("ModUUID")]
    return register_mods(mods)


def remove_avatar(desc):
    if os.path.isfile(desc["Pak"]):
        os.remove(desc["Pak"])
    if desc.get("ModUUID"):
        unregister_mod(desc["ModUUID"])
    if desc.get("Id"):
        clear_assignments(desc["Id"])


# -- which character uses which avatar ----------------------------------------
# The in-game mod (Script Extender) keeps its settings in
#   %LOCALAPPDATA%\Larian Studios\Baldur's Gate 3\Script Extender\VRoidAvatars\Settings.json
# "GlobalAssignments" maps a character UUID (or "@Tav" for the player's own
# character) to an avatar id and applies in every save.
PLAYER_KEY = "@Tav"


def mod_settings_path():
    return os.path.join(user_dir(), "Script Extender", "VRoidAvatars", "Settings.json")


def _load_mod_settings():
    import json
    try:
        with open(mod_settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_mod_settings(data):
    import json
    path = mod_settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def assignments():
    """{character key: avatar id} for every save."""
    a = _load_mod_settings().get("GlobalAssignments")
    return dict(a) if isinstance(a, dict) else {}


def assign_avatar(character_key, avatar_id):
    """Give ONE character (UUID or PLAYER_KEY) this avatar in every save; None removes it."""
    data = _load_mod_settings()
    a = data.get("GlobalAssignments")
    a = a if isinstance(a, dict) else {}
    if avatar_id:
        a[character_key] = avatar_id
    else:
        a.pop(character_key, None)
    data["GlobalAssignments"] = a
    _save_mod_settings(data)


def clear_assignments(avatar_id):
    data = _load_mod_settings()
    a = data.get("GlobalAssignments")
    if isinstance(a, dict) and avatar_id in a.values():
        data["GlobalAssignments"] = {k: v for k, v in a.items() if v != avatar_id}
        _save_mod_settings(data)


# -- checks for the "Check game" window ------------------------------------------
def game_log_paths():
    d = os.path.join(user_dir(), "Script Extender", "VRoidAvatars")
    return os.path.join(d, "ServerLog.txt"), os.path.join(d, "ClientLog.txt")


def game_running():
    """True when Baldur's Gate 3 is running (Windows only; False elsewhere)."""
    if sys.platform != "win32":
        return False
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, errors="replace", creationflags=0x08000000, timeout=20).stdout.lower()
    except Exception:
        return False
    return any('"%s"' % n in out for n in ("bg3.exe", "bg3_dx11.exe"))


def active_mod_uuids():
    path = modsettings_path()
    if not os.path.isfile(path):
        return None
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return None
    found = set()
    for node in root.iter("node"):
        if node.get("id") == "ModuleShortDesc":
            for a in node.findall("attribute"):
                if a.get("id") == "UUID":
                    found.add(a.get("value"))
    return found


def diagnose(game_dir, runtime_uuid, character_names=None):
    """Everything that must be true for avatars to appear. Returns (checks, log_text):
    checks is a list of (ok, text)."""
    import time
    names = dict(character_names or {})
    names[PLAYER_KEY] = "your own character"
    checks = []
    se = bool(game_dir) and script_extender_installed(game_dir)
    checks.append((se, "Script Extender installed (bin\\DWrite.dll)" if se else
                   "Script Extender is NOT installed in %s" % os.path.join(game_dir or "?", "bin")))
    runtime_pak = os.path.join(mods_dir(), "VRoidAvatars.pak")
    checks.append((os.path.isfile(runtime_pak), "VRoid Avatars mod file present" if os.path.isfile(runtime_pak)
                   else "VRoid Avatars mod file missing from " + mods_dir()))
    active = active_mod_uuids()
    if active is None:
        checks.append((False, "The game's mod list (modsettings.lsx) was not found: start the game once"))
    else:
        checks.append((runtime_uuid in active, "VRoid Avatars mod active in the game's mod list" if runtime_uuid in active
                       else "VRoid Avatars mod is NOT active in the game's mod list (the game may have rewritten it; "
                            "build again with the game closed)"))
    avatars = installed_avatars()
    if not avatars:
        checks.append((False, "No avatar is installed"))
    for d in avatars:
        on = active is not None and d.get("ModUUID") in active
        checks.append((on, "Avatar '%s' (%s body) %s" % (d.get("Name"), d.get("BodyType"),
                                                         "active" if on else "is NOT active in the game's mod list")))
        if is_outdated(d):
            checks.append((False, "Avatar '%s' was built by an older version of this program, whose models the "
                                  "game can't show: build it again (same VRM, same choices)" % d.get("Name")))
    assigned = assignments()
    ids = {d.get("Id"): d.get("Name") for d in avatars}
    if not assigned:
        checks.append((False, "No character is set to use an avatar (choose one when building, or F10 in game)"))
    for key, aid in assigned.items():
        ok = aid in ids
        checks.append((ok, "%s uses '%s'%s" % (names.get(key, "Character " + key), ids.get(aid, aid),
                                              "" if ok else " (that avatar is not installed)")))
    logs, newest = [], None
    for path in game_log_paths():
        if os.path.isfile(path):
            t = os.path.getmtime(path)
            newest = max(newest or t, t)
            with open(path, encoding="utf-8", errors="replace") as f:
                logs.append("---- %s (written %s)\n%s" % (os.path.basename(path),
                                                         time.strftime("%Y-%m-%d %H:%M", time.localtime(t)), f.read()))
    if newest is None:
        checks.append((False, "The in-game mod has not run yet: no game log was found. If you already loaded a save, "
                              "the Script Extender or the mod was not loaded by the game."))
    else:
        checks.append((True, "The in-game mod ran (last log written %s)" % time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(newest))))
    if game_running():
        checks.append((False, "Baldur's Gate 3 is running: changes made now apply after you restart the game"))
    return checks, "\n\n".join(logs)
