"""Fitting a VRoid avatar onto a Baldur's Gate 3 body skeleton (runs inside Blender).

Steps:
  1. import the VRM and the game's body (converted to glb by LSLib)
  2. bake object transforms, turn the avatar to face the same way as the body
  3. scale the avatar to the body's height
  4. map VRM humanoid bones to BG3 bones (by name, then by position)
  5. pose the avatar's limbs along the BG3 rest pose (T-pose -> BG3 pose) and
     make that the avatar's new rest shape (shape keys included)
  6. optionally conform limb lengths to BG3 (0 = keep the avatar's proportions)
  7. move the avatar's weights onto BG3 bones (with twist-bone distribution)
  8. build the export skeleton: the BG3 skeleton with every joint moved onto the
     avatar's joints (bone orientations unchanged, so game animations still apply)
"""

import math
import os
import re
import shutil
import tempfile

import bpy
import numpy as np
from mathutils import Matrix, Vector, Quaternion

from . import vrm as vrmlib

# VRM humanoid bone -> BG3 bone name candidates (AdvancedSkeleton naming used by
# the game, plus common alternatives). "{S}" is replaced by the side suffix.
BG3_CANDIDATES = {
    "hips": ["Root_M", "Hips_M", "Pelvis_M", "Hip_M", "Pelvis", "Hips"],
    "spine": ["Spine1_M", "Spine_M", "Spine1", "Spine"],
    "chest": ["Spine2_M", "Chest_M", "Spine2"],
    "upperChest": ["Chest_M", "Spine3_M"],
    "neck": ["Neck_M", "Neck1_M", "Neck"],
    "head": ["Head_M", "Head"],
    "Shoulder": ["Scapula{S}", "Clavicle{S}", "Collar{S}"],
    "UpperArm": ["Shoulder{S}", "UpperArm{S}", "Arm{S}"],
    "LowerArm": ["Elbow{S}", "ForeArm{S}", "LowerArm{S}"],
    "Hand": ["Wrist{S}", "Hand{S}"],
    "UpperLeg": ["Hip{S}", "UpperLeg{S}", "Thigh{S}", "UpLeg{S}"],
    "LowerLeg": ["Knee{S}", "LowerLeg{S}", "Calf{S}", "Shin{S}", "Leg{S}"],
    "Foot": ["Ankle{S}", "Foot{S}"],
    "Toes": ["Toes{S}", "Toe{S}", "Ball{S}", "ToeBase{S}"],
    "Eye": ["Eye{S}", "Eye_Main{S}"],
}
FINGERS = {"Thumb": "ThumbFinger", "Index": "IndexFinger", "Middle": "MiddleFinger", "Ring": "RingFinger",
           "Little": "PinkyFinger"}
FINGER_SEGMENTS = {"Metacarpal": 1, "Proximal": 2, "Intermediate": 2, "Distal": 3}

# Segment used to aim each humanoid bone: bone -> child that defines its direction.
SEGMENTS = [
    ("spine", "chest"), ("chest", "upperChest"), ("chest", "neck"), ("upperChest", "neck"), ("neck", "head"),
]
for _s in ("left", "right"):
    SEGMENTS += [
        (_s + "Shoulder", _s + "UpperArm"), (_s + "UpperArm", _s + "LowerArm"), (_s + "LowerArm", _s + "Hand"),
        (_s + "Hand", _s + "MiddleProximal"),
        (_s + "UpperLeg", _s + "LowerLeg"), (_s + "LowerLeg", _s + "Foot"), (_s + "Foot", _s + "Toes"),
    ]
    for _f in ("Index", "Middle", "Ring", "Little"):
        SEGMENTS += [(_s + _f + "Proximal", _s + _f + "Intermediate"), (_s + _f + "Intermediate", _s + _f + "Distal")]
    SEGMENTS += [(_s + "ThumbMetacarpal", _s + "ThumbProximal"), (_s + "ThumbProximal", _s + "ThumbDistal")]


class FitError(Exception):
    pass


# ---------------------------------------------------------------------- helpers
def _objects_added(before):
    return [o for o in bpy.context.scene.objects if o.name not in before]


def import_gltf(path):
    before = {o.name for o in bpy.context.scene.objects}
    src = path
    tmp = None
    if not path.lower().endswith((".glb", ".gltf")):
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "model.glb")
        shutil.copyfile(path, src)
    try:
        bpy.ops.import_scene.gltf(filepath=src)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    added = _objects_added(before)
    # the importer adds helper meshes (bone display shapes) that are not part of the model
    shapes = {pb.custom_shape.name for o in added if o.type == "ARMATURE" for pb in o.pose.bones if pb.custom_shape}
    for o in list(added):
        helper = o.name in shapes or any(c.name.startswith("glTF_not_exported") for c in o.users_collection)
        if o.type == "MESH" and (helper or not o.data.polygons):
            added.remove(o)
            bpy.data.objects.remove(o, do_unlink=True)
    arms = [o for o in added if o.type == "ARMATURE"]
    meshes = [o for o in added if o.type == "MESH"]
    if not arms:
        raise FitError("No skeleton found in " + os.path.basename(path))
    arm = max(arms, key=lambda a: len(a.data.bones))
    for o in added:
        if o.type not in ("ARMATURE", "MESH"):
            bpy.data.objects.remove(o, do_unlink=True)
    return arm, meshes


def set_mode(obj, mode):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    if mode != "OBJECT":
        bpy.ops.object.mode_set(mode=mode)


def bake_transform(obj, matrix=None):
    """Move the object's transform (and optional extra matrix) into its data."""
    m = (matrix or Matrix()) @ obj.matrix_world
    if obj.type == "MESH":
        obj.parent = None
        obj.data.transform(m, shape_keys=True)
        obj.matrix_world = Matrix()
    elif obj.type == "ARMATURE":
        set_mode(obj, "EDIT")
        for eb in obj.data.edit_bones:
            eb.transform(m, scale=True, roll=True)
        set_mode(obj, "OBJECT")
        obj.matrix_world = Matrix()


def joints(arm, posed=False):
    out = {}
    if posed:
        for pb in arm.pose.bones:
            out[pb.name] = arm.matrix_world @ pb.head
    else:
        for b in arm.data.bones:
            out[b.name] = arm.matrix_world @ b.head_local
    return out


def mesh_coords(obj):
    co = np.empty(len(obj.data.vertices) * 3, np.float64)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


# ---------------------------------------------------------------------- mapping
def map_bones(info, avatar, body):
    """VRM humanoid name -> (avatar bone name, BG3 bone name)."""
    bnames = {b.name.lower(): b.name for b in body.data.bones}
    used = set()
    result = {}
    for human, abone in info.human_bones.items():
        if abone not in avatar.data.bones:
            continue
        cands = []
        if human in BG3_CANDIDATES:
            cands = BG3_CANDIDATES[human]
        else:
            m = re.match(r"(left|right)(.*)", human)
            if m:
                side, rest = m.groups()
                s = "_L" if side == "left" else "_R"
                if rest in BG3_CANDIDATES:
                    cands = [c.replace("{S}", s) for c in BG3_CANDIDATES[rest]]
                else:
                    fm = re.match(r"(Thumb|Index|Middle|Ring|Little)(Metacarpal|Proximal|Intermediate|Distal)", rest)
                    if fm:
                        finger, seg = fm.groups()
                        n = FINGER_SEGMENTS[seg]
                        if finger == "Thumb":
                            n = {"Metacarpal": 1, "Proximal": 2, "Distal": 3}[seg]
                        base = FINGERS[finger]
                        cands = [base + str(n) + s, finger + str(n) + s, finger + "Finger" + str(n) + s]
                        if finger == "Little":
                            cands.append("LittleFinger" + str(n) + s)
        for c in cands:
            real = bnames.get(c.lower())
            if real and real not in used:
                result[human] = (abone, real)
                used.add(real)
                break
    return result


def nearest_fallback(info, avatar, body, mapping, a_joints, b_joints):
    """Map remaining core humanoid bones to the closest unused BG3 bone on the same side."""
    used = {b for _, b in mapping.values()}
    skip = re.compile(r"(face|eye|lid|brow|lip|jaw|cheek|nose|tongue|teeth|ear|piercing|beard|wrinkle|gesture|"
                      r"part\d|twist|roll|dummy|cloth|hair|tail|wing|weapon|prop|helper|ik|pole|null)", re.I)
    core = ["hips", "spine", "chest", "neck", "head"] + [s + p for s in ("left", "right") for p in (
        "Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
    for human in core:
        if human in mapping or human not in info.human_bones:
            continue
        abone = info.human_bones[human]
        if abone not in a_joints:
            continue
        p = a_joints[abone]
        best, bd = None, 1e9
        for bname, q in b_joints.items():
            if bname in used or skip.search(bname):
                continue
            if human.startswith("left") and q.x * p.x < 0:
                continue
            if human.startswith("right") and q.x * p.x < 0:
                continue
            d = (q - p).length
            if d < bd:
                best, bd = bname, d
        if best:
            mapping[human] = (abone, best)
            used.add(best)
    return mapping


def forward_vector(jts, mapping, which):
    """Horizontal forward direction from the feet (toe minus ankle)."""
    acc = Vector((0, 0, 0))
    for side in ("left", "right"):
        f, t = mapping.get(side + "Foot"), mapping.get(side + "Toes")
        if f and t:
            a, b = jts.get(f[which]), jts.get(t[which])
            if a is not None and b is not None:
                acc += (b - a)
    acc.z = 0
    if acc.length < 1e-6:
        return Vector((0, -1, 0))
    return acc.normalized()


# ---------------------------------------------------------------------- posing
def _humanoid_parent(info, avatar, human):
    """Closest humanoid ancestor of a humanoid bone in the avatar hierarchy."""
    rev = {v: k for k, v in info.human_bones.items()}
    b = avatar.data.bones.get(info.human_bones.get(human, ""))
    while b is not None and b.parent is not None:
        b = b.parent
        if b.name in rev:
            return rev[b.name]
    return None


def align_pose(avatar, mapping, b_joints):
    """Rotate avatar pose bones so every segment points like the BG3 rest pose."""
    set_mode(avatar, "POSE")
    for pb in avatar.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = Quaternion()
        pb.location = (0, 0, 0)
        pb.scale = (1, 1, 1)
    bpy.context.view_layer.update()

    # process parents before children
    order = sorted(avatar.pose.bones, key=lambda pb: len(pb.parent_recursive))
    seg_child = {}
    for parent, child in SEGMENTS:
        if parent in mapping and child in mapping and parent not in seg_child:
            seg_child[parent] = child
    abone_to_human = {a: h for h, (a, _b) in mapping.items()}
    palm = {}
    for side in ("left", "right"):
        i, l = mapping.get(side + "IndexProximal"), mapping.get(side + "LittleProximal")
        if i and l:
            palm[side + "Hand"] = (side + "IndexProximal", side + "LittleProximal")
            palm[side + "LowerArm"] = palm[side + "Hand"]

    for pb in order:
        human = abone_to_human.get(pb.name)
        if human is None or human not in seg_child:
            continue
        child = seg_child[human]
        a_head = avatar.matrix_world @ pb.head
        a_child = avatar.matrix_world @ avatar.pose.bones[mapping[child][0]].head
        b_vec = b_joints[mapping[child][1]] - b_joints[mapping[human][1]]
        a_vec = a_child - a_head
        if a_vec.length < 1e-6 or b_vec.length < 1e-6:
            continue
        rot = a_vec.rotation_difference(b_vec)
        # twist around the segment so the palm faces the same way
        if human in palm:
            p1, p2 = palm[human]
            av = rot @ ((avatar.matrix_world @ avatar.pose.bones[mapping[p1][0]].head) -
                        (avatar.matrix_world @ avatar.pose.bones[mapping[p2][0]].head))
            bv = b_joints[mapping[p1][1]] - b_joints[mapping[p2][1]]
            axis = b_vec.normalized()
            av -= axis * av.dot(axis)
            bv -= axis * bv.dot(axis)
            if av.length > 1e-6 and bv.length > 1e-6:
                ang = av.angle(bv)
                if av.cross(bv).dot(axis) < 0:
                    ang = -ang
                rot = Quaternion(axis, ang) @ rot
        m = Matrix.Translation(a_head) @ rot.to_matrix().to_4x4() @ Matrix.Translation(-a_head)
        pb.matrix = avatar.matrix_world.inverted() @ m @ avatar.matrix_world @ pb.matrix
        bpy.context.view_layer.update()
    set_mode(avatar, "OBJECT")


def _evaluated(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    m = ev.to_mesh()
    co = np.empty(len(m.vertices) * 3, np.float64)
    m.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    return co


def apply_pose_as_rest(avatar, meshes):
    """Freeze the current pose into meshes (with shape keys) and the armature rest."""
    for obj in meshes:
        n = len(obj.data.vertices)
        keys = obj.data.shape_keys.key_blocks if obj.data.shape_keys else []
        if not keys:
            co = _evaluated(obj)
            if co.size == n * 3:
                obj.data.vertices.foreach_set("co", co)
            continue
        values = [k.value for k in keys]
        obj.show_only_shape_key = True
        results = []
        for i, _k in enumerate(keys):
            obj.active_shape_key_index = i
            results.append(_evaluated(obj))
        obj.show_only_shape_key = False
        for i, k in enumerate(keys):
            k.data.foreach_set("co", results[i])
            k.value = values[i]
        obj.data.vertices.foreach_set("co", results[0])
        obj.data.update()
    set_mode(avatar, "POSE")
    bpy.ops.pose.armature_apply(selected=False)
    set_mode(avatar, "OBJECT")


# ---------------------------------------------------------------------- proportions
def humanoid_tree(info, avatar, mapping):
    parents = {}
    for human in mapping:
        parents[human] = _humanoid_parent(info, avatar, human)
        while parents[human] is not None and parents[human] not in mapping:
            parents[human] = _humanoid_parent(info, avatar, parents[human])
    return parents


def conform_lengths(info, avatar, meshes, mapping, b_joints, amount):
    """Move joints toward BG3 limb lengths by `amount` (0..1) and deform the meshes to match.

    Returns final avatar joint positions per humanoid bone."""
    a_j = joints(avatar)
    parents = humanoid_tree(info, avatar, mapping)
    seg_child = {}
    for parent, child in SEGMENTS:
        if parent in mapping and child in mapping and parent not in seg_child:
            seg_child[parent] = child

    offsets = {}
    hips = "hips" if "hips" in mapping else None
    order = sorted(mapping.keys(), key=lambda h: len(avatar.data.bones[mapping[h][0]].parent_recursive))
    for human in order:
        abone, bbone = mapping[human]
        par = parents.get(human)
        if par is None:
            d = b_joints[bbone] - a_j[abone]
            offsets[human] = Vector((d.x, d.y, d.z * amount)) if human == hips else Vector((d.x, d.y, 0))
            continue
        pa, pb = a_j[mapping[par][0]], b_joints[mapping[par][1]]
        seg_a = a_j[abone] - pa
        seg_b = b_joints[bbone] - pb
        la, lb = seg_a.length, seg_b.length
        grow = Vector((0, 0, 0))
        if la > 1e-6:
            grow = seg_a.normalized() * ((la + (lb - la) * amount) - la)
        offsets[human] = offsets[par] + grow

    # per avatar bone displacement function data
    abone_human = {a: h for h, (a, _b) in mapping.items()}

    def mapped_ancestor(bname):
        b = avatar.data.bones.get(bname)
        while b is not None:
            if b.name in abone_human:
                return abone_human[b.name]
            b = b.parent
        return hips

    bone_info = {}
    for b in avatar.data.bones:
        human = mapped_ancestor(b.name)
        if human is None:
            continue
        if b.name in abone_human and human in seg_child:
            child = seg_child[human]
            bone_info[b.name] = (offsets[human], offsets[child], a_j[b.name], a_j[mapping[child][0]])
        else:
            bone_info[b.name] = (offsets[human], None, None, None)

    for obj in meshes:
        groups = {g.index: g.name for g in obj.vertex_groups}
        base = mesh_coords(obj)
        disp = np.zeros_like(base)
        for v in obj.data.vertices:
            total = 0.0
            acc = Vector((0, 0, 0))
            co = Vector(base[v.index])
            for g in v.groups:
                name = groups.get(g.group)
                if name not in bone_info or g.weight <= 0:
                    continue
                o0, o1, h0, h1 = bone_info[name]
                if o1 is None:
                    d = o0
                else:
                    seg = h1 - h0
                    t = 0.0 if seg.length_squared < 1e-12 else max(0.0, min(1.0, (co - h0).dot(seg) / seg.length_squared))
                    d = o0.lerp(o1, t)
                acc += d * g.weight
                total += g.weight
            if total > 0:
                disp[v.index] = acc / total
        new = (base + disp).ravel()
        obj.data.vertices.foreach_set("co", new)
        if obj.data.shape_keys:
            for k in obj.data.shape_keys.key_blocks:
                kc = np.empty(len(base) * 3)
                k.data.foreach_get("co", kc)
                k.data.foreach_set("co", (kc.reshape(-1, 3) + disp).ravel())
        obj.data.update()

    return {h: a_j[mapping[h][0]] + offsets[h] for h in mapping}


# ---------------------------------------------------------------------- weights
def remap_weights(avatar, body, meshes, mapping):
    abone_to_b = {a: b for _h, (a, b) in mapping.items()}

    def target(bname):
        b = avatar.data.bones.get(bname)
        while b is not None:
            if b.name in abone_to_b:
                return abone_to_b[b.name]
            b = b.parent
        return mapping["hips"][1] if "hips" in mapping else body.data.bones[0].name

    for obj in meshes:
        names = {g.index: g.name for g in obj.vertex_groups}
        weights = [dict() for _ in obj.data.vertices]
        for v in obj.data.vertices:
            for g in v.groups:
                if g.weight <= 0 or g.group not in names:
                    continue
                t = target(names[g.group])
                weights[v.index][t] = weights[v.index].get(t, 0.0) + g.weight
        for g in list(obj.vertex_groups):
            obj.vertex_groups.remove(g)
        created = {}
        for i, w in enumerate(weights):
            for bname, val in w.items():
                vg = created.get(bname)
                if vg is None:
                    vg = created[bname] = obj.vertex_groups.new(name=bname)
                vg.add([i], val, "REPLACE")


def distribute_twist(body, meshes, mapping, final_joints):
    """Share upper/lower limb weights with BG3 twist bones (e.g. ShoulderPart1_L)."""
    b_j = joints(body)
    pairs = []
    for parent, child in SEGMENTS:
        if parent in mapping and child in mapping:
            pairs.append((mapping[parent][1], mapping[child][1], parent, child))
    for bname, cname, ph, ch in pairs:
        m = re.match(r"(.+?)(_[LRM])$", bname)
        if not m:
            continue
        stem, side = m.groups()
        rx = re.compile("^" + re.escape(stem) + r"(Part|Twist|Roll)\d*" + re.escape(side) + "$", re.I)
        parts = [b.name for b in body.data.bones if rx.match(b.name)]
        if not parts:
            continue
        h0, h1 = b_j[bname], b_j[cname]
        seg = h1 - h0
        if seg.length_squared < 1e-10:
            continue
        stations = sorted([(0.0, bname)] + [(max(0.0, min(1.0, (b_j[p] - h0).dot(seg) / seg.length_squared)), p)
                                            for p in parts])
        a0, a1 = final_joints[ph], final_joints[ch]
        aseg = a1 - a0
        for obj in meshes:
            src = obj.vertex_groups.get(bname)
            if src is None:
                continue
            dst = {p: obj.vertex_groups.get(p) or obj.vertex_groups.new(name=p) for p in parts}
            dst[bname] = src
            for v in obj.data.vertices:
                w = 0.0
                for g in v.groups:
                    if g.group == src.index:
                        w = g.weight
                if w <= 0:
                    continue
                t = max(0.0, min(1.0, (v.co - a0).dot(aseg) / max(aseg.length_squared, 1e-10)))
                shares = {}
                for k in range(len(stations)):
                    t0, n0 = stations[k]
                    if k + 1 < len(stations):
                        t1, n1 = stations[k + 1]
                        if t0 <= t <= t1:
                            f = 0.0 if t1 - t0 < 1e-6 else (t - t0) / (t1 - t0)
                            shares = {n0: 1 - f, n1: f}
                            break
                    else:
                        shares = {n0: 1.0}
                src.remove([v.index])
                for n, f in shares.items():
                    if f > 1e-4:
                        dst[n].add([v.index], w * f, "ADD")


# ---------------------------------------------------------------------- export skeleton
def build_export_skeleton(body, mapping, final_joints, keep_proportions):
    """Copy of the BG3 skeleton with joints moved onto the avatar (orientations kept)."""
    data = body.data.copy()
    exp = bpy.data.objects.new("BG3_Export_Skeleton", data)
    bpy.context.scene.collection.objects.link(exp)
    exp.matrix_world = body.matrix_world.copy()
    if not keep_proportions:
        return exp
    b_j = joints(body)
    delta = {}
    b_to_h = {b: h for h, (_a, b) in mapping.items()}
    for h, (_a, b) in mapping.items():
        delta[b] = final_joints[h] - b_j[b]
    seg_child = {}
    for parent, child in SEGMENTS:
        if parent in mapping and child in mapping and mapping[parent][1] not in seg_child:
            seg_child[mapping[parent][1]] = mapping[child][1]

    def bone_delta(bone):
        if bone.name in delta:
            return delta[bone.name]
        anc = bone.parent
        while anc is not None and anc.name not in delta:
            anc = anc.parent
        if anc is None:
            return Vector((0, 0, 0))
        d0 = delta[anc.name]
        child = seg_child.get(anc.name)
        if child:  # helper/twist bones along a limb segment
            h0, h1 = b_j[anc.name], b_j[child]
            seg = h1 - h0
            if seg.length_squared > 1e-10:
                t = max(0.0, min(1.0, (b_j[bone.name] - h0).dot(seg) / seg.length_squared))
                return d0.lerp(delta[child], t)
        return d0

    deltas = {b.name: bone_delta(b) for b in data.bones}
    set_mode(exp, "EDIT")
    for eb in data.edit_bones:
        eb.use_connect = False
    for eb in data.edit_bones:
        d = deltas[eb.name]
        eb.head += d
        eb.tail += d
    set_mode(exp, "OBJECT")
    return exp


def bind_meshes(meshes, skeleton):
    for obj in meshes:
        for mod in list(obj.modifiers):
            if mod.type == "ARMATURE":
                obj.modifiers.remove(mod)
        obj.parent = skeleton
        obj.matrix_parent_inverse = skeleton.matrix_world.inverted()
        mod = obj.modifiers.new("Armature", "ARMATURE")
        mod.object = skeleton


def limit_influences(meshes, limit=4):
    for obj in meshes:
        for v in obj.data.vertices:
            gs = sorted([(g.weight, g.group) for g in v.groups if g.weight > 0], reverse=True)
            drop = gs[limit:]
            keep = gs[:limit]
            total = sum(w for w, _ in keep) or 1.0
            for _w, gi in drop:
                obj.vertex_groups[gi].remove([v.index])
            for w, gi in keep:
                obj.vertex_groups[gi].add([v.index], w / total, "REPLACE")
        # every vertex must be weighted
        root = obj.vertex_groups[0] if obj.vertex_groups else None
        if root:
            for v in obj.data.vertices:
                if not any(g.weight > 0 for g in v.groups):
                    root.add([v.index], 1.0, "REPLACE")


def ensure_skinned(meshes, arm):
    """LSLib turns a mesh weighted to a single bone into a rigid (unskinned) attachment;
    character meshes must stay skinned, so give one vertex a tiny second influence."""
    bones = arm.data.bones
    for obj in meshes:
        used = set()
        for v in obj.data.vertices:
            for g in v.groups:
                if g.weight > 0:
                    used.add(obj.vertex_groups[g.group].name)
        used &= set(bones.keys())
        if len(used) != 1:
            continue
        main = bones[next(iter(used))]
        other = main.parent or (main.children[0] if main.children else None)
        if other is None or not obj.data.vertices:
            continue
        target = other.head_local
        co = mesh_coords(obj)
        vi = int(np.argmin(((co - np.array(target)) ** 2).sum(axis=1)))
        obj.vertex_groups[main.name].add([vi], 0.98, "REPLACE")
        (obj.vertex_groups.get(other.name) or obj.vertex_groups.new(name=other.name)).add([vi], 0.02, "REPLACE")


# ---------------------------------------------------------------------- misc
def separate_by_material(meshes):
    """One object per material (LSLib expects one primitive per mesh)."""
    out = []
    for obj in meshes:
        if len(obj.data.materials) <= 1:
            out.append(obj)
            continue
        before = {o.name for o in bpy.context.scene.objects}
        set_mode(obj, "EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.separate(type="MATERIAL")
        set_mode(obj, "OBJECT")
        out.append(obj)
        out += [o for o in _objects_added(before) if o.type == "MESH"]
    result = []
    for o in out:
        if len(o.data.vertices) == 0:
            bpy.data.objects.remove(o, do_unlink=True)
            continue
        # drop unused material slots
        used = {p.material_index for p in o.data.polygons}
        if len(o.data.materials) > 1 and len(used) == 1:
            mat = o.data.materials[next(iter(used))]
            o.data.materials.clear()
            o.data.materials.append(mat)
            for p in o.data.polygons:
                p.material_index = 0
        result.append(o)
    return result


def material_of(obj):
    return obj.data.materials[0] if obj.data.materials else None


def base_color_image(mat):
    """Base colour texture of an imported glTF material."""
    if mat is None or not mat.use_nodes:
        return None
    nodes = mat.node_tree.nodes
    for n in nodes:
        if n.type == "BSDF_PRINCIPLED":
            inp = n.inputs.get("Base Color")
            if inp and inp.is_linked:
                src = inp.links[0].from_node
                for _ in range(4):
                    if src.type == "TEX_IMAGE":
                        return src.image
                    ins = [i for i in src.inputs if i.is_linked]
                    if not ins:
                        break
                    src = ins[0].links[0].from_node
    for n in nodes:
        if n.type == "TEX_IMAGE" and n.image is not None:
            return n.image
    return None


def image_rgba(image):
    """Image pixels as uint8 (h, w, 4), top row first."""
    w, h = image.size
    if w == 0 or h == 0:
        return None
    px = np.empty(w * h * 4, np.float32)
    image.pixels.foreach_get(px)
    arr = px.reshape(h, w, 4)[::-1]
    return np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)


def crown_height(meshes, prefer=("face", "head", "body")):
    best = None
    for key in prefer:
        cands = [o for o in meshes if key in o.name.lower() and "hair" not in o.name.lower()]
        if cands:
            best = cands
            break
    best = best or [o for o in meshes if "hair" not in o.name.lower()] or meshes
    top = -1e9
    for o in best:
        co = mesh_coords(o)
        if len(co):
            top = max(top, float((np.c_[co, np.ones(len(co))] @ np.array(o.matrix_world).T)[:, 2].max()))
    return top


def name_shape_keys(meshes, names_by_mesh):
    """Blender's importer only reads mesh-level morph names; VRM 0.x stores them per primitive."""
    for obj in meshes:
        sk = obj.data.shape_keys
        if not sk:
            continue
        base = re.sub(r"\.\d{3}$", "", obj.data.name)
        names = names_by_mesh.get(base) or names_by_mesh.get(re.sub(r"\.\d{3}$", "", obj.name))
        if not names:
            continue
        for k in list(sk.key_blocks)[1:]:
            m = re.fullmatch(r"target_(\d+)", k.name)
            if m and int(m.group(1)) < len(names) and names[int(m.group(1))]:
                k.name = names[int(m.group(1))]


def keep_shape_keys(meshes, wanted):
    """Remove shape keys not used by any expression (smaller, faster GR2)."""
    for obj in meshes:
        sk = obj.data.shape_keys
        if not sk:
            continue
        names = [k.name for k in sk.key_blocks]
        for k in list(sk.key_blocks)[1:]:
            k.name = vrmlib.clean_shape_name(k.name)
        if not any(vrmlib.clean_shape_name(n) in wanted for n in names[1:]):
            obj.shape_key_clear()
            continue
        for k in list(sk.key_blocks)[1:]:
            if k.name not in wanted:
                obj.shape_key_remove(k)
