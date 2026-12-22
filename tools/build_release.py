"""Builds the release files in dist/:

  VRoidAvatars.pak / VRoidAvatars.zip   the in-game mod (also bundled inside the program)
  VRoidBG3AvatarMaker(.exe)             the program, with --exe (needs PyInstaller; the
                                        Windows .exe is built by .github/workflows/windows.yml)

Usage: python tools/build_release.py [--exe]
"""
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from vroid_bg3 import lspk  # noqa: E402

MOD_UUID = "e8cc6df1-1331-4003-8155-d4c91f1290cc"
VERSION = "1.5.0.0"


def build_mod(dist):
    pak = os.path.join(dist, "VRoidAvatars.pak")
    lspk.write_package(pak, lspk.collect_folder(os.path.join(ROOT, "runtime_mod", "VRoidAvatars")))
    info = {"Mods": [{"Author": "VRoidBaldursGate", "Name": "VRoid Avatars", "Folder": "VRoidAvatars",
                      "Version": VERSION, "Description": "Replace chosen characters with VRoid avatars.",
                      "UUID": MOD_UUID, "Created": time.strftime("%Y-%m-%dT%H:%M:%S"), "Dependencies": [],
                      "Group": MOD_UUID}], "MD5": ""}
    with zipfile.ZipFile(os.path.join(dist, "VRoidAvatars.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(pak, "VRoidAvatars.pak")
        z.writestr("info.json", json.dumps(info, indent=1))
    return pak


def build_exe(dist, pak):
    work = os.path.join(ROOT, "build", "pyinstaller")
    sep = ";" if sys.platform == "win32" else ":"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
           "--name", "VRoidBG3AvatarMaker", "--paths", os.path.join(ROOT, "app"),
           "--add-data", pak + sep + ".", "--distpath", dist, "--workpath", work, "--specpath", work,
           "--hidden-import", "PIL.PngImagePlugin", "--hidden-import", "PIL.JpegImagePlugin",
           os.path.join(ROOT, "app", "VRoidBG3AvatarMaker.py")]
    icon = os.path.join(ROOT, "app", "icon.ico")
    if os.path.isfile(icon):
        cmd[cmd.index("--name"):cmd.index("--name")] = ["--icon", icon]
    subprocess.run(cmd, check=True)
    shutil.rmtree(os.path.join(ROOT, "build"), ignore_errors=True)


def main():
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    pak = build_mod(dist)
    if "--exe" in sys.argv:
        build_exe(dist, pak)
    for fn in sorted(os.listdir(dist)):
        print("%-32s %10d bytes" % (fn, os.path.getsize(os.path.join(dist, fn))))


if __name__ == "__main__":
    main()
