#!/usr/bin/env python3
"""Stand-in for LSLib's Divine.exe used by the builder tests.

Packages are real LSPK files (read with the add-on's own reader). "GR2" files in
the fake game are glb files, "LSF" files are LSX text, so conversions are
copies -- but every glb handed to glb->gr2 is checked for what LSLib requires.
"""
import json
import os
import re
import shutil
import struct
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app", "vroid_bg3"))
import lspk  # noqa: E402

LOG = os.environ.get("FAKE_DIVINE_LOG")
COMPRESSED = b"GRANNY-COMPRESSED:"  # marks a fake game model that needs granny2.dll


def log(msg):
    if LOG:
        with open(LOG, "a") as f:
            f.write(msg + "\n")


def args_dict(argv):
    d = {}
    i = 0
    while i < len(argv):
        if argv[i].startswith("-"):
            key = argv[i].lstrip("-")
            if i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                d[key] = argv[i + 1]
                i += 2
                continue
            d[key] = True
        i += 1
    return d


def glob_re(expr):
    return re.compile("^" + ".*".join(re.escape(p) for p in expr.split("*")) + "$", re.I)


def check_glb(path):
    with open(path, "rb") as f:
        data = f.read()
    magic, ver, length = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF" and ver == 2 and length == len(data), "bad glb header"
    clen, ctype = struct.unpack_from("<I4s", data, 12)
    assert ctype == b"JSON"
    js = json.loads(data[20:20 + clen])
    ext = js["scenes"][0]["extensions"]["EXT_lslib_profile"]
    assert ext.get("MetadataVersion") == 3 and ext.get("ModelName"), "scene profile missing"
    assert "EXT_lslib_profile" in js.get("extensionsUsed", [])
    assert js.get("skins"), "no skin"
    for mesh in js["meshes"]:
        assert "EXT_lslib_profile" in mesh.get("extensions", {}), "mesh profile missing"
        assert len(mesh["primitives"]) == 1, "LSLib needs one primitive per mesh (%s has %d)" % (
            mesh.get("name"), len(mesh["primitives"]))
        prim = mesh["primitives"][0]
        attrs = prim["attributes"]
        for a in ("POSITION", "NORMAL", "TEXCOORD_0", "JOINTS_0", "WEIGHTS_0"):
            assert a in attrs, "%s missing %s" % (mesh.get("name"), a)
        if prim.get("targets"):
            names = mesh["extras"]["targetNames"]
            assert len(names) == len(prim["targets"])
            for t in prim["targets"]:
                assert "NORMAL" in t, "morph target without normals"
    return js


def main():
    a = args_dict(sys.argv[1:])
    action = a.get("a") or a.get("action")
    log(" ".join(sys.argv[1:]))
    if action == "list-package":
        rx = glob_re(a["x"])
        for path, data in lspk.read_package(a["s"]).items():
            if rx.match(path):
                print("%s\t%d\t0" % (path, len(data)))
    elif action == "extract-package":
        rx = glob_re(a["x"])
        n = 0
        for path, data in lspk.read_package(a["s"]).items():
            if rx.match(path):
                dest = os.path.join(a["d"], path)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(data)
                n += 1
        log("extracted %d" % n)
    elif action == "convert-resources":
        for base, _d, files in os.walk(a["s"]):
            for fn in files:
                if fn.lower().endswith("." + a["i"]):
                    rel = os.path.relpath(os.path.join(base, fn), a["s"])
                    dest = os.path.join(a["d"], os.path.splitext(rel)[0] + "." + a["o"])
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy(os.path.join(base, fn), dest)
    elif action == "convert-resource":
        ET.parse(a["s"])  # must be valid XML
        os.makedirs(os.path.dirname(a["d"]), exist_ok=True)
        shutil.copy(a["s"], a["d"])
    elif action == "convert-model":
        if a.get("i") == "glb":
            check_glb(a["s"])
        os.makedirs(os.path.dirname(os.path.abspath(a["d"])), exist_ok=True)
        with open(a["s"], "rb") as f:
            data = f.read()
        if data.startswith(COMPRESSED):
            # like the game's real models: LSLib loads granny2.dll the way Windows does,
            # from its own folder first, then PATH
            dirs = [os.environ.get("FAKE_DIVINE_DIR", "")] + os.environ.get("PATH", "").split(os.pathsep)
            if not any(d and os.path.isfile(os.path.join(d, "granny2.dll")) for d in dirs):
                print("[FATAL] Export failed: Granny2.dll is required for compressed GR2 files.")
                return 1
            data = data[len(COMPRESSED):]
        with open(a["d"], "wb") as f:
            f.write(data)
    else:
        print("[FATAL] unknown action %s" % action)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("[FATAL] " + str(e))
        sys.exit(1)
