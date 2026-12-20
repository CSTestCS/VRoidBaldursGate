"""Downloading and running the helper tools (LSLib's Divine, the .NET runtime it needs,
the Script Extender).

Everything runs in the background: no console window is opened and nothing needs
an installer. If .NET is not installed, a private copy of the runtime is unpacked
next to LSLib and used only for it.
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
DOTNET_ZIP = "https://aka.ms/dotnet/{channel}/{product}-win-x64.zip"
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


def ensure_lslib(log=print, progress=None):
    """Path of Divine.exe, downloading LSLib the first time."""
    exe = find_divine()
    if exe:
        return exe
    log("Downloading LSLib (one time only)...")
    exe, tag = download_lslib(progress)
    log("LSLib %s ready" % tag)
    return exe


def download_lslib(progress=None):
    """Download the newest LSLib release that contains Divine.exe (the "ExportTool" zip)."""
    releases = _get_json(LSLIB_RELEASES)
    for rel in releases:
        assets = [a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".zip")]
        assets.sort(key=lambda a: "exporttool" not in a["name"].lower())
        for asset in assets:
            zpath = os.path.join(tools_dir(), asset["name"])
            _download(asset["browser_download_url"], zpath, progress)
            with zipfile.ZipFile(zpath) as z:
                if not any(n.lower().endswith("divine.exe") for n in z.namelist()):
                    continue
                target = os.path.join(tools_dir(), "lslib")
                shutil.rmtree(target, ignore_errors=True)
                z.extractall(target)
            os.remove(zpath)
            divine = find_divine()
            if divine:
                return divine, rel.get("tag_name", "")
    raise ToolError("No LSLib download containing Divine.exe was found on GitHub.")


SE_FALLBACK = "https://github.com/Norbyte/bg3se/releases/download/updater-20240430/BG3SE-Updater-20240430.zip"


def install_script_extender(game_bin_dir, progress=None):
    """Install the Script Extender loader (DWrite.dll) into the game's bin folder.

    The loader updates the Script Extender itself when the game starts."""
    urls = []
    try:
        for rel in _get_json(SE_RELEASES):
            for asset in rel.get("assets", []):
                if asset.get("name", "").lower().endswith(".zip"):
                    urls.append((asset["browser_download_url"], rel.get("tag_name", "")))
    except Exception:
        pass
    urls.append((SE_FALLBACK, "updater-20240430"))
    for url, tag in urls:
        zpath = os.path.join(tools_dir(), "bg3se.zip")
        try:
            _download(url, zpath, progress)
            with zipfile.ZipFile(zpath) as z:
                for member in z.namelist():
                    if member.lower().endswith("dwrite.dll"):
                        os.makedirs(game_bin_dir, exist_ok=True)
                        with z.open(member) as src, open(os.path.join(game_bin_dir, "DWrite.dll"), "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        return tag
        except Exception:
            continue
        finally:
            if os.path.exists(zpath):
                os.remove(zpath)
    raise ToolError("Could not download the Script Extender from GitHub.")


def dotnet_dir():
    return os.path.join(tools_dir(), "dotnet")


def _runtime_needs(exe):
    """(framework names, major.minor channel) from Divine's runtimeconfig.json."""
    cfg = os.path.splitext(exe)[0] + ".runtimeconfig.json"
    names, channel = ["Microsoft.NETCore.App"], "8.0"
    try:
        with open(cfg, encoding="utf-8") as f:
            ro = json.load(f).get("runtimeOptions", {})
        fws = ro.get("frameworks") or ([ro["framework"]] if "framework" in ro else [])
        if fws:
            names = [fw.get("name", "Microsoft.NETCore.App") for fw in fws]
            channel = ".".join(fws[0].get("version", "8.0.0").split(".")[:2])
    except (OSError, ValueError, KeyError):
        pass
    return names, channel


def install_private_dotnet(exe, log=print, progress=None):
    """Unpack the .NET runtime LSLib needs into the tools folder (no installer, no admin rights)."""
    names, channel = _runtime_needs(exe)
    products = ["dotnet-runtime"]
    if any("WindowsDesktop" in n for n in names):
        products.append("windowsdesktop-runtime")
    if any("AspNetCore" in n for n in names):
        products.append("aspnetcore-runtime")
    target = dotnet_dir()
    os.makedirs(target, exist_ok=True)
    for product in products:
        log("Downloading the .NET %s runtime for LSLib (one time only)..." % channel)
        zpath = os.path.join(tools_dir(), product + ".zip")
        _download(DOTNET_ZIP.format(channel=channel, product=product), zpath, progress)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(target)
        os.remove(zpath)
    return target


def A(path):
    """Divine only accepts absolute paths."""
    return os.path.abspath(path)


DOTNET_MISSING = ("install or update .NET", "hostfxr", "You must install", "framework was not found",
                  "Framework: 'Microsoft.NETCore.App'")


GRANNY_DLL = "granny2.dll"
# LSLib needs granny2.dll to read the game's compressed GR2 models. Newer LSLib
# releases no longer include it (licensing), so it is taken from Norbyte's own
# LSLib v1.15.13 release, as the BG3 modding wiki recommends, and checked against
# this fingerprint before use.
GRANNY_ZIP = "https://github.com/Norbyte/lslib/releases/download/v1.15.13/ExportTool-v1.15.13.zip"
GRANNY_SHA256 = "93e29135af0f8cb08a9cf95bad69f7b6a13acee82d689d1086312fe1135f2af6"


def download_granny(dest_dir, log=print, progress=None, url=GRANNY_ZIP, sha256=GRANNY_SHA256):
    """Put granny2.dll from the LSLib v1.15.13 release into dest_dir. Returns its path."""
    import hashlib
    import tempfile
    log("Downloading granny2.dll (from LSLib v1.15.13, one time only)...")
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        _download(url, tmp, progress)
        with zipfile.ZipFile(tmp) as z:
            names = [n for n in z.namelist() if n.replace("\\", "/").split("/")[-1].lower() == GRANNY_DLL]
            if not names:
                raise ToolError("The LSLib v1.15.13 download does not contain granny2.dll.")
            data = z.read(sorted(names, key=len)[0])
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise ToolError("The downloaded granny2.dll is not the expected file; it was not used.")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, GRANNY_DLL)
    with open(dest, "wb") as f:
        f.write(data)
    return dest


def find_granny(game_dir):
    """The game's own granny2.dll (Baldur's Gate 3 ships it in its bin folder), or None.
    LSLib needs it to read the game's compressed GR2 models."""
    if not game_dir or not os.path.isdir(game_dir):
        return None
    for d in (os.path.join(game_dir, "bin"), os.path.join(game_dir, "bin", "x64"), game_dir):
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.lower() == GRANNY_DLL:
                    return os.path.join(d, fn)
    top = os.path.normpath(game_dir).count(os.sep)
    for base, dirs, files in os.walk(game_dir):
        dirs[:] = [x for x in dirs if x.lower() != "data"] if os.path.normpath(base).count(os.sep) - top < 3 else []
        for fn in files:
            if fn.lower() == GRANNY_DLL:
                return os.path.join(base, fn)
    return None


class Divine:
    """Thin wrapper around Divine.exe (LSLib command line)."""

    def __init__(self, exe, log=print):
        if not exe or not os.path.isfile(exe):
            raise ToolError("LSLib (Divine.exe) is not set up.")
        self.exe = exe
        self.log = log
        self.extra_path = None
        if os.environ.get("VROID_FORCE_PRIVATE_DOTNET") and sys.platform == "win32" \
                and not os.path.isdir(os.path.join(dotnet_dir(), "host", "fxr")):
            install_private_dotnet(exe, log)

    def use_game(self, game_dir):
        """Make sure LSLib can load granny2.dll (needed for the game's compressed models).
        Windows looks for it next to Divine.exe first, so it is put there: from the game
        folder if the game has one, otherwise downloaded once from LSLib v1.15.13."""
        self.game_dir = game_dir
        here = os.path.dirname(os.path.abspath(self.exe))
        dest = os.path.join(here, GRANNY_DLL)
        if os.path.isfile(dest):
            return dest
        dll = find_granny(game_dir)
        if dll is not None:
            self.extra_path = os.path.dirname(dll)
            try:
                shutil.copy2(dll, dest)
                self.log("Using the game's granny2.dll for LSLib")
                return dest
            except OSError as e:
                self.log("Could not copy granny2.dll next to LSLib (%s); using it from the game folder" % e)
                return dll
        try:
            return download_granny(here, self.log)
        except Exception as e:
            self.log("Could not get granny2.dll (%s)" % e)
            return None

    def _env(self):
        env = dict(os.environ)
        if self.extra_path:
            env["PATH"] = self.extra_path + os.pathsep + env.get("PATH", "")
        d = dotnet_dir()
        if os.path.isdir(os.path.join(d, "host", "fxr")):
            env["DOTNET_ROOT"] = d
            env["DOTNET_ROOT_X64"] = d
            env["DOTNET_MULTILEVEL_LOOKUP"] = "0"
        return env

    def _call(self, args):
        cmd = [self.exe, "--loglevel", "warn", "-g", "bg3"] + [str(a) for a in args]
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              errors="replace", creationflags=flags, env=self._env())
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def run(self, *args):
        code, out = self._call(args)
        if code != 0 and any(k in out for k in DOTNET_MISSING) and sys.platform == "win32" \
                and not os.path.isdir(os.path.join(dotnet_dir(), "host", "fxr")):
            install_private_dotnet(self.exe, self.log)
            code, out = self._call(args)
        if (code != 0 or "[FATAL]" in out) and "granny2.dll" in out.lower():
            raise ToolError("LSLib needs granny2.dll to read the game's compressed models, and it could not be "
                            "loaded. The program downloads it automatically from LSLib v1.15.13 (github.com/Norbyte/"
                            "lslib); check your internet connection and try again, or put granny2.dll next to "
                            "Divine.exe in %s.\n\nDetails: %s"
                            % (os.path.dirname(os.path.abspath(self.exe)),
                               next((l for l in out.splitlines() if "granny" in l.lower()), out[:300]).strip()))
        if code != 0 or "[FATAL]" in out:
            if any(k in out for k in DOTNET_MISSING):
                raise ToolError("LSLib could not start because the .NET runtime is missing or could not be "
                                "downloaded. Check your internet connection and try again.")
            fatal = [ln.strip() for ln in out.splitlines() if "[FATAL]" in ln or "Exception:" in ln]
            raise ToolError("LSLib failed: " + ("\n".join(fatal[:3]) or out.strip()[-800:]))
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
