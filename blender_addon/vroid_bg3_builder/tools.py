"""Downloading and running the helper tools (LSLib's Divine, the Script Extender).

Everything runs in the background from Blender: no console window is opened.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile

LSLIB_RELEASES = "https://api.github.com/repos/Norbyte/lslib/releases"
SE_RELEASES = "https://api.github.com/repos/Norbyte/bg3se/releases"
DOTNET_URL = "https://dotnet.microsoft.com/en-us/download/dotnet/8.0"
USER_AGENT = "VRoidBG3AvatarBuilder/1.0"


class ToolError(Exception):
    pass


def tools_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "VRoidBG3Builder")
    os.makedirs(path, exist_ok=True)
    return path


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def _download(url, dest, progress=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)


def _find_file(root, name):
    for base, _dirs, files in os.walk(root):
        for f in files:
            if f.lower() == name.lower():
                return os.path.join(base, f)
    return ""


def find_divine():
    return _find_file(os.path.join(tools_dir(), "lslib"), "Divine.exe") if os.path.isdir(
        os.path.join(tools_dir(), "lslib")) else ""


def download_lslib(progress=None):
    """Download the newest LSLib ExportTool release (which contains Divine.exe)."""
    releases = _get_json(LSLIB_RELEASES)
    for rel in releases:
        for asset in rel.get("assets", []):
            name = asset.get("name", "")
            if name.lower().startswith("exporttool") and name.lower().endswith(".zip"):
                zpath = os.path.join(tools_dir(), name)
                _download(asset["browser_download_url"], zpath, progress)
                target = os.path.join(tools_dir(), "lslib")
                shutil.rmtree(target, ignore_errors=True)
                with zipfile.ZipFile(zpath) as z:
                    z.extractall(target)
                os.remove(zpath)
                divine = find_divine()
                if not divine:
                    raise ToolError("Divine.exe was not found in " + name)
                return divine, rel.get("tag_name", "")
    raise ToolError("No LSLib ExportTool download was found on GitHub.")


def install_script_extender(game_bin_dir, progress=None):
    """Install the Script Extender loader (DWrite.dll) into the game's bin folder."""
    releases = _get_json(SE_RELEASES)
    for rel in releases:
        for asset in rel.get("assets", []):
            name = asset.get("name", "")
            if name.lower().endswith(".zip"):
                zpath = os.path.join(tools_dir(), name)
                _download(asset["browser_download_url"], zpath, progress)
                with zipfile.ZipFile(zpath) as z:
                    for member in z.namelist():
                        if member.lower().endswith("dwrite.dll"):
                            with z.open(member) as src, open(os.path.join(game_bin_dir, "DWrite.dll"), "wb") as dst:
                                shutil.copyfileobj(src, dst)
                            os.remove(zpath)
                            return rel.get("tag_name", "")
                os.remove(zpath)
    raise ToolError("Could not find the Script Extender download. Install it with BG3 Mod Manager "
                    "(Tools > Download and Extract the Script Extender).")


def A(path):
    """Divine only accepts absolute paths."""
    return os.path.abspath(path)


class Divine:
    """Thin wrapper around Divine.exe (LSLib command line)."""

    def __init__(self, exe):
        if not exe or not os.path.isfile(exe):
            raise ToolError("LSLib (Divine.exe) is not set up. Press 'Download LSLib' in the add-on panel.")
        self.exe = exe

    def run(self, *args):
        cmd = [self.exe, "--loglevel", "warn", "-g", "bg3"] + [str(a) for a in args]
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              creationflags=flags)
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0 or "[FATAL]" in out:
            if "install or update .NET" in out or "hostfxr" in out or "You must install" in out:
                raise ToolError("LSLib needs the .NET 8 Desktop Runtime. Use the 'Get .NET 8' button, "
                                "install it, then try again.")
            fatal = [ln.strip() for ln in out.splitlines() if "[FATAL]" in ln or "Exception:" in ln]
            raise ToolError("Divine failed: " + ("\n".join(fatal[:3]) or out.strip()[-800:]))
        return out

    def list_package(self, pak, expression="*"):
        out = self.run("-a", "list-package", "-s", A(pak), "-x", expression)
        files = []
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("["):
                continue
            files.append(line.split("\t")[0].strip())
        return files

    def extract(self, pak, dest, expression):
        os.makedirs(dest, exist_ok=True)
        return self.run("-a", "extract-package", "-s", A(pak), "-d", A(dest), "-x", expression)

    def convert_resource(self, src, dest):
        return self.run("-a", "convert-resource", "-s", A(src), "-d", A(dest))

    def gr2_to_glb(self, src, dest):
        return self.run("-a", "convert-model", "-s", A(src), "-d", A(dest), "-i", "gr2", "-o", "glb")

    def glb_to_gr2(self, src, dest):
        # LSLib's defaults (UV flip, basis transforms, Y-up skeletons) mirror gr2_to_glb
        return self.run("-a", "convert-model", "-s", A(src), "-d", A(dest), "-i", "glb", "-o", "gr2")
