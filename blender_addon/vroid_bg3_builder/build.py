"""Builds an installable avatar pack (.pak + BG3 Mod Manager .zip) from a VRM file."""

import hashlib
import json
import os
import re
import shutil
import struct
import time
import uuid
import zipfile

import bpy
import numpy as np
from mathutils import Matrix

from . import dds, fit, game, gamedata, lspk, lsx, tools
from . import vrm as vrmlib

RUNTIME_MOD = ("VRoidAvatars", "VRoid Avatars", "e8cc6df1-1331-4003-8155-d4c91f1290cc", str(1 << 55))
MAX_OPTIONAL_PARTS = 6
ALPHA_HINTS = ("hair", "lash", "brow", "highlight", "eyeline", "line", "ribbon", "lace", "acc")


class BuildError(Exception):
    pass


def safe_name(s, limit=32):
    s = re.sub(r"[^A-Za-z0-9_]+", "_", s or "").strip("_")
    return (s or "Avatar")[:limit]


# ---------------------------------------------------------------- glb patching
def read_glb(path):
    with open(path, "rb") as f:
        data = f.read()
    off = 12
    chunks = []
    while off < len(data):
        length, ctype = struct.unpack_from("<I4s", data, off)
        chunks.append([ctype, data[off + 8:off + 8 + length]])
        off += 8 + length
    return chunks


def write_glb(path, chunks):
    body = b""
    for ctype, payload in chunks:
        pad = (4 - len(payload) % 4) % 4
        payload = payload + ((b" " if ctype == b"JSON" else b"\0") * pad)
        body += struct.pack("<I4s", len(payload), ctype) + payload
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)


def lslib_scene_ext(path):
    chunks = read_glb(path)
    js = json.loads(chunks[0][1])
    for sc in js.get("scenes", []):
        ext = (sc.get("extensions") or {}).get("EXT_lslib_profile")
        if ext:
            return ext
    return {}


def patch_glb(path, scene_ext, model_name):
    """Add the LSLib metadata LSLib needs to build a BG3 GR2."""
    chunks = read_glb(path)
    js = json.loads(chunks[0][1])
    ext = dict(scene_ext)
    ext.update({"MetadataVersion": 3, "ModelName": model_name})
    for sc in js.get("scenes", []):
        sc.setdefault("extensions", {})["EXT_lslib_profile"] = ext
    for i, mesh in enumerate(js.get("meshes", [])):
        mesh.setdefault("extensions", {})["EXT_lslib_profile"] = {
            "Rigid": False, "Cloth": False, "MeshProxy": False, "ProxyGeometry": False, "Spring": False,
            "Occluder": False, "ClothPhysics": False, "Cloth01": False, "Cloth02": False, "Cloth04": False,
            "Impostor": False, "ExportOrder": i, "LOD": 0, "LODDistance": 0, "ParentBone": "",
        }
        prims = mesh.get("primitives", [])
        if prims and prims[0].get("targets"):
            names = (mesh.get("extras") or {}).get("targetNames")
            if not names:
                names = ["shape%d" % k for k in range(len(prims[0]["targets"]))]
                mesh.setdefault("extras", {})["targetNames"] = names
    used = js.setdefault("extensionsUsed", [])
    if "EXT_lslib_profile" not in used:
        used.append("EXT_lslib_profile")
    js = _drop_empty(js)  # LSLib's glTF reader (SharpGLTF) rejects empty objects
    chunks[0][1] = json.dumps(js, separators=(",", ":")).encode("utf-8")
    write_glb(path, chunks)
    return js


def _drop_empty(o):
    if isinstance(o, dict):
        return {k: _drop_empty(v) for k, v in o.items() if not (isinstance(v, dict) and not v)}
    if isinstance(o, list):
        return [_drop_empty(v) for v in o]
    return o


def export_glb(path, skeleton, meshes):
    bpy.context.view_layer.update()
    for o in bpy.context.scene.objects:
        o.select_set(False)
    skeleton.select_set(True)
    for m in meshes:
        m.select_set(True)
    bpy.context.view_layer.objects.active = skeleton
    bpy.ops.export_scene.gltf(
        filepath=path, export_format="GLB", use_selection=True, export_materials="NONE",
        export_morph=True, export_morph_normal=True, export_morph_tangent=False, export_tangents=True,
        export_skins=True, export_animations=False, export_apply=False, export_yup=True,
        export_def_bones=False)


def bounds_game_space(meshes):
    lo = np.full(3, 1e9)
    hi = np.full(3, -1e9)
    for m in meshes:
        co = fit.mesh_coords(m)
        if len(co):
            g = np.stack([co[:, 0], co[:, 2], -co[:, 1]], axis=1)  # Blender Z-up -> glTF/game Y-up
            lo = np.minimum(lo, g.min(axis=0))
            hi = np.maximum(hi, g.max(axis=0))
    return lo, hi


def fvec3(v):
    return "%.6f %.6f %.6f" % tuple(float(x) for x in v)


# ---------------------------------------------------------------- the builder
class Builder:
    def __init__(self, opts, log=print):
        """opts keys: vrm, body_type, name, out_dir, game_dir, divine, keep_proportions (bool),
        conform (0..1), height_mode ('TOTAL'|'SHOULDERS'), height_scale, parts (material ->
        {slot, show_when}), install (bool)."""
        self.o = opts
        self.log = log
        self.created = []

    # -- steps ----------------------------------------------------------------
    def run(self):
        o = self.o
        t0 = time.time()
        info = vrmlib.VrmInfo(o["vrm"])
        name = safe_name(o.get("name") or info.title)
        short = hashlib.sha1((name + o["body_type"] + o["vrm"]).encode()).hexdigest()[:6]
        self.id = "%s_%s" % (name, short)
        self.folder = "VRoidAvatar_" + self.id
        self.prefix = "VRoid_" + self.id
        self.mod_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, "vroid-bg3/" + self.id))
        stage = os.path.join(o["out_dir"], "build_" + self.id)
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        self.stage = stage

        divine = tools.Divine(o["divine"])
        self.divine = divine
        gd = gamedata.GameData(divine, o["game_dir"], os.path.join(tools.tools_dir(), "cache"), self.log)
        self.gd = gd
        self.log("Reading game data for " + o["body_type"])
        body_info = gd.body_type(o["body_type"])

        meshes, skeleton, final_scale = self.fit_avatar(info, body_info)
        parts = self.classify_parts(meshes)
        model_files = self.export_models(skeleton, parts, body_info)
        textures = self.export_textures(meshes)
        descriptor = self.write_resources(info, body_info, parts, model_files, textures, meshes, final_scale)
        pak, zpath = self.package(descriptor)
        msg = "Built %s in %.0fs -> %s" % (self.id, time.time() - t0, zpath)
        if o.get("install"):
            msg += "\n" + self.install(pak)
        self.log(msg)
        coll = bpy.data.collections.new("VRoid avatar " + self.id)
        bpy.context.scene.collection.children.link(coll)
        for ob in [skeleton] + meshes:
            for c in ob.users_collection:
                c.objects.unlink(ob)
            coll.objects.link(ob)
        return {"pak": pak, "zip": zpath, "id": self.id, "message": msg}

    def fit_avatar(self, info, body_info):
        o = self.o
        self.log("Importing game body")
        body, body_meshes = fit.import_gltf(body_info["Glb"])
        self.scene_ext = lslib_scene_ext(body_info["Glb"])
        for obj in [body] + body_meshes:
            fit.bake_transform(obj)

        crown_b = None
        if body_info.get("HeadGlb") and os.path.isfile(body_info["HeadGlb"]):
            harm, hmeshes = fit.import_gltf(body_info["HeadGlb"])
            for obj in [harm] + hmeshes:
                fit.bake_transform(obj)
            crown_b = fit.crown_height(hmeshes, prefer=("head",))
            for obj in hmeshes + [harm]:
                bpy.data.objects.remove(obj, do_unlink=True)

        self.log("Importing VRM")
        avatar, meshes = fit.import_gltf(o["vrm"])
        fit.name_shape_keys(meshes, info.target_names())
        for obj in [avatar] + meshes:
            fit.bake_transform(obj)

        mapping = fit.map_bones(info, avatar, body)
        if "hips" not in mapping or "head" not in mapping:
            raise BuildError("Could not match the avatar's skeleton to the game skeleton (hips/head missing).")

        # face the same direction as the body
        f_a = fit.forward_vector(fit.joints(avatar), mapping, 0)
        f_b = fit.forward_vector(fit.joints(body), mapping, 1)
        ang = math_atan2(f_a.x * f_b.y - f_a.y * f_b.x, f_a.x * f_b.x + f_a.y * f_b.y)
        if abs(ang) > 1e-3:
            rot = Matrix.Rotation(ang, 4, "Z")
            for obj in [avatar] + meshes:
                fit.bake_transform(obj, rot)

        # make sure "left" means the same side on both skeletons
        aj, bj = fit.joints(avatar), fit.joints(body)
        if "leftUpperArm" in mapping and aj[mapping["leftUpperArm"][0]].x * bj[mapping["leftUpperArm"][1]].x < 0:
            self.log("Swapping left/right bone mapping")
            for h, (a, b) in list(mapping.items()):
                swapped = re.sub(r"_L$", "_TMP", b)
                swapped = re.sub(r"_R$", "_L", swapped)
                swapped = re.sub(r"_TMP$", "_R", swapped)
                if swapped in body.data.bones:
                    mapping[h] = (a, swapped)

        # height
        head_b = bj[mapping["head"][1]]
        if crown_b is None:
            crown_b = head_b.z / 0.875
        crown_a = fit.crown_height(meshes)
        if o.get("height_mode") == "SHOULDERS" and "leftUpperArm" in mapping:
            s = bj[mapping["leftUpperArm"][1]].z / max(aj[mapping["leftUpperArm"][0]].z, 1e-4)
        else:
            s = crown_b / max(crown_a, 1e-4)
        s *= float(o.get("height_scale", 1.0))
        self.log("Scaling avatar by %.3f (game height %.2f m)" % (s, crown_b))
        for obj in [avatar] + meshes:
            fit.bake_transform(obj, Matrix.Scale(s, 4))

        mapping = fit.nearest_fallback(info, avatar, body, mapping, fit.joints(avatar), fit.joints(body))
        self.mapping = mapping
        self.log("Matched %d bones" % len(mapping))

        meshes = fit.separate_by_material(meshes)
        wanted = set()
        for binds in info.expressions.values():
            for shape, _w in binds:
                wanted.add(shape)
        wanted |= set(vrmlib.VROID_FALLBACK.values())
        fit.keep_shape_keys(meshes, wanted)

        self.log("Posing avatar to the game's rest pose")
        b_joints = fit.joints(body)
        fit.align_pose(avatar, mapping, b_joints)
        fit.apply_pose_as_rest(avatar, meshes)

        keep = o.get("keep_proportions", True)
        amount = float(o.get("conform", 0.0)) if keep else 1.0
        final = fit.conform_lengths(info, avatar, meshes, mapping, b_joints, amount)

        self.log("Transferring weights to the game skeleton")
        fit.remap_weights(avatar, body, meshes, mapping)
        fit.distribute_twist(body, meshes, mapping, final)
        fit.limit_influences(meshes)
        fit.ensure_skinned(meshes, body)
        skeleton = fit.build_export_skeleton(body, mapping, final, keep)
        fit.bind_meshes(meshes, skeleton)

        for obj in body_meshes + [body, avatar]:
            bpy.data.objects.remove(obj, do_unlink=True)

        self.shapes = set()
        for m in meshes:
            if m.data.shape_keys:
                self.shapes |= {k.name for k in m.data.shape_keys.key_blocks[1:]}
        return meshes, skeleton, s

    def classify_parts(self, meshes):
        """Group meshes: 'Base' (always visible) and optional gear-linked parts by material."""
        cfg = self.o.get("parts", {})
        parts = {"Base": {"meshes": [], "slot": "", "show_when": "Always"}}
        used_names = set()
        for i, m in enumerate(meshes):
            mat = fit.material_of(m)
            mname = mat.name if mat else "Mesh%d" % i
            base_name = safe_name(self.prefix + "_" + mname, 60)
            nm = base_name
            k = 1
            while nm in used_names:
                k += 1
                nm = "%s_%d" % (base_name, k)
            used_names.add(nm)
            m.name = nm
            m.data.name = nm
            c = cfg.get(mname, {})
            slot, when = c.get("slot", ""), c.get("show_when", "Always")
            if slot or when != "Always":
                pid = safe_name(mname, 40)
                if pid not in parts:
                    parts[pid] = {"meshes": [], "slot": slot, "show_when": when or "Equipped", "label": mname}
                parts[pid]["meshes"].append(m)
            else:
                parts["Base"]["meshes"].append(m)
        optional = [p for p in parts if p != "Base"]
        if len(optional) > MAX_OPTIONAL_PARTS:
            raise BuildError("At most %d gear-linked parts are supported (you marked %d)." % (MAX_OPTIONAL_PARTS, len(optional)))
        if not parts["Base"]["meshes"]:
            raise BuildError("Every mesh is gear-linked; leave at least the body/face always visible.")
        return parts

    def asset_path(self, *rel):
        return "/".join(("Generated", "Public", self.folder, "Assets", "VRoid", self.id) + rel)

    def export_models(self, skeleton, parts, body_info):
        out = {}
        for pid, p in parts.items():
            model = "%s_%s" % (self.prefix, pid)
            glb = os.path.join(self.stage, model + ".glb")
            export_glb(glb, skeleton, p["meshes"])
            patch_glb(glb, self.scene_ext, model)
            rel = self.asset_path(model + ".GR2")
            dest = os.path.join(self.stage, "pak", rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            self.log("Converting %s to GR2" % model)
            self.divine.glb_to_gr2(glb, dest)
            lo, hi = bounds_game_space(p["meshes"])
            out[pid] = {"model": model, "path": rel, "meshes": [m.data.name for m in p["meshes"]],
                        "bounds": (lo, hi)}
        return out

    def export_textures(self, meshes):
        tex = {}
        tdir = os.path.join(self.stage, "pak")

        def write(name, data_w_h):
            data, w, h, mips = data_w_h
            rel = self.asset_path("Textures", name + ".DDS")
            dest = os.path.join(tdir, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            return {"path": rel, "w": w, "h": h, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/" + name))}

        tex["__normal"] = write(self.prefix + "_FlatNormal", dds.solid((128, 128, 255, 255)))
        tex["__physical"] = write(self.prefix + "_Physical", dds.solid((0, 170, 255, 255)))
        tex["__black"] = write(self.prefix + "_Black", dds.solid((0, 0, 0, 0)))
        tex["__white"] = write(self.prefix + "_White", dds.solid((255, 255, 255, 255)))
        for m in meshes:
            mat = fit.material_of(m)
            img = fit.base_color_image(mat)
            key = img.name if img else "__white"
            if key not in tex and img is not None:
                rgba = fit.image_rgba(img)
                if rgba is None:
                    key = "__white"
                else:
                    tex[key] = write(safe_name(self.prefix + "_" + img.name, 80), dds.encode(rgba))
            m["vroid_texture"] = key
            m["vroid_alpha"] = bool(mat and (mat.blend_method != "OPAQUE" or any(
                h in mat.name.lower() for h in ALPHA_HINTS)))
        return tex

    # -- resources -----------------------------------------------------------
    def _material(self, donor, mesh, tex):
        node = lsx.clone(donor)
        mid = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/mat/" + mesh.data.name))
        lsx.set_attr(node, "ID", mid)
        lsx.set_attr(node, "Name", mesh.data.name, "LSString")
        base = tex[mesh["vroid_texture"]]["id"]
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
            if not getattr(self, "_vt_noted", False):
                self._vt_noted = True
                self.log("Note: the donor material used virtual textures; the avatar uses plain textures")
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

    def write_resources(self, info, body_info, parts, models, tex, meshes, final_scale):
        gd = self.gd
        doc = lsx.Document()
        body_visual = gd.resource(body_info["BodyVisual"])
        opaque_donor = gd.resource(body_info["Materials"][0]) if body_info["Materials"] else None
        alpha_donor = gd.resource(body_info["HairMaterial"]) if body_info.get("HairMaterial") else None
        if body_visual is None or opaque_donor is None:
            raise BuildError("The body's visual/material templates were not found in the game data.")
        alpha_donor = alpha_donor if alpha_donor is not None else opaque_donor

        # textures (clone a texture used by the donor material)
        tex_donor = None
        for p in lsx.children(opaque_donor, "Texture2DParameters"):
            tex_donor = gd.resource(lsx.attr(p, "ID") or "")
            if tex_donor is not None:
                break
        for key, t in tex.items():
            doc.add("TextureBank", self._texture(tex_donor, key, t))

        # materials
        mat_ids = {}
        for m in meshes:
            node, mid = self._material(alpha_donor if m["vroid_alpha"] else opaque_donor, m, tex)
            doc.add("MaterialBank", node)
            mat_ids[m.data.name] = mid

        # skeleton (custom = the avatar's own joint positions)
        skeleton_id = body_info["SkeletonResource"]
        if self.o.get("keep_proportions", True) and skeleton_id:
            donor_skel = gd.resource(skeleton_id)
            if donor_skel is not None:
                sk = lsx.clone(donor_skel)
                skeleton_id = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/skeleton"))
                lsx.set_attr(sk, "ID", skeleton_id)
                lsx.set_attr(sk, "Name", self.prefix + "_Base", "LSString")
                base_path = models["Base"]["path"]
                lsx.set_attr(sk, "SourceFile", base_path, "LSWString")
                tmpl = lsx.attr(sk, "Template") or ""
                suffix = tmpl[tmpl.find(".", tmpl.rfind("/") + 1):] if "." in tmpl else ".Dummy_Root.0"
                lsx.set_attr(sk, "Template", base_path[:-4] + suffix)
                doc.add("SkeletonBank", sk)
            else:
                self.log("Skeleton template not found; using the game's skeleton")

        # visuals
        visual_ids = {}
        donor_objects = lsx.children(body_visual, "Objects")
        for pid, mdl in models.items():
            v = lsx.clone(body_visual)
            vid = str(uuid.uuid5(uuid.NAMESPACE_URL, self.id + "/visual/" + pid))
            visual_ids[pid] = vid
            lsx.set_attr(v, "ID", vid)
            lsx.set_attr(v, "Name", mdl["model"], "LSString")
            lsx.set_attr(v, "SourceFile", mdl["path"], "LSWString")
            tmpl = lsx.attr(body_visual, "Template") or ""
            suffix = tmpl[tmpl.find(".", tmpl.rfind("/") + 1):] if "." in tmpl else ".Dummy_Root.0"
            lsx.set_attr(v, "Template", mdl["path"][:-4] + suffix)
            lsx.set_attr(v, "SkeletonResource", skeleton_id)
            if pid != "Base":
                lsx.set_attr(v, "Slot", "VRoid_" + pid)
            lo, hi = mdl["bounds"]
            lsx.set_attr(v, "BoundsMin", fvec3(lo), "fvec3")
            lsx.set_attr(v, "BoundsMax", fvec3(hi), "fvec3")
            lsx.remove_children(v, "Objects")
            for i, mesh_name in enumerate(mdl["meshes"]):
                obj = lsx.clone(donor_objects[0]) if donor_objects else lsx.make_node("Objects", [
                    ("LOD", "uint8", "0"), ("MaterialID", "FixedString", ""), ("ObjectID", "FixedString", "")])
                lsx.set_attr(obj, "ObjectID", "%s.%s.%d" % (mdl["model"], mesh_name, i))
                lsx.set_attr(obj, "MaterialID", mat_ids[mesh_name])
                lsx.set_attr(obj, "LOD", "0", "uint8")
                lsx.ensure_children(v).append(obj)
            doc.add("VisualBank", v)

        # character visuals: one per combination of optional parts
        optional = [p for p in parts if p != "Base"]
        donor_cv = gd.donor_character_visual(body_info)
        combos = {}
        templates = lsx.Document()
        for mask in range(1 << len(optional)):
            cv = lsx.clone(donor_cv) if donor_cv is not None else lsx.make_node("Resource", [
                ("BaseVisual", "FixedString", ""), ("ID", "FixedString", ""), ("Name", "LSString", "")])
            cid = str(uuid.uuid5(uuid.NAMESPACE_URL, "%s/cv/%d" % (self.id, mask)))
            lsx.set_attr(cv, "ID", cid)
            lsx.set_attr(cv, "Name", "%s_Combo%d" % (self.prefix, mask), "LSString")
            lsx.set_attr(cv, "BaseVisual", visual_ids["Base"])
            slot_proto = (lsx.children(cv, "Slots") or [None])[0]
            for kid in ("Slots", "MaterialOverrides", "RealMaterialOverrides", "MaterialParameters"):
                lsx.remove_children(cv, kid)
            for bit, pid in enumerate(optional):
                if mask & (1 << bit):
                    slot = lsx.clone(slot_proto) if slot_proto is not None else lsx.make_node("Slots", [
                        ("Bone", "FixedString", ""), ("Slot", "FixedString", ""), ("VisualResource", "FixedString", "")])
                    lsx.set_attr(slot, "Bone", "")
                    lsx.set_attr(slot, "Slot", "VRoid_" + pid)
                    lsx.set_attr(slot, "VisualResource", visual_ids[pid])
                    lsx.ensure_children(cv).append(slot)
            doc.add("CharacterVisualBank", cv)
            tid = str(uuid.uuid5(uuid.NAMESPACE_URL, "%s/template/%d" % (self.id, mask)))
            templates.add("Templates", lsx.make_node("GameObjects", [
                ("CharacterVisualResourceID", "FixedString", cid),
                ("LevelName", "FixedString", ""),
                ("MapKey", "FixedString", tid),
                ("Name", "LSString", "%s_Combo%d" % (self.prefix, mask)),
                ("Type", "FixedString", "character"),
                ("VisualTemplate", "FixedString", ""),
            ]))
            combos[str(mask)] = {"CharacterVisual": cid, "Template": tid}

        content = os.path.join(self.stage, "pak", "Public", self.folder, "Content", "Assets", "VRoid", self.id)
        os.makedirs(content, exist_ok=True)
        lsx_path = os.path.join(self.stage, "merged.lsx")
        doc.write(lsx_path)
        self.divine.convert_resource(lsx_path, os.path.join(content, "_merged.lsf"))
        rt_dir = os.path.join(self.stage, "pak", "Public", self.folder, "RootTemplates")
        os.makedirs(rt_dir, exist_ok=True)
        rt_lsx = os.path.join(self.stage, "templates.lsx")
        templates.write(rt_lsx)
        self.divine.convert_resource(rt_lsx, os.path.join(rt_dir, "_merged.lsf"))

        descriptor = {
            "Format": 1, "Id": self.id, "Name": self.o.get("name") or info.title,
            "BodyType": self.o["body_type"], "ModUUID": self.mod_uuid, "ModelPrefix": self.prefix,
            "Scale": round(final_scale, 4),
            "KeepProportions": bool(self.o.get("keep_proportions", True)),
            "OptionalParts": [{"Id": pid, "Label": parts[pid].get("label", pid),
                               "DefaultSlot": parts[pid]["slot"], "DefaultShowWhen": parts[pid]["show_when"]}
                              for pid in optional],
            "Combos": combos,
            "Expressions": info.runtime_expressions(self.shapes),
            "Built": time.strftime("%Y-%m-%d %H:%M"),
        }
        return descriptor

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
                                 "VRoid Avatar Builder", [RUNTIME_MOD]))
        pak = os.path.join(self.o["out_dir"], self.folder + ".pak")
        lspk.write_package(pak, lspk.collect_folder(root))
        info = {"Mods": [{"Author": "VRoid Avatar Builder", "Name": "VRoid Avatar: " + descriptor["Name"],
                          "Folder": self.folder, "Version": "1.0.0.0", "Description": "VRoid avatar pack",
                          "UUID": self.mod_uuid, "Created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "Dependencies": [RUNTIME_MOD[2]], "Group": self.mod_uuid}], "MD5": ""}
        zpath = os.path.join(self.o["out_dir"], self.folder + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(pak, os.path.basename(pak))
            z.writestr("info.json", json.dumps(info, indent=1))
        return pak, zpath

    def install(self, pak):
        runtime = os.path.join(os.path.dirname(__file__), "runtime", "VRoidAvatars.pak")
        msgs = []
        if os.path.isfile(runtime):
            game.install_pak(runtime)
        game.install_pak(pak)
        msgs.append(game.register_mods([RUNTIME_MOD, (self.folder, "VRoid Avatar: " + self.id, self.mod_uuid,
                                                      str(1 << 55))]))
        if self.o.get("game_dir") and not game.script_extender_installed(self.o["game_dir"]):
            msgs.append("Script Extender is not installed yet: press 'Install Script Extender'.")
        return " ".join(msgs)


def math_atan2(y, x):
    import math
    return math.atan2(y, x)
