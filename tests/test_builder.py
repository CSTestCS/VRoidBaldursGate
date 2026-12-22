"""End-to-end test of the avatar builder (numpy pipeline, no Blender).

A fake game install is generated: an A-posed skeleton with BG3 bone names, LSX
resource banks with BG3's layout and LSPK packages; LSLib is replaced by
tests/fake_divine.py unless REAL_DIVINE points to a real Divine executable.

Usage: python tests/test_builder.py path/to/avatar.vrm [--shared-skeleton]
"""
import json
import math
import os
import subprocess
import shutil
import stat
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))

from vroid_bg3 import builder as build, fitting, gamedata, lspk, lsx, tools  # noqa: E402
from vroid_bg3 import gltf as G  # noqa: E402

BODY_ID = gamedata.BODY_TYPES["HUM_F"][1]
SKEL_ID = "11111111-0000-0000-0000-000000000001"
BODY_MAT = "11111111-0000-0000-0000-000000000002"
HAIR_MAT = "11111111-0000-0000-0000-000000000003"
TEX_ID = "11111111-0000-0000-0000-000000000004"
HEAD_ID = "11111111-0000-0000-0000-000000000005"
HAIR_ID = "11111111-0000-0000-0000-000000000006"
CV1 = "11111111-0000-0000-0000-000000000007"
CV2 = "11111111-0000-0000-0000-000000000008"
MODEL_DIR = "Generated/Public/Shared/Assets/Characters/_Models/_Creatures/HUM_F/Resources"


RUNTIME_PAK = os.path.join(HERE, "..", "dist", "VRoidAvatars.pak")


class Vector(np.ndarray):
    def __new__(cls, v):
        return np.asarray(v, float).view(cls)

    def lerp(self, other, t):
        return Vector(self + (np.asarray(other) - self) * t)


def to_gltf(p):
    """Blender (Z up, facing -Y) -> glTF (Y up, facing +Z)."""
    return np.array([p[0], p[2], -p[1]], float)


# ------------------------------------------------------------------ fake skeleton
def bg3_joints():
    """BG3-like rest pose (A-pose, arms ~45 degrees down), Blender Z-up, facing -Y."""
    j = {
        "Root_M": ((0, 0, 0.98), (0, 0, 1.08)),
        "Spine1_M": ((0, 0, 1.08), (0, 0, 1.2)),
        "Spine2_M": ((0, 0, 1.2), (0, 0, 1.3)),
        "Chest_M": ((0, 0, 1.3), (0, 0, 1.44)),
        "Neck_M": ((0, 0, 1.44), (0, -0.01, 1.53)),
        "Head_M": ((0, -0.01, 1.53), (0, -0.01, 1.70)),
    }
    c45 = math.sqrt(0.5)
    for side, sx in (("_L", 1), ("_R", -1)):
        sh = Vector((0.17 * sx, 0, 1.40))
        el = sh + Vector((0.27 * c45 * sx, 0, -0.27 * c45))
        wr = el + Vector((0.25 * c45 * sx, -0.02, -0.25 * c45))
        hand = wr + Vector((0.06 * c45 * sx, 0, -0.06 * c45))
        j["Scapula" + side] = ((0.03 * sx, 0, 1.40), tuple(sh))
        j["Shoulder" + side] = (tuple(sh), tuple(el))
        j["ShoulderPart1" + side] = (tuple(sh.lerp(el, 0.5)), tuple(el))
        j["Elbow" + side] = (tuple(el), tuple(wr))
        j["ElbowPart1" + side] = (tuple(el.lerp(wr, 0.5)), tuple(wr))
        j["Wrist" + side] = (tuple(wr), tuple(hand))
        for fi, (fname, off) in enumerate((("IndexFinger", -0.02), ("MiddleFinger", 0.0), ("RingFinger", 0.015),
                                           ("PinkyFinger", 0.03))):
            p = hand + Vector((0, off, 0))
            d = Vector((0.025 * c45 * sx, 0, -0.025 * c45))
            for k in (1, 2, 3):
                j["%s%d%s" % (fname, k, side)] = (tuple(p), tuple(p + d))
                p = p + d
        p = wr + Vector((0.01 * sx, -0.03, -0.01))
        for k in (1, 2, 3):
            j["ThumbFinger%d%s" % (k, side)] = (tuple(p), tuple(p + Vector((0.01 * sx, -0.02, -0.01))))
            p = p + Vector((0.01 * sx, -0.02, -0.01))
        j["Hip" + side] = ((0.09 * sx, 0, 0.93), (0.09 * sx, 0, 0.51))
        j["Knee" + side] = ((0.09 * sx, 0, 0.51), (0.09 * sx, 0.01, 0.09))
        j["Ankle" + side] = ((0.09 * sx, 0.01, 0.09), (0.09 * sx, -0.09, 0.02))
        j["Toes" + side] = ((0.09 * sx, -0.09, 0.02), (0.09 * sx, -0.15, 0.02))
        j["Eye" + side] = ((0.03 * sx, -0.08, 1.62), (0.03 * sx, -0.1, 1.62))
    parents = {"Spine1_M": "Root_M", "Spine2_M": "Spine1_M", "Chest_M": "Spine2_M", "Neck_M": "Chest_M",
               "Head_M": "Neck_M"}
    for s in ("_L", "_R"):
        parents.update({"Scapula" + s: "Chest_M", "Shoulder" + s: "Scapula" + s, "ShoulderPart1" + s: "Shoulder" + s,
                        "Elbow" + s: "Shoulder" + s, "ElbowPart1" + s: "Elbow" + s, "Wrist" + s: "Elbow" + s,
                        "Hip" + s: "Root_M", "Knee" + s: "Hip" + s, "Ankle" + s: "Knee" + s, "Toes" + s: "Ankle" + s,
                        "Eye" + s: "Head_M"})
        for f in ("IndexFinger", "MiddleFinger", "RingFinger", "PinkyFinger", "ThumbFinger"):
            parents[f + "1" + s] = "Wrist" + s
            parents[f + "2" + s] = f + "1" + s
            parents[f + "3" + s] = f + "2" + s
    j = {k: (to_gltf(h), to_gltf(t)) for k, (h, t) in j.items()}
    return j, parents




def _aim(direction):
    """Rotation matrix turning +Y onto the bone direction (BG3-like non-trivial joint frames)."""
    return fitting.rotation_between(np.array([0, 1.0, 0]), direction)


def _cube(centre, size):
    c = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float) * size / 2 + centre
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = [(a, b, c_) for a, b, c_, d in faces] + [(a, c_, d) for a, b, c_, d in faces]
    return c, np.array(tris)


def _sphere(centre, r, nu=8, nv=6):
    pts = [centre + [0, r, 0]]
    for i in range(1, nv):
        th = math.pi * i / nv
        for k in range(nu):
            ph = 2 * math.pi * k / nu
            pts.append(centre + r * np.array([math.sin(th) * math.cos(ph), math.cos(th), math.sin(th) * math.sin(ph)]))
    pts.append(centre - [0, r, 0])
    tris = []
    for k in range(nu):
        tris.append((0, 1 + (k + 1) % nu, 1 + k))
    for i in range(nv - 2):
        for k in range(nu):
            a, b = 1 + i * nu + k, 1 + i * nu + (k + 1) % nu
            tris += [(a, b, b + nu), (a, b + nu, a + nu)]
    last = len(pts) - 1
    base = 1 + (nv - 2) * nu
    for k in range(nu):
        tris.append((last, base + k, base + (k + 1) % nu))
    return np.array(pts), np.array(tris)


def make_body_glb(path, head_only=False):
    joints, parents = bg3_joints()
    names = list(joints)
    world = {}
    for n in names:
        h, t = joints[n]
        world[n] = fitting.mat4(_aim(t - h), h)
    w = G.GlbWriter()
    root = w.add_node({"name": "Dummy_Root", "children": []}, root=True)
    idx = {}
    for n in names:
        idx[n] = len(w.json["nodes"])
        w.json["nodes"].append({})
    for n in names:
        p = parents.get(n)
        pw = world[p] if p else np.eye(4)
        local = np.linalg.inv(pw) @ world[n]
        node = {"name": n, "translation": [float(x) for x in local[:3, 3]],
                "rotation": [float(x) for x in G.mat3_to_quat(local[:3, :3])]}
        kids = [idx[c] for c, pp in parents.items() if pp == n]
        if kids:
            node["children"] = kids
        w.json["nodes"][idx[n]] = node
        if not p:
            w.json["nodes"][root]["children"].append(idx[n])
    ibm = np.array([np.linalg.inv(world[n]).T.ravel() for n in names], np.float32)
    w.json["skins"].append({"joints": [idx[n] for n in names], "inverseBindMatrices": w.accessor(ibm, "MAT4")})
    pos, tris, jnt = [], [], []
    for k, n in enumerate(names):
        if head_only and n not in ("Head_M", "Neck_M"):
            continue
        if not head_only and n == "Head_M":
            continue
        h, t = joints[n]
        if n == "Head_M":
            v, f = _sphere(to_gltf((0, -0.01, 1.66)), 0.1)
        else:
            v, f = _cube((h + t) / 2, 0.03 if "Finger" in n else 0.07)
        tris.append(f + sum(len(x) for x in pos))
        pos.append(v)
        jnt.append(np.full(len(v), k))
    pos = np.concatenate(pos)
    tris = np.concatenate(tris)
    nrm = fitting._vertex_normals(pos, tris)
    joints4 = np.zeros((len(pos), 4), np.int64)
    joints4[:, 0] = np.concatenate(jnt)
    weights = np.zeros((len(pos), 4), np.float32)
    weights[:, 0] = 1
    name = "HUM_F_NKD_Head_A" if head_only else "HUM_F_NKD_Body_A"
    mi = w.add_mesh(name, pos.astype(np.float32), nrm.astype(np.float32), np.zeros((len(pos), 2), np.float32),
                    joints4, weights, tris)
    w.add_node({"name": name, "mesh": mi, "skin": 0}, root=True)
    order = {n: i + 1 for i, n in enumerate(names)}
    w.json["scenes"][0]["extensions"] = {"EXT_lslib_profile": {
        "MetadataVersion": 3, "SkeletonResourceID": SKEL_ID, "BoneOrder": order, "ModelName": name}}
    w.json["extensionsUsed"] = ["EXT_lslib_profile"]
    w.write(path)


# ------------------------------------------------------------------ fake resource banks
def A(id_, typ, val):
    return (id_, typ, val)


def resource(attrs, kids=None):
    return lsx.make_node("Resource", attrs, kids)


HEAD_SKEL_ID = "11111111-0000-0000-0000-0000000000aa"
HEAD_CCAV = "33333333-0000-0000-0000-000000000001"


def appearance_visuals_lsx():
    """The game's CharacterCreationAppearanceVisuals file (heads, hair, beards...)."""
    def entry(uid, slot, visual):
        return lsx.make_node("CharacterCreationAppearanceVisual", [
            A("BodyShape", "uint8", "0"), A("BodyType", "uint8", "1"),
            A("DisplayName", "TranslatedString", ""), A("HeadAppearanceUUID", "guid", ""),
            A("RaceUUID", "guid", "0eb594cb-8820-4be6-a58d-8be7a1a98fba"), A("SlotName", "FixedString", slot),
            A("UUID", "guid", uid), A("VisualResource", "guid", visual)])
    root = ET.Element("save")
    ET.SubElement(root, "version", {"major": "4", "minor": "0", "revision": "9", "build": "322"})
    reg = ET.SubElement(root, "region", {"id": "CharacterCreationAppearanceVisuals"})
    top = lsx.make_node("CharacterCreationAppearanceVisuals", [], [
        entry(HEAD_CCAV, "Head", HEAD_ID), entry("33333333-0000-0000-0000-000000000002", "Hair", HAIR_ID),
        entry("33333333-0000-0000-0000-000000000003", "Piercing", HAIR_ID),
        entry("33333333-0000-0000-0000-000000000004", "Beard", HAIR_ID),
        entry("33333333-0000-0000-0000-000000000005", "Horns", HAIR_ID),
        entry("33333333-0000-0000-0000-000000000006", "Tail", HAIR_ID)])
    reg.append(top)
    return ET.tostring(root, encoding="unicode").encode("utf-8")


def make_banks():
    doc = lsx.Document()
    body_src = MODEL_DIR + "/HUM_F_NKD_Body_A.GR2"
    doc.add("VisualBank", resource([
        A("AttachBone", "FixedString", ""), A("BlueprintInstanceResourceID", "FixedString", ""),
        A("BoundsMax", "fvec3", "0.5 1.8 0.2"), A("BoundsMin", "fvec3", "-0.5 0 -0.2"),
        A("ID", "FixedString", BODY_ID), A("Name", "LSString", "HUM_F_NKD_Body_A"),
        A("SkeletonResource", "FixedString", SKEL_ID), A("Slot", "FixedString", "Body"),
        A("SourceFile", "LSWString", body_src),
        A("Template", "FixedString", MODEL_DIR + "/HUM_F_NKD_Body_A.Dummy_Root.0"),
    ], [lsx.make_node("Objects", [A("LOD", "uint8", "0"), A("MaterialID", "FixedString", BODY_MAT),
                                  A("ObjectID", "FixedString", "HUM_F_NKD_Body_A.HUM_F_NKD_Body_A_Mesh.0")]),
        lsx.make_node("Objects", [A("LOD", "uint8", "1"), A("MaterialID", "FixedString", BODY_MAT),
                                  A("ObjectID", "FixedString", "HUM_F_NKD_Body_A.HUM_F_NKD_Body_A_Mesh.1")])]))
    doc.add("VisualBank", resource([
        A("AttachBone", "FixedString", ""), A("ID", "FixedString", HEAD_ID), A("Name", "LSString", "HUM_F_NKD_Head_A"),
        A("NeedsSkeletonRemap", "bool", "True"), A("SkeletonResource", "FixedString", HEAD_SKEL_ID),
        A("Slot", "FixedString", "Head"),
        A("SourceFile", "LSWString", MODEL_DIR + "/HUM_F_NKD_Head_A.GR2"),
        A("Template", "FixedString", MODEL_DIR + "/HUM_F_NKD_Head_A.Dummy_Root.0")],
        [lsx.make_node("Objects", [A("LOD", "uint8", "0"), A("MaterialID", "FixedString", BODY_MAT),
                                   A("ObjectID", "FixedString", "HUM_F_NKD_Head_A.HUM_F_NKD_Head_A_Mesh.0")])]))
    doc.add("VisualBank", resource([
        A("ID", "FixedString", HAIR_ID), A("Name", "LSString", "HUM_F_Hair_Long_A"),
        A("SourceFile", "LSWString", MODEL_DIR + "/HUM_F_Hair_Long_A.GR2")],
        [lsx.make_node("Objects", [A("LOD", "uint8", "0"), A("MaterialID", "FixedString", HAIR_MAT),
                                   A("ObjectID", "FixedString", "Hair.0")])]))
    for mid, name in ((BODY_MAT, "CHAR_Skin_Body"), (HAIR_MAT, "CHAR_Hair")):
        doc.add("MaterialBank", resource([
            A("DiffusionProfileUUID", "FixedString", ""), A("ID", "FixedString", mid),
            A("MaterialType", "uint8", "0" if mid == BODY_MAT else "2"), A("Name", "LSString", name),
            A("SourceFile", "LSWString", "Public/Shared/Assets/Materials/Characters/%s.lsf" % name)], [
            lsx.make_node("Texture2DParameters", [A("Enabled", "bool", "True"), A("ExportAsPreset", "bool", "False"),
                                                  A("GroupName", "FixedString", ""), A("ID", "FixedString", TEX_ID),
                                                  A("ParameterName", "FixedString", "BaseColor")]),
            lsx.make_node("Texture2DParameters", [A("ID", "FixedString", "99999999-0000-0000-0000-00000000000a"),
                                                  A("ParameterName", "FixedString", "NormalMap")]),
            lsx.make_node("Texture2DParameters", [A("ID", "FixedString", "99999999-0000-0000-0000-00000000000b"),
                                                  A("ParameterName", "FixedString", "PhysicalMap")]),
            lsx.make_node("VirtualTextureParameters", [A("ID", "FixedString", "vt"),
                                                       A("ParameterName", "FixedString", "VT")]),
            lsx.make_node("ScalarParameters", [A("ParameterName", "FixedString", "Roughness"),
                                               A("Value", "float", "0.5")]),
        ]))
    doc.add("TextureBank", resource([
        A("Depth", "int32", "1"), A("Height", "int32", "1024"), A("ID", "FixedString", TEX_ID),
        A("Localized", "bool", "False"), A("Name", "LSString", "HUM_F_Body_BM"), A("SRGB", "bool", "True"),
        A("SourceFile", "LSWString", "Generated/Public/Shared/Assets/Textures/HUM_F_Body_BM.DDS"),
        A("Streaming", "bool", "True"), A("Template", "FixedString", "HUM_F_Body_BM"), A("Type", "int32", "0"),
        A("Width", "int32", "1024")]))
    doc.add("SkeletonBank", resource([
        A("ID", "FixedString", SKEL_ID), A("Name", "LSString", "HUM_F_Base"),
        A("SourceFile", "LSWString", MODEL_DIR + "/HUM_F_Base.GR2"),
        A("SpringResourceID", "FixedString", ""),
        A("Template", "FixedString", MODEL_DIR + "/HUM_F_Base.Dummy_Root.0")]))
    slot = lambda s, v: lsx.make_node("Slots", [A("Bone", "FixedString", ""), A("Slot", "FixedString", s),
                                               A("VisualResource", "FixedString", v)])
    doc.add("CharacterVisualBank", resource([
        A("BaseVisual", "FixedString", BODY_ID), A("BodySetVisual", "FixedString", ""),
        A("ID", "FixedString", CV1), A("Name", "LSString", "HUM_F_Npc_Two"),
        A("ShowEquipmentVisuals", "bool", "True")],
        [slot("Head", HEAD_ID), slot("Hair", HAIR_ID),
         lsx.make_node("MaterialOverrides", [A("MaterialResource", "FixedString", BODY_MAT)])]))
    doc.add("CharacterVisualBank", resource([
        A("BaseVisual", "FixedString", BODY_ID), A("ID", "FixedString", CV2), A("Name", "LSString", "HUM_F_Npc_One"),
        A("ShowEquipmentVisuals", "bool", "True")], [slot("Head", HEAD_ID)]))
    return doc


SHADOWHEART = "3ed74f06-3c60-42dc-83f6-f034cb47c679"
KARLACH = "2c76687d-93a2-477b-8b18-8a14b549304c"
RACE_HALFELF, RACE_HIGHHALFELF, RACE_TIEFLING = ("45f4ac10-3c89-4fb2-b37d-f973bb9110c0",
                                                 "30fe3d3a-4bd0-4ae1-a5a7-e7b9fe0b5e2d",
                                                 "b6dccbed-30f3-424b-a181-c4540cf38197")


def _lsx_nodes(region, kind, rows):
    out = ['<?xml version="1.0" encoding="utf-8"?>', '<save>', '<version major="4" minor="0" revision="9" build="330"/>',
           '<region id="%s"><node id="root"><children>' % region]
    for row in rows:
        out.append('<node id="%s">' % kind + "".join(
            '<attribute id="%s" type="%s" value="%s"/>' % (k, t, v) for k, t, v in row) + '</node>')
    out.append('</children></node></region></save>')
    return "\n".join(out).encode()


def origins_lsx():
    o = lambda name, uid, race, bt, bs: [("BodyShape", "uint8", bs), ("BodyType", "uint8", bt),
                                         ("GlobalTemplate", "guid", uid), ("Name", "FixedString", name),
                                         ("RaceUUID", "guid", race), ("UUID", "guid", lsx.new_uuid())]
    return _lsx_nodes("Origins", "Origin", [
        o("ShadowHeart", SHADOWHEART, RACE_HIGHHALFELF, "1", "0"),
        o("Karlach", KARLACH, RACE_TIEFLING, "1", "1"),
        o("Generic", "", RACE_HALFELF, "0", "0"),
    ])


def races_lsx():
    r = lambda name, uid, parent="": [("Name", "FixedString", name), ("ParentGuid", "guid", parent),
                                      ("UUID", "guid", uid)]
    return _lsx_nodes("Races", "Race", [r("HalfElf", RACE_HALFELF), r("HighHalfElf", RACE_HIGHHALFELF, RACE_HALFELF),
                                        r("Tiefling", RACE_TIEFLING)])


def make_fake_game(root):
    game = os.path.join(root, "Baldurs Gate 3")
    data = os.path.join(game, "Data")
    os.makedirs(data)
    os.makedirs(os.path.join(game, "bin"))
    glbs = os.path.join(root, "glb")
    os.makedirs(glbs)
    make_body_glb(os.path.join(glbs, "body.glb"))
    make_body_glb(os.path.join(glbs, "head.glb"), head_only=True)
    banks = os.path.join(root, "banks.lsx")
    make_banks().write(banks)
    real = os.environ.get("REAL_DIVINE")
    if real:  # store real LSF / GR2 files made by LSLib itself
        dv = tools.Divine(real)
        dv.convert_resource(banks, os.path.join(root, "banks.lsf"))
        banks = os.path.join(root, "banks.lsf")
        for n in ("body", "head"):
            dv.glb_to_gr2(os.path.join(glbs, n + ".glb"), os.path.join(glbs, n + ".gr2"))
            shutil.copy(os.path.join(glbs, n + ".gr2"), os.path.join(glbs, n + ".glb.model"))
    with open(banks, "rb") as f:
        bank_bytes = f.read()
    lspk.write_package(os.path.join(data, "Shared.pak"), [
        ("Public/Shared/Content/Assets/Characters/[PAK]_Humans/_merged.lsf", bank_bytes),
        ("Public/Shared/Content/Something/Else.lsf", b"<save/>"),
        ("Public/Shared/Stats/Generated/Data/Armor.txt", b"x"),
        ("Public/Shared/Origins/Origins.lsx", origins_lsx()),
        ("Public/Shared/Races/Races.lsx", races_lsx()),
        ("Public/Shared/CharacterCreation/CharacterCreationAppearanceVisuals.lsx", appearance_visuals_lsx()),
    ])
    ext = ".gr2" if real else ".glb"
    with open(os.path.join(glbs, "body" + ext), "rb") as f:
        body = f.read()
    with open(os.path.join(glbs, "head" + ext), "rb") as f:
        head = f.read()
    if not real:
        # The game's real models are compressed: reading them needs the game's own
        # granny2.dll (in its bin folder), which the stand-in converter checks for.
        body, head = b"GRANNY-COMPRESSED:" + body, b"GRANNY-COMPRESSED:" + head
        with open(os.path.join(game, "bin", "granny2.dll"), "wb") as f:
            f.write(b"MZ stand-in")
    lspk.write_package(os.path.join(data, "Models.pak"), [
        (MODEL_DIR + "/HUM_F_NKD_Body_A.GR2", body),
        (MODEL_DIR + "/HUM_F_NKD_Head_A.GR2", head),
    ])
    if real:
        return game, real, _profile(root)
    # fake Divine.exe
    if sys.platform == "win32":
        divine = os.path.join(root, "Divine.cmd")
        with open(divine, "w") as f:
            f.write('@set "FAKE_DIVINE_DIR=%%~dp0"\r\n@"%s" "%s" %%*\r\n'
                    % (sys.executable, os.path.join(HERE, "fake_divine.py")))
    else:
        divine = os.path.join(root, "Divine.exe")
        with open(divine, "w") as f:
            f.write("#!/bin/sh\nFAKE_DIVINE_DIR=\"$(dirname \"$0\")\" exec \"%s\" \"%s\" \"$@\"\n"
                    % (sys.executable, os.path.join(HERE, "fake_divine.py")))
        os.chmod(divine, os.stat(divine).st_mode | stat.S_IEXEC)
    return game, divine, _profile(root)


def _profile(root):
    """User profile with a Patch 7 style modsettings.lsx."""
    local = os.path.join(root, "LocalAppData")
    prof = os.path.join(local, "Larian Studios", "Baldur's Gate 3", "PlayerProfiles", "Public")
    os.makedirs(prof)
    with open(os.path.join(prof, "modsettings.lsx"), "w", encoding="utf-8") as f:
        f.write("""<?xml version="1.0" encoding="UTF-8"?>
<save>
    <version major="4" minor="7" revision="1" build="3"/>
    <region id="ModuleSettings">
        <node id="root">
            <children>
                <node id="Mods">
                    <children>
                        <node id="ModuleShortDesc">
                            <attribute id="Folder" type="LSString" value="GustavX"/>
                            <attribute id="MD5" type="LSString" value=""/>
                            <attribute id="Name" type="LSString" value="GustavX"/>
                            <attribute id="PublishHandle" type="uint64" value="0"/>
                            <attribute id="UUID" type="guid" value="cb555efe-2d9e-131f-8195-a89329d218ea"/>
                            <attribute id="Version64" type="int64" value="36028797018963968"/>
                        </node>
                    </children>
                </node>
            </children>
        </node>
    </region>
</save>
""")
    return local


# ------------------------------------------------------------------ checks
def glb_json(data):
    clen, _ = struct.unpack_from("<I4s", data, 12)
    return json.loads(data[20:20 + clen])


def accessor_minmax(js, data, acc_index):
    acc = js["accessors"][acc_index]
    return acc.get("min"), acc.get("max")


def accessor(js, blob, idx):
    import numpy as np
    acc = js["accessors"][idx]
    bv = js["bufferViews"][acc["bufferView"]]
    clen, _ = struct.unpack_from("<I4s", blob, 12)
    bin_off = 20 + clen + 8
    comp = {5126: np.float32, 5123: np.uint16, 5121: np.uint8, 5125: np.uint32}[acc["componentType"]]
    n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[acc["type"]]
    start = bin_off + bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride")
    itemsize = np.dtype(comp).itemsize * n
    if stride and stride != itemsize:
        raw = np.frombuffer(blob, np.uint8, count=stride * acc["count"], offset=start).reshape(-1, stride)
        return raw[:, :itemsize].copy().view(comp).reshape(acc["count"], n)
    return np.frombuffer(blob, comp, count=acc["count"] * n, offset=start).reshape(acc["count"], n)


def skeleton_of(blob):
    """joint name -> 4x4 world bind matrix (glTF Y-up space)."""
    import numpy as np
    js = glb_json(blob)
    skin = js["skins"][0]
    ibm = accessor(js, blob, skin["inverseBindMatrices"]).reshape(-1, 4, 4)
    out = {}
    for k, j in enumerate(skin["joints"]):
        out[js["nodes"][j]["name"]] = np.linalg.inv(ibm[k].T)
    return js, out


def check_fit(base_blob, body_blob, keep=True):
    import numpy as np
    js, sk = skeleton_of(base_blob)
    _bjs, bsk = skeleton_of(body_blob)
    # bone orientations identical to the game skeleton (animations stay valid)
    worst = 0.0
    for name, m in sk.items():
        r1 = m[:3, :3] / np.linalg.norm(m[:3, :3], axis=0)
        r2 = bsk[name][:3, :3] / np.linalg.norm(bsk[name][:3, :3], axis=0)
        worst = max(worst, float(np.abs(r1 - r2).max()))
    print("max bone orientation difference vs game skeleton: %.4f" % worst)
    assert worst < 1e-3, "bone orientations changed"
    # arm hangs like the game's A-pose
    for side in ("_L", "_R"):
        d = sk["Wrist" + side][:3, 3] - sk["Shoulder" + side][:3, 3]
        bd = bsk["Wrist" + side][:3, 3] - bsk["Shoulder" + side][:3, 3]
        cos = float(d @ bd / np.linalg.norm(d) / np.linalg.norm(bd))
        print("arm%s direction vs game: cos=%.4f  length %.3f (game %.3f)" % (side, cos, np.linalg.norm(d), np.linalg.norm(bd)))
        assert cos > 0.995, "arm not posed like the game body"
        if not keep:
            assert abs(np.linalg.norm(d) - np.linalg.norm(bd)) < 0.005, "shared skeleton must keep game limb lengths"
    # skinned hand vertices sit at the wrist
    names = [js["nodes"][j]["name"] for j in js["skins"][0]["joints"]]
    wrist = names.index("Wrist_L")
    best = None
    for mesh in js["meshes"]:
        at = mesh["primitives"][0]["attributes"]
        pos = accessor(js, base_blob, at["POSITION"])
        jo = accessor(js, base_blob, at["JOINTS_0"])
        we = accessor(js, base_blob, at["WEIGHTS_0"])
        sel = ((jo == wrist) & (we > 0.6)).any(axis=1)
        if sel.sum():
            dist = np.linalg.norm(pos[sel] - sk["Wrist_L"][:3, 3], axis=1)
            best = dist if best is None else np.concatenate([best, dist])
        s = we.sum(axis=1)
        assert np.allclose(s[s > 0], 1, atol=0.02), "weights not normalized"
        assert (s > 0).all(), "vertex without weights in " + mesh["name"]
    assert best is not None, "no vertices weighted to Wrist_L"
    print("Wrist_L vertices: %d, median distance to joint %.3f m, max %.3f" % (len(best), np.median(best), best.max()))
    assert np.median(best) < 0.12 and best.max() < 0.2, "hand vertices are not at the wrist"


def to_text_formats(files, root):
    """Real-LSLib mode: turn the pak's GR2 / LSF back into glb / LSX with LSLib for inspection."""
    dv = tools.Divine(os.environ["REAL_DIVINE"])
    work = os.path.join(root, "roundtrip")
    out = {}
    for name, data in files.items():
        low = name.lower()
        if low.endswith((".gr2", ".lsf")):
            src = os.path.join(work, name)
            os.makedirs(os.path.dirname(src), exist_ok=True)
            with open(src, "wb") as f:
                f.write(data)
            if low.endswith(".gr2"):
                assert data[:4] != b"glTF", "not converted to GR2"
                try:
                    dv.gr2_to_glb(src, src + ".glb")
                    glb = src + ".glb"
                except tools.ToolError as e:
                    # LSLib's GR2->glTF exporter lets SharpGLTF merge vertices that became identical
                    # after GR2 quantization without remapping indices. Prove the GR2 parses with the
                    # Collada exporter instead, and inspect the glb that was converted.
                    assert "out of bounds" in str(e), e
                    dv.run("-a", "convert-model", "-s", src, "-d", src + ".dae", "-i", "gr2", "-o", "dae")
                    stage = [d for d in os.listdir(os.path.join(root, "out")) if d.startswith("build_")][0]
                    glb = os.path.join(root, "out", stage, os.path.basename(src)[:-4] + ".glb")
                    print("note: %s checked via Collada (LSLib glTF export limitation)" % os.path.basename(src))
                with open(glb, "rb") as f:
                    data = f.read()
            else:
                assert data[:5] != b"<?xml", "not converted to LSF"
                dv.convert_resource(src, src + ".lsx")
                with open(src + ".lsx", "rb") as f:
                    data = f.read()
        out[name] = data
    return out


def check_granny(vrm):
    """The game's models are compressed and need granny2.dll. When the game folder has
    none, the program downloads it (LSLib v1.15.13); if that fails, the build stops with
    a clear message. The download is served from a local zip here."""
    import functools
    import hashlib
    import urllib.request
    import zipfile

    def fresh():
        root = tempfile.mkdtemp(prefix="vroidtest_granny_")
        game_dir, divine, local = make_fake_game(root)
        os.remove(os.path.join(game_dir, "bin", "granny2.dll"))
        os.environ["LOCALAPPDATA"] = local
        _info, parts = build.part_options(vrm)
        return root, divine, {"vrm": vrm, "body_type": "HUM_F", "name": "Granny Test",
                              "out_dir": os.path.join(root, "out"), "game_dir": game_dir,
                              "divine": divine, "parts": parts, "install": False}

    original = tools.download_granny
    try:
        # 1. no granny2.dll anywhere and the download fails: clear message
        root, divine, opts = fresh()
        tools.download_granny = lambda *a, **k: (_ for _ in ()).throw(OSError("offline"))
        try:
            build.Builder(opts, lambda m: print("[build]", m)).run()
            raise AssertionError("the build should fail without granny2.dll")
        except tools.ToolError as e:
            msg = str(e)
            assert "granny2.dll" in msg and "automatically" in msg, msg
            print("missing granny2.dll reported clearly:", msg.splitlines()[0][:100])

        # 2. downloaded from the release zip, checked against its fingerprint
        dll = b"MZ stand-in granny"
        zpath = os.path.join(root, "ExportTool-v1.15.13.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("ExportTool-v1.15.13/granny2.dll", dll)
            z.writestr("ExportTool-v1.15.13/Tools/granny2.dll", dll)
            z.writestr("ExportTool-v1.15.13/Tools/Divine.exe", b"x")
        url = "file:" + urllib.request.pathname2url(os.path.abspath(zpath))
        # a file that does not match the fingerprint is refused
        try:
            original(os.path.join(root, "refused"), print, url=url)
            raise AssertionError("a granny2.dll with the wrong fingerprint was accepted")
        except tools.ToolError as e:
            assert "not the expected file" in str(e), e
        assert not os.path.exists(os.path.join(root, "refused", "granny2.dll"))
        root, divine, opts = fresh()
        tools.download_granny = functools.partial(original, url=url, sha256=hashlib.sha256(dll).hexdigest())
        result = build.Builder(opts, lambda m: print("[build]", m)).run()
        with open(os.path.join(os.path.dirname(divine), "granny2.dll"), "rb") as f:
            assert f.read() == dll
        print("granny2.dll downloaded and used:", result["message"][:60])
    finally:
        tools.download_granny = original


def run(vrm, keep=True):
    root = tempfile.mkdtemp(prefix="vroidtest_")
    game_dir, divine, local = make_fake_game(root)
    os.environ["LOCALAPPDATA"] = local
    os.environ["FAKE_DIVINE_LOG"] = os.path.join(root, "divine.log")
    out = os.path.join(root, "out")
    os.makedirs(out)
    _info, parts = build.part_options(vrm)
    print("parts:", json.dumps(parts, indent=0))
    opts = {"vrm": vrm, "body_type": "HUM_F", "name": "Test Girl", "out_dir": out, "game_dir": game_dir,
            "divine": divine, "keep_proportions": keep, "conform": 0.0, "height_mode": "TOTAL",
            "height_scale": 1.0, "parts": parts, "install": True, "keep_stage": True,
            "runtime_pak": RUNTIME_PAK}
    result = build.Builder(opts, lambda m: print("[build]", m)).run()
    print(result["message"])
    if not os.environ.get("REAL_DIVINE"):
        # the game's granny2.dll was put next to the converter, where Windows looks first
        assert os.path.isfile(os.path.join(os.path.dirname(divine), "granny2.dll")), "granny2.dll not provided"

    files = lspk.read_package(result["pak"])
    if os.environ.get("REAL_DIVINE"):
        files = to_text_formats(files, root)
    names = sorted(files)
    print("\n".join(names))
    folder = "VRoidAvatar_" + result["id"]
    desc = json.loads(files["Mods/%s/VRoidAvatar.json" % folder])
    print(json.dumps({k: v for k, v in desc.items() if k != "Combos"}, indent=1))
    assert desc["Format"] == 1 and desc["Combos"]["0"]["Appearance"]
    n_opt = len(desc["OptionalParts"])
    assert len(desc["Combos"]) == 1 << n_opt
    assert desc["Expressions"].get("aa"), "lip sync shape missing"
    assert desc["Expressions"].get("blink"), "blink shape missing"
    ET.fromstring(files["Mods/%s/meta.lsx" % folder])

    gr2s = [n for n in names if n.endswith(".GR2")]
    assert any(n.endswith("_Base.GR2") for n in gr2s)
    joints_ok = set(bg3_joints()[0])
    heights = []
    for n in gr2s:
        js = glb_json(files[n])
        skin_joints = {js["nodes"][j]["name"] for j in js["skins"][0]["joints"]}
        extra = skin_joints - joints_ok
        assert not extra, "non-BG3 bones exported: %s" % sorted(extra)[:10]
        for mesh in js["meshes"]:
            mn, mx = accessor_minmax(js, files[n], mesh["primitives"][0]["attributes"]["POSITION"])
            heights.append((mesh["name"], mn[1], mx[1]))
            names_t = (mesh.get("extras") or {}).get("targetNames", [])
            if names_t:
                print("  %s morphs: %d (%s...)" % (mesh["name"], len(names_t), ", ".join(names_t[:4])))
    for n in (gr2s if not os.environ.get("REAL_DIVINE") else []):  # skeleton found by Template name
        js = glb_json(files[n])
        tops = [js["nodes"][i].get("name") for i in js["scenes"][0]["nodes"] if "mesh" not in js["nodes"][i]]
        assert tops == ["Dummy_Root"], "skeleton top node should be Dummy_Root, got %s" % tops
    if os.environ.get("REAL_DIVINE"):
        stage = [d for d in os.listdir(os.path.join(root, "out")) if d.startswith("build_")][0]
        for dirpath, _d, fnames in os.walk(os.path.join(root, "out", stage, "pak")):
            for fn in fnames:
                if fn.endswith(".GR2"):
                    r = subprocess.run([os.environ["REAL_DIVINE"], "-g", "bg3", "-a", "convert-model", "-s",
                                        os.path.join(dirpath, fn), "-d", os.path.join(root, "chk.dae"),
                                        "-i", "gr2", "-o", "dae"], capture_output=True, text=True)
                    assert "with skeleton Dummy_Root" in r.stdout + r.stderr, (fn, r.stdout, r.stderr)
    base = [n for n in gr2s if n.endswith("_Base.GR2")][0]
    ref = os.path.join(root, "glb", "body.glb")
    if os.environ.get("REAL_DIVINE"):
        ref = os.path.join(root, "glb", "body_roundtrip.glb")
        tools.Divine(os.environ["REAL_DIVINE"]).gr2_to_glb(os.path.join(root, "glb", "body.gr2"), ref)
    with open(ref, "rb") as f:
        check_fit(files[base], f.read(), keep)
    top = max(h[2] for h in heights)
    bottom = min(h[1] for h in heights)
    print("avatar height in game space: %.3f .. %.3f" % (bottom, top))
    assert abs(top - 1.76) < 0.08, "avatar should be scaled to the game head height (~1.76), got %.3f" % top
    assert bottom > -0.08, "feet below the ground: %.3f" % bottom

    res = ET.fromstring(files["Public/%s/Content/Assets/Characters/[PAK]_VRoid_%s/_merged.lsf" % (folder, result["id"])])
    regions = {r.get("id") for r in res.findall("region")}
    assert {"VisualBank", "MaterialBank", "TextureBank", "SkeletonBank"} <= regions, regions
    assert "SkeletonBank" in regions, "the avatar has a rig of its own"
    assert "CharacterVisualBank" not in regions, "the character's own visual is never replaced"
    own_skel = lsx.attr(lsx.bank_resources(res, "SkeletonBank")[0], "ID")
    visuals = {lsx.attr(v, "ID"): v for v in lsx.bank_resources(res, "VisualBank")}
    assert set(visuals) == set(desc["Visuals"])
    for vid in desc["Visuals"]:
        v = visuals[vid]
        assert lsx.attr(v, "SkeletonResource") == own_skel and lsx.attr(v, "NeedsSkeletonRemap") == "True"
        assert lsx.children(v, "Objects")
    assert not any(n.startswith("Public/%s/RootTemplates" % folder) for n in names), "no templates any more"
    # the avatar's parts are character-creation appearance visuals, like heads and hair
    cc = ET.fromstring(files["Public/%s/CharacterCreation/CharacterCreationAppearanceVisuals.lsx" % folder])
    entries = [n for n in cc.iter("node") if lsx.attr(n, "SlotName") is not None]
    assert len(entries) == 1 + n_opt
    assert {lsx.attr(n, "UUID") for n in entries} == set(desc["Appearance"])
    assert {lsx.attr(n, "VisualResource") for n in entries} == set(desc["Visuals"])
    slots = [lsx.attr(n, "SlotName") for n in entries]
    assert slots[0] == "Head" and len(set(slots)) == len(slots), slots
    assert all(lsx.attr(n, "RaceUUID") == "00000000-0000-0000-0000-000000000000" for n in entries)
    assert set(desc["Slots"]) == set(slots)
    for m, combo in desc["Combos"].items():
        assert combo["Appearance"][0] == [lsx.attr(n, "UUID") for n in entries][0]
        assert len(combo["Appearance"]) == 1 + bin(int(m)).count("1")
    for mat in lsx.bank_resources(res, "MaterialBank"):
        assert not lsx.children(mat, "VirtualTextureParameters")
    tex_ids = {lsx.attr(t, "ID") for t in lsx.bank_resources(res, "TextureBank")}
    for mat in lsx.bank_resources(res, "MaterialBank"):
        for p in lsx.children(mat, "Texture2DParameters"):
            assert lsx.attr(p, "ID") in tex_ids, "material points to a missing texture"
    for t in lsx.bank_resources(res, "TextureBank"):
        assert lsx.attr(t, "SourceFile") in files, lsx.attr(t, "SourceFile")
    for v in lsx.bank_resources(res, "VisualBank"):
        if lsx.attr(v, "ID") in desc["Visuals"]:
            assert lsx.attr(v, "SourceFile") in files
        else:  # the game's rig, from the game's own files
            assert lsx.attr(v, "SourceFile") == MODEL_DIR + "/HUM_F_NKD_Body_A.GR2", lsx.attr(v, "SourceFile")

    # install + activation
    mods = os.path.join(local, "Larian Studios", "Baldur's Gate 3", "Mods")
    assert os.path.isfile(os.path.join(mods, folder + ".pak"))
    ms = open(os.path.join(local, "Larian Studios", "Baldur's Gate 3", "PlayerProfiles", "Public",
                           "modsettings.lsx"), encoding="utf-8").read()
    assert build.RUNTIME_MOD[2] in ms and desc["ModUUID"] in ms and "GustavX" in ms
    assert os.path.isfile(os.path.join(mods, "VRoidAvatars.pak"))
    print("OK -", root)
    return root


if __name__ == "__main__":
    if not os.environ.get("REAL_DIVINE"):
        check_granny(sys.argv[1])
    run(sys.argv[1], keep="--shared-skeleton" not in sys.argv)
