"""Builds the release files in dist/:

  VRoidAvatars.zip                 the in-game mod (BG3 Mod Manager: drag & drop / Import)
  VRoidAvatars.pak                 the same mod as a bare .pak
  vroid_bg3_avatar_builder.zip     the Blender add-on (includes a copy of the mod pak)

Usage: python tools/build_release.py
"""
import json
import os
import shutil
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(ROOT, "blender_addon", "vroid_bg3_builder")
sys.path.insert(0, ADDON)
import lspk  # noqa: E402

MOD_UUID = "e8cc6df1-1331-4003-8155-d4c91f1290cc"
VERSION = "1.0.0.0"


def main():
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    pak = os.path.join(dist, "VRoidAvatars.pak")
    lspk.write_package(pak, lspk.collect_folder(os.path.join(ROOT, "runtime_mod", "VRoidAvatars")))
    info = {"Mods": [{"Author": "VRoidBaldursGate", "Name": "VRoid Avatars", "Folder": "VRoidAvatars",
                      "Version": VERSION, "Description": "Replace any character with a VRoid avatar.",
                      "UUID": MOD_UUID, "Created": time.strftime("%Y-%m-%dT%H:%M:%S"), "Dependencies": [],
                      "Group": MOD_UUID}], "MD5": ""}
    with zipfile.ZipFile(os.path.join(dist, "VRoidAvatars.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(pak, "VRoidAvatars.pak")
        z.writestr("info.json", json.dumps(info, indent=1))

    addon_zip = os.path.join(dist, "vroid_bg3_avatar_builder.zip")
    with zipfile.ZipFile(addon_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for base, dirs, files in os.walk(ADDON):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for fn in sorted(files):
                if fn.endswith(".pyc"):
                    continue
                full = os.path.join(base, fn)
                z.write(full, os.path.relpath(full, ADDON).replace(os.sep, "/"))
        z.write(pak, "runtime/VRoidAvatars.pak")
    for fn in sorted(os.listdir(dist)):
        print("%-32s %8d bytes" % (fn, os.path.getsize(os.path.join(dist, fn))))


if __name__ == "__main__":
    main()
