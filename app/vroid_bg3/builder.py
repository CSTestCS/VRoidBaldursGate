"""Builds an installable avatar pack (.pak + BG3 Mod Manager .zip) from a VRM file."""

import hashlib
import io
import json
import os
import re
import shutil
import time
import uuid
import zipfile

import numpy as np

from . import dds, fitting, game, gamedata, lspk, lsx, tools
from . import gltf as G
from . import vrm as vrmlib

# Raised when packs must be built again (2: skeleton named as the game expects;
# 3: the game's skeleton resource, so animations play; 4: the game rig stays, the
# avatar's own rig follows it; 5: the character is never changed, the avatar is
# attached like a character-creation head).
PACK_GENERATION = 5


def bank_path(folder, avatar_id):
    """Where the game reads the avatar's visual/material/texture bank. The game only loads
    banks inside a folder named "[PAK]_<name>" (packs from 1.2.3 and older lacked it, so
    nothing of the avatar loaded and the character became invisible)."""
    return "Public/%s/Content/Assets/Characters/[PAK]_VRoid_%s/_merged.lsf" % (folder, avatar_id)


# Avatar packs declare no dependency on the VRoid Avatars mod: the game switched a
# pack that did off again, while keeping the mod itself (the pack only holds
# resources; the mod finds it through the load order).
RUNTIME_MOD = ("VRoidAvatars", "VRoid Avatars", "e8cc6df1-1331-4003-8155-d4c91f1290cc", str((1 << 55) + (8 << 47)))
MAX_OPTIONAL_PARTS = 5
NULL_GUID = "00000000-0000-0000-0000-000000000000"
# Character-creation slots the avatar's parts are attached in: the body in the head's
# slot (it replaces the character's own head), its outfit parts in the others.
APPEARANCE_SLOTS = ("Head", "Hair", "Beard", "Piercing", "Horns", "Tail", "Private Parts")
ALPHA_HINTS = ("hair", "lash", "brow", "highlight", "eyeline", "line", "ribbon", "lace", "acc")


class BuildError(Exception):
    pass


def safe_name(s, limit=32):
    s = re.sub(r"[^A-Za-z0-9_]+", "_", s or "").strip("_")
    return (s or "Avatar")[:limit]


def fvec3(v):
    return "%.6f %.6f %.6f" % tuple(float(x) for x in v)


def scene_profile(g):
    for sc in g.json.get("scenes", []):
        ext = (sc.get("extensions") or {}).get("EXT_lslib_profile")
        if ext:
            return ext
    return {}


def decode_image(data):
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGBA")
    return np.asarray(img, dtype=np.uint8)


def base_color_source(js, material_index):
    """Image index of a material's base colour texture (glTF PBR or VRM 0.x MToon), or None."""
    mats = js.get("materials", [])
    if not (0 <= material_index < len(mats)):
        return None
    mat = mats[material_index]
    tex = ((mat.get("pbrMetallicRoughness") or {}).get("baseColorTexture") or {}).get("index")
    if tex is None:  # VRM 0.x MToon properties
        props = (js.get("extensions", {}).get("VRM", {}).get("materialProperties") or [])
        for pr in props:
            if pr.get("name") == mat.get("name"):
                tex = (pr.get("textureProperties") or {}).get("_MainTex")
    if tex is None:
        return None
    textures = js.get("textures", [])
    if not (0 <= tex < len(textures)):
        return None
    return textures[tex].get("source")


def part_options(vrm_path):
    """Default gear-slot settings for each material of a VRM: {material: {slot, show_when}}."""
    info = vrmlib.VrmInfo(vrm_path)
    out = {}
    for m in info.material_names():
        slot = vrmlib.guess_slot(m)
        if slot and not any(k in m.lower() for k in vrmlib.ALWAYS_PARTS):
            out[m] = {"slot": slot, "show_when": "Empty" if slot == "Underwear" else "Equipped"}
        else:
            out[m] = {"slot": "", "show_when": "Always"}
    return info, out


class Builder:
    def __init__(self, opts, log=print):
        """opts keys: vrm, body_type, name, out_dir, game_dir, divine, keep_proportions (bool),
        conform (0..1), height_mode ('TOTAL'|'SHOULDERS'), height_scale, parts (material ->
        {slot, show_when}), install (bool), runtime_pak (path of VRoidAvatars.pak to install)."""
        self.o = opts
        self.log = log

    # -- steps ----------------------------------------------------------------
    def run(self):
        o = self.o
        t0 = time.time()
        info = vrmlib.VrmInfo(o["vrm"])
        self.divine = o["divine"] if isinstance(o["divine"], tools.Divine) else tools.Divine(o["divine"])
        self.divine.use_game(o["game_dir"])  # the game's granny2.dll, for its compressed models
        gd = gamedata.GameData(self.divine, o["game_dir"], os.path.join(tools.tools_dir(), "cache"), self.log)
        self.gd = gd
        self.character = self.resolve_character(gd)
        name = safe_name(o.get("name") or info.title)
        short = hashlib.sha1((name + o["body_type"] + os.path.abspath(o["vrm"])).encode()).hexdigest()[:6]
        self.id = "%s_%s" % (name, short)
        self.folder = "VRoidAvatar_" + self.id
        self.prefix = "VRoid_" + self.id
        self.mod_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, "vroid-bg3/" + self.id))
        stage = os.path.join(o["out_dir"], "build_" + self.id)
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        self.stage = stage

        self.log("Reading game data for " + o["body_type"])
        body_info = gd.body_type(o["body_type"])
        self.body_info = body_info

        parts, world, final_scale = self.fit_avatar(info, body_info)
        groups = self.classify_parts(parts)
        models = self.export_models(world, groups)
        textures = self.export_textures(parts)
        descriptor = self.write_resources(info, body_info, groups, models, textures, parts, final_scale)
        self.display_name = descriptor["Name"]
        pak, zpath = self.package(descriptor)
        msg = "Built %s in %.0fs" % (descriptor["Name"], time.time() - t0)
        if o.get("install"):
            msg += ". " + self.install(pak)
        self.log(msg)
        if not o.get("keep_stage"):
            shutil.rmtree(stage, ignore_errors=True)
        return {"pak": pak, "zip": zpath, "id": self.id, "message": msg, "descriptor": descriptor}

    def resolve_character(self, gd):
        """The character this avatar replaces: {"Key", "Name"} or None (choose in game).
        For a companion, its real body type is taken from the game data."""
        ch = self.o.get("character")
        if not ch or not ch.get("Key"):
            return None
        ch = dict(ch)
        if ch["Key"] != game.PLAYER_KEY:
            try:
                found = next((c for c in gd.origins() if c["Uuid"] == ch["Key"]), None)
            except Exception as e:
                found = None
                self.log("Could not read the character list from the game data (%s); using the built-in one" % e)
            if found:
                ch["Name"] = found["Name"]
                if found["BodyType"] != self.o["body_type"]:
                    self.log("%s uses body type %s in your game; building for that" % (found["Name"], found["BodyType"]))
                    self.o["body_type"] = found["BodyType"]
        return ch

    def fit_avatar(self, info, body_info):
        o = self.o
        self.log("Loading the game body")
        self.body, bskel, _bparts = fitting.load_model(body_info["Glb"])
        self.bskel = bskel
        self.scene_ext = scene_profile(self.body)
        crown_b = None
        if body_info.get("HeadGlb") and os.path.isfile(body_info["HeadGlb"]):
            try:
                _hg, _hs, hparts = fitting.load_model(body_info["HeadGlb"])
                crown_b = fitting.crown_height(hparts, prefer=("head",))
            except Exception as e:
                self.log("Head model unreadable (%s); height will be estimated" % e)

        self.log("Loading the avatar")
        self.vrm, askel, parts = fitting.load_model(o["vrm"], skin_joints_only=False)
        if not parts:
            raise BuildError("The VRM has no meshes.")
        mapping = fitting.map_bones(info, askel, bskel)
        if "hips" not in mapping or "head" not in mapping:
            raise BuildError("Could not match the avatar's skeleton to the game skeleton (hips/head missing).")

        # face the same direction as the body
        f_a = fitting.forward_vector(askel.joints(), mapping, 0)
        f_b = fitting.forward_vector(bskel.joints(), mapping, 1)
        fitting.transform(askel, parts, fitting.mat4(fitting.yaw_between(f_a, f_b)))

        # make sure "left" means the same side on both skeletons
        aj, bj = askel.joints(), bskel.joints()
        if "leftUpperArm" in mapping and aj[mapping["leftUpperArm"][0]][0] * bj[mapping["leftUpperArm"][1]][0] < 0:
            self.log("Swapping left/right bone mapping")
            for h, (a, b) in list(mapping.items()):
                swapped = re.sub(r"_L$", "_TMP", b)
                swapped = re.sub(r"_R$", "_L", swapped)
                swapped = re.sub(r"_TMP$", "_R", swapped)
                if swapped in bskel.index:
                    mapping[h] = (a, swapped)

        # height
        if crown_b is None:
            crown_b = bj[mapping["head"][1]][1] / 0.875
        crown_a = fitting.crown_height(parts)
        if o.get("height_mode") == "SHOULDERS" and "leftUpperArm" in mapping:
            s = bj[mapping["leftUpperArm"][1]][1] / max(aj[mapping["leftUpperArm"][0]][1], 1e-4)
        else:
            s = crown_b / max(crown_a, 1e-4)
        s *= float(o.get("height_scale", 1.0))
        self.log("Scaling the avatar by %.3f (game height %.2f m)" % (s, crown_b))
        fitting.transform(askel, parts, np.diag([s, s, s, 1.0]))

        mapping = fitting.nearest_fallback(info, mapping, askel.joints(), bskel.joints())
        self.mapping = mapping
        self.log("Matched %d bones" % len(mapping))

        wanted = set()
        for binds in info.expressions.values():
            for shape, _w in binds:
                wanted.add(shape)
        wanted |= set(vrmlib.VROID_FALLBACK.values())
        for p in parts:
            kept = []
            for m in p.morphs:
                m[0] = vrmlib.clean_shape_name(m[0])
                if m[0] in wanted and np.abs(m[1]).max(initial=0) > 1e-7:
                    kept.append(m)
            p.morphs = kept

        self.log("Posing the avatar like the game body")
        b_joints = bskel.joints()
        fitting.align_pose(askel, parts, mapping, b_joints)
        keep = o.get("keep_proportions", True)
        amount = float(o.get("conform", 0.0)) if keep else 1.0
        final = fitting.conform_lengths(askel, parts, mapping, b_joints, amount)

        self.log("Transferring skin weights to the game skeleton")
        fitting.remap_weights(askel, bskel, parts, mapping)
        fitting.distribute_twist(bskel, parts, mapping, final)
        fitting.finalize_weights(bskel, parts, mapping)
        world = fitting.export_skeleton(bskel, mapping, final, keep)
        self.shapes = {m[0] for p in parts for m in p.morphs}
        return parts, world, s

    def classify_parts(self, parts):
        """Group meshes: 'Base' (always visible) and optional gear-linked parts by material."""
        cfg = self.o.get("parts", {})
        groups = {"Base": {"parts": [], "slot": "", "show_when": "Always"}}
        used = set()
        for p in parts:
            base_name = safe_name(self.prefix + "_" + p.name, 60)
            nm, k = base_name, 1
            while nm in used:
                k += 1
                nm = "%s_%d" % (base_name, k)
            used.add(nm)
            p.mesh_name = nm
            c = cfg.get(p.name, {})
            slot, when = c.get("slot", ""), c.get("show_when", "Always")
            if slot or when not in ("Always", "", None):
                pid = safe_name(p.name, 40)
                if pid not in groups:
                    groups[pid] = {"parts": [], "slot": slot, "show_when": when or "Equipped", "label": p.name}
                groups[pid]["parts"].append(p)
            else:
                groups["Base"]["parts"].append(p)
        optional = [g for g in groups if g != "Base"]
        if len(optional) > MAX_OPTIONAL_PARTS:
            raise BuildError("At most %d outfit parts can follow gear slots (%d were chosen)."
                             % (MAX_OPTIONAL_PARTS, len(optional)))
        if not groups["Base"]["parts"]:
            raise BuildError("Every part follows a gear slot; leave at least the body/face always visible.")
        return groups

    def asset_path(self, *rel):
        return "/".join(("Generated", "Public", self.folder, "Assets", "VRoid", self.id) + rel)

    def skeleton_name(self):
        """Name of the game body's GR2 skeleton, from its visual's Template ("<file>.<skeleton>.<n>")."""
        try:
            v = self.gd.resource(self.body_info["BodyVisual"])
            tmpl = (lsx.attr(v, "Template") or "").rsplit("/", 1)[-1]
            parts = tmpl.split(".")
            if len(parts) >= 3 and parts[-2]:
                return parts[-2]
        except Exception:
            pass
        return "Dummy_Root"

    def export_models(self, world, groups):
        out = {}
        for gid, grp in groups.items():
            model = "%s_%s" % (self.prefix, gid)
            glb = os.path.join(self.stage, model + ".glb")
            fitting.write_model(glb, self.body, self.bskel, world, grp["parts"], self.scene_ext, model,
                                self.skeleton_name())
            rel = self.asset_path(model + ".GR2")
            dest = os.path.join(self.stage, "pak", rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            self.log("Converting %s to the game's model format" % gid)
            self.divine.glb_to_gr2(glb, dest)
            lo = np.min([p.pos.min(axis=0) for p in grp["parts"]], axis=0)
            hi = np.max([p.pos.max(axis=0) for p in grp["parts"]], axis=0)
            out[gid] = {"model": model, "path": rel, "meshes": [p.mesh_name for p in grp["parts"]], "bounds": (lo, hi)}
        return out

    def _base_color_image(self, material_index):
        return base_color_source(self.vrm.json, material_index)

    def export_textures(self, parts):
        tex = {}
        tdir = os.path.join(self.stage, "pak")

        def write(name, encoded):
            data, w, h, _mips = encoded
            rel = self.asset_path("Textures", name + ".DDS")
            dest = os.path.join(tdir, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            return {"path": rel, "w": w, "h": h, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/" + name))}

        self.log("Converting textures")
        tex["__normal"] = write(self.prefix + "_FlatNormal", dds.solid((128, 128, 255, 255)))
        tex["__physical"] = write(self.prefix + "_Physical", dds.solid((0, 170, 255, 255)))
        tex["__black"] = write(self.prefix + "_Black", dds.solid((0, 0, 0, 0)))
        tex["__white"] = write(self.prefix + "_White", dds.solid((255, 255, 255, 255)))
        images = self.vrm.json.get("images", [])
        mats = self.vrm.json.get("materials", [])
        for p in parts:
            src = self._base_color_image(p.material)
            key = "img%d" % src if src is not None else "__white"
            if key not in tex and src is not None:
                try:
                    rgba = decode_image(self.vrm.image_bytes(src))
                    iname = images[src].get("name") or "Image%d" % src
                    tex[key] = write(safe_name(self.prefix + "_" + iname, 80), dds.encode(rgba))
                except Exception as e:
                    self.log("Texture %d could not be read (%s); using white" % (src, e))
                    key = "__white"
            p.texture = key
            mat = mats[p.material] if 0 <= p.material < len(mats) else {}
            p.alpha = mat.get("alphaMode", "OPAQUE") != "OPAQUE" or any(h in p.name.lower() for h in ALPHA_HINTS)
        return tex

    # -- resources -----------------------------------------------------------
    def _material(self, donor, part, tex):
        node = lsx.clone(donor)
        mid = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/mat/" + part.mesh_name))
        lsx.set_attr(node, "ID", mid)
        lsx.set_attr(node, "Name", part.mesh_name, "LSString")
        base = tex[part.texture]["id"]
        for p in lsx.children(node, "Texture2DParameters"):
            pname = (lsx.attr(p, "ParameterName") or "").lower()
            if any(k in pname for k in ("basecolor", "albedo", "diffuse", "base_color", "colour", "color")) and "mask" not in pname:
                tid = base
            elif "normal" in pname:
                tid = tex["__normal"]["id"]
            elif any(k in pname for k in ("physical", "rough", "metal", "pm")):
                tid = tex["__physical"]["id"]
            else:
                tid = tex["__black"]["id"]
            lsx.set_attr(p, "ID", tid)
        if lsx.children(node, "VirtualTextureParameters"):
            lsx.remove_children(node, "VirtualTextureParameters")
        return node, mid

    def _texture(self, donor, key, t):
        node = lsx.clone(donor) if donor is not None else lsx.make_node("Resource", [
            ("Depth", "int32", "1"), ("ID", "FixedString", ""), ("Localized", "bool", "False"),
            ("Name", "LSString", ""), ("SRGB", "bool", "True"), ("SourceFile", "LSWString", ""),
            ("Streaming", "bool", "True"), ("Template", "FixedString", ""), ("Type", "int32", "0"),
            ("Width", "int32", "0"), ("Height", "int32", "0")])
        lsx.set_attr(node, "ID", t["id"])
        name = os.path.splitext(os.path.basename(t["path"]))[0]
        lsx.set_attr(node, "Name", name, "LSString")
        lsx.set_attr(node, "SourceFile", t["path"], "LSWString")
        lsx.set_attr(node, "Template", name)
        lsx.set_attr(node, "Width", t["w"], "int32")
        lsx.set_attr(node, "Height", t["h"], "int32")
        lsx.set_attr(node, "SRGB", "False" if key in ("__normal", "__physical", "__black") else "True", "bool")
        return node

    def write_resources(self, info, body_info, groups, models, tex, parts, final_scale):
        gd = self.gd
        doc = lsx.Document()
        body_visual = gd.resource(body_info["BodyVisual"])
        opaque_donor = gd.resource(body_info["Materials"][0]) if body_info["Materials"] else None
        alpha_donor = gd.resource(body_info["HairMaterial"]) if body_info.get("HairMaterial") else None
        if body_visual is None or opaque_donor is None:
            raise BuildError("The body's visual/material templates were not found in the game data.")
        alpha_donor = alpha_donor if alpha_donor is not None else opaque_donor

        tex_donor = None
        for p in lsx.children(opaque_donor, "Texture2DParameters"):
            tex_donor = gd.resource(lsx.attr(p, "ID") or "")
            if tex_donor is not None:
                break
        for key, t in tex.items():
            doc.add("TextureBank", self._texture(tex_donor, key, t))

        mat_ids = {}
        for p in parts:
            node, mid = self._material(alpha_donor if p.alpha else opaque_donor, p, tex)
            doc.add("MaterialBank", node)
            mat_ids[p.mesh_name] = mid

        # The character itself is never changed: the avatar is added to it the way the
        # game adds a character-creation head or hairstyle (a visual with a skeleton of its
        # own that follows the character's animated rig), and the character's own meshes are
        # hidden in game. The avatar's skeleton has the game's bone names and rest rotations
        # and the avatar's own joint positions, so it keeps its own proportions.
        game_skeleton = body_info["SkeletonResource"]
        skeleton_id = game_skeleton
        donor_skel = gd.resource(game_skeleton) if game_skeleton else None
        if donor_skel is not None:
            sk = lsx.clone(donor_skel)
            skeleton_id = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/skeleton"))
            lsx.set_attr(sk, "ID", skeleton_id)
            lsx.set_attr(sk, "Name", self.prefix + "_Skeleton", "LSString")
            base_path = models["Base"]["path"]
            lsx.set_attr(sk, "SourceFile", base_path, "LSWString")
            tmpl = lsx.attr(sk, "Template") or ""
            suffix = tmpl[tmpl.find(".", tmpl.rfind("/") + 1):] if "." in tmpl else ".Dummy_Root.0"
            lsx.set_attr(sk, "Template", base_path[:-4] + suffix)
            doc.add("SkeletonBank", sk)
        else:
            self.log("Game skeleton definition not found; the avatar uses the game's bone lengths")

        optional = [g for g in groups if g != "Base"]
        head_visual = gd.resource(body_info.get("HeadVisual") or "")
        ccav_root, ccavs = gd.appearance_visuals()
        donor_ccav = next((n for n in ccavs if lsx.attr(n, "VisualResource") == body_info.get("HeadVisual")), None) \
            or next((n for n in ccavs if lsx.attr(n, "SlotName") == "Head"), None)
        game_slots = {lsx.attr(n, "SlotName") for n in ccavs} or set(APPEARANCE_SLOTS)
        base_slot = lsx.attr(donor_ccav, "SlotName") if donor_ccav is not None else "Head"
        part_slots = [x for x in APPEARANCE_SLOTS if x in game_slots and x != base_slot]
        if len(optional) > len(part_slots):
            raise BuildError("At most %d outfit parts can follow gear slots with this game version (%d were chosen)."
                             % (len(part_slots), len(optional)))
        slot_of = {"Base": base_slot}
        slot_of.update({gid: part_slots[i] for i, gid in enumerate(optional)})

        visual_ids = {}
        donor_objects = lsx.children(body_visual, "Objects")
        tmpl = lsx.attr(body_visual, "Template") or ""
        suffix = tmpl[tmpl.find(".", tmpl.rfind("/") + 1):] if "." in tmpl else ".Dummy_Root.0"
        for gid, mdl in models.items():
            # a copy of the game's head visual: attached the way heads are
            v = lsx.clone(head_visual if head_visual is not None else body_visual)
            vid = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/visual/" + gid))
            visual_ids[gid] = vid
            lsx.set_attr(v, "ID", vid)
            lsx.set_attr(v, "Name", mdl["model"], "LSString")
            lsx.set_attr(v, "SourceFile", mdl["path"], "LSWString")
            lsx.set_attr(v, "Template", mdl["path"][:-4] + suffix)
            lsx.set_attr(v, "SkeletonResource", skeleton_id)
            lsx.set_attr(v, "Slot", slot_of[gid])
            lsx.set_attr(v, "AttachBone", "")
            lsx.set_attr(v, "NeedsSkeletonRemap", "True" if skeleton_id != game_skeleton else "False", "bool")
            lo, hi = mdl["bounds"]
            lsx.set_attr(v, "BoundsMin", fvec3(lo), "fvec3")
            lsx.set_attr(v, "BoundsMax", fvec3(hi), "fvec3")
            proto = (lsx.children(v, "Objects") or donor_objects or [None])[0]
            lsx.remove_children(v, "Objects")
            for i, mesh_name in enumerate(mdl["meshes"]):
                obj = lsx.clone(proto) if proto is not None else lsx.make_node("Objects", [
                    ("LOD", "uint8", "0"), ("MaterialID", "FixedString", ""), ("ObjectID", "FixedString", "")])
                lsx.set_attr(obj, "ObjectID", "%s.%s.%d" % (mdl["model"], mesh_name, i))
                lsx.set_attr(obj, "MaterialID", mat_ids[mesh_name])
                lsx.set_attr(obj, "LOD", "0", "uint8")
                lsx.ensure_children(v).append(obj)
            doc.add("VisualBank", v)

        # character-creation appearance entries pointing at the avatar's visuals
        appearance = {}
        entries = []
        for gid in ["Base"] + optional:
            aid = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/appearance/" + gid))
            appearance[gid] = aid
            node = lsx.clone(donor_ccav) if donor_ccav is not None else lsx.make_node(
                "CharacterCreationAppearanceVisual", [
                    ("BodyShape", "uint8", "0"), ("BodyType", "uint8", "0"),
                    ("DisplayName", "TranslatedString", ""), ("RaceUUID", "guid", NULL_GUID),
                    ("SlotName", "FixedString", ""), ("UUID", "guid", ""), ("VisualResource", "guid", "")])
            lsx.set_attr(node, "UUID", aid, "guid")
            lsx.set_attr(node, "VisualResource", visual_ids[gid], "guid")
            lsx.set_attr(node, "SlotName", slot_of[gid])
            for a in ("RaceUUID", "HeadAppearanceUUID"):  # never offered in character creation
                if lsx.attr(node, a) is not None:
                    lsx.set_attr(node, a, NULL_GUID, "guid")
            lsx.set_attr(node, "BodyType", "1" if "_F" in self.o["body_type"] else "0", "uint8")
            lsx.set_attr(node, "BodyShape", "1" if self.o["body_type"].endswith("S") else "0", "uint8")
            entries.append(node)
        cc_dir = os.path.join(self.stage, "pak", "Public", self.folder, "CharacterCreation")
        os.makedirs(cc_dir, exist_ok=True)
        with open(os.path.join(cc_dir, "CharacterCreationAppearanceVisuals.lsx"), "wb") as f:
            f.write(lsx.replace_entries(ccav_root, entries, "CharacterCreationAppearanceVisuals"))

        combos = {}
        for mask in range(1 << len(optional)):
            shown = ["Base"] + [gid for bit, gid in enumerate(optional) if mask & (1 << bit)]
            combos[str(mask)] = {"Appearance": [appearance[g] for g in shown]}

        content = os.path.join(self.stage, "pak", *bank_path(self.folder, self.id).split("/")[:-1])
        os.makedirs(content, exist_ok=True)
        lsx_path = os.path.join(self.stage, "merged.lsx")
        doc.write(lsx_path)
        self.divine.convert_resource(lsx_path, os.path.join(content, "_merged.lsf"))

        return {
            "Format": 1, "Generation": PACK_GENERATION, "Id": self.id, "Name": self.o.get("name") or info.title,
            "BodyType": self.o["body_type"], "ModUUID": self.mod_uuid, "ModelPrefix": self.prefix,
            "Character": (self.character or {}).get("Name", ""),
            "Scale": round(float(final_scale), 4),
            "KeepProportions": bool(self.o.get("keep_proportions", True)),
            "OptionalParts": [{"Id": gid, "Label": groups[gid].get("label", gid),
                               "DefaultSlot": groups[gid]["slot"], "DefaultShowWhen": groups[gid]["show_when"]}
                              for gid in optional],
            "Combos": combos,
            "Visuals": sorted(visual_ids.values()),
            "Appearance": sorted(appearance.values()),
            # ids older versions of this pack used, so the mod can undo what they changed
            "Legacy": [str(uuid.uuid5(uuid.NAMESPACE_URL, "%s/%s/%d" % (self.id, kind, m)))
                       for kind in ("cv", "template") for m in range(64)],
            "Slots": sorted(set(slot_of.values())),
            "Expressions": info.runtime_expressions(self.shapes),
            "Built": time.strftime("%Y-%m-%d %H:%M"),
        }

    # -- packaging -------------------------------------------------------------
    def package(self, descriptor):
        root = os.path.join(self.stage, "pak")
        mdir = os.path.join(root, "Mods", self.folder)
        os.makedirs(mdir, exist_ok=True)
        with open(os.path.join(mdir, "VRoidAvatar.json"), "w", encoding="utf-8") as f:
            json.dump(descriptor, f, indent=1)
        with open(os.path.join(mdir, "meta.lsx"), "wb") as f:
            f.write(lsx.meta_lsx(self.folder, "VRoid Avatar: " + descriptor["Name"], self.mod_uuid,
                                 "VRoid avatar pack for the VRoid Avatars mod (%s body)." % descriptor["BodyType"],
                                 "VRoid Avatar Maker", []))  # no dependency: see AVATAR_VERSION
        os.makedirs(self.o["out_dir"], exist_ok=True)
        pak = os.path.join(self.o["out_dir"], self.folder + ".pak")
        lspk.write_package(pak, lspk.collect_folder(root))
        info = {"Mods": [{"Author": "VRoid Avatar Maker", "Name": "VRoid Avatar: " + descriptor["Name"],
                          "Folder": self.folder, "Version": "1.0.0.0", "Description": "VRoid avatar pack",
                          "UUID": self.mod_uuid, "Created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "Dependencies": [], "Group": self.mod_uuid}], "MD5": ""}
        zpath = os.path.join(self.o["out_dir"], self.folder + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(pak, os.path.basename(pak))
            z.writestr("info.json", json.dumps(info, indent=1))
        return pak, zpath

    def install(self, pak):
        msgs = []
        runtime = self.o.get("runtime_pak")
        if runtime and os.path.isfile(runtime):
            game.install_pak(runtime)
        game.install_pak(pak)
        msgs.append(game.register_mods([RUNTIME_MOD, game.avatar_mod_entry(self.id, self.display_name, self.mod_uuid)]))
        if self.character:
            game.assign_avatar(self.character["Key"], self.id)
            msgs.append("It replaces %s only (in every save)." % self.character.get("Name", "the chosen character"))
        return " ".join(m if m.endswith(".") else m + "." for m in msgs if m)
