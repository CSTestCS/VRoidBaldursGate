"""Fitting a VRoid avatar onto a Baldur's Gate 3 body skeleton (numpy, glTF space: Y up).

Steps:
  1. load the VRM and the game's body (converted to glb by LSLib), with every mesh
     vertex skinned into its rest position
  2. turn the avatar to face the same way as the body, scale it to the body's height
  3. map VRM humanoid bones to BG3 bones (by name, then by position)
  4. pose the avatar's limbs along the BG3 rest pose (T-pose -> BG3 pose) and make
     that its rest shape (blend shapes follow)
  5. optionally conform limb lengths to BG3 (0 = keep the avatar's proportions)
  6. move the avatar's weights onto BG3 bones (with twist-bone distribution)
  7. build the export skeleton: the BG3 skeleton with every joint moved onto the
     avatar's joints (bone orientations unchanged, so game animations still apply)
"""

import re

import numpy as np

from . import gltf as G

UP = 1  # glTF is Y-up

# VRM humanoid bone -> BG3 bone name candidates. "{S}" is replaced by the side suffix.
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


# ---------------------------------------------------------------------- math
def normalize(v, axis=-1):
    n = np.linalg.norm(v, axis=axis, keepdims=True)
    return v / np.where(n < 1e-12, 1.0, n)


def axis_angle(axis, angle):
    axis = axis / np.linalg.norm(axis)
    x, y, z = axis
    c, s = np.cos(angle), np.sin(angle)
    C = 1 - c
    return np.array([[c + x * x * C, x * y * C - z * s, x * z * C + y * s],
                     [y * x * C + z * s, c + y * y * C, y * z * C - x * s],
                     [z * x * C - y * s, z * y * C + x * s, c + z * z * C]])


def rotation_between(a, b):
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if np.linalg.norm(v) < 1e-9:
        if c > 0:
            return np.eye(3)
        perp = np.cross(a, [1.0, 0, 0])
        if np.linalg.norm(perp) < 1e-6:
            perp = np.cross(a, [0, 1.0, 0])
        return axis_angle(perp, np.pi)
    return axis_angle(v, np.arctan2(np.linalg.norm(v), c))


def mat4(rot=None, trans=None):
    m = np.eye(4)
    if rot is not None:
        m[:3, :3] = rot
    if trans is not None:
        m[:3, 3] = trans
    return m


def about(point, rot):
    return mat4(trans=point) @ mat4(rot) @ mat4(trans=-np.asarray(point))


# ---------------------------------------------------------------------- data
class Skeleton:
    def __init__(self, names, parents, world, nodes=None):
        self.names = list(names)
        self.parents = list(parents)
        self.world = np.array(world, float)
        self.nodes = list(nodes) if nodes is not None else list(range(len(names)))
        self.index = {n: i for i, n in enumerate(self.names)}
        self.children = [[] for _ in self.names]
        for i, p in enumerate(self.parents):
            if p >= 0:
                self.children[p].append(i)

    def pos(self, name_or_index):
        i = self.index[name_or_index] if isinstance(name_or_index, str) else name_or_index
        return self.world[i, :3, 3].copy()

    def joints(self):
        return {n: self.world[i, :3, 3].copy() for i, n in enumerate(self.names)}

    def depth(self, i):
        d = 0
        while self.parents[i] >= 0:
            i = self.parents[i]
            d += 1
        return d

    def subtree(self, i):
        out, stack = [], [i]
        while stack:
            k = stack.pop()
            out.append(k)
            stack.extend(self.children[k])
        return out

    def ancestors(self, i):
        i = self.parents[i]
        while i >= 0:
            yield i
            i = self.parents[i]


class Part:
    """One mesh primitive: one material, vertices in world rest space."""

    def __init__(self, name, source, material, pos, nrm, uv, joints, weights, tris, morphs):
        self.name, self.source, self.material = name, source, material
        self.pos, self.nrm, self.uv = pos, nrm, uv
        self.joints, self.weights, self.tris = joints, weights, tris
        self.morphs = morphs  # list of [name, dpos, dnrm]
        self.out_joints = None
        self.out_weights = None


def _vertex_normals(pos, tris):
    n = np.zeros_like(pos)
    fn = np.cross(pos[tris[:, 1]] - pos[tris[:, 0]], pos[tris[:, 2]] - pos[tris[:, 0]])
    for k in range(3):
        np.add.at(n, tris[:, k], fn)
    return normalize(n)


def load_model(path, skin_joints_only=True):
    """Read a skinned glb/vrm. Returns (Gltf, Skeleton, [Part])."""
    g = G.Gltf(path)
    world = g.world_matrices()
    skins = g.json.get("skins", [])
    if not skins:
        raise FitError("No skeleton found in " + str(path))
    joint_nodes = []
    for sk in skins:
        for j in sk["joints"]:
            if j not in joint_nodes:
                joint_nodes.append(j)
    node_set = set(joint_nodes)
    if not skin_joints_only:  # include non-joint ancestors (VRM humanoid bones may be among them)
        for j in list(joint_nodes):
            p = g.parents[j]
            while p >= 0:
                if p not in node_set and "mesh" not in g.nodes[p]:
                    node_set.add(p)
                    joint_nodes.append(p)
                p = g.parents[p]
    parents = []
    for j in joint_nodes:
        p = g.parents[j]
        while p >= 0 and p not in node_set:
            p = g.parents[p]
        parents.append(joint_nodes.index(p) if p >= 0 else -1)
    skel = Skeleton([g.node_name(j) for j in joint_nodes], parents, world[joint_nodes], joint_nodes)
    node_to_skel = {n: i for i, n in enumerate(joint_nodes)}

    materials = g.json.get("materials", [])
    parts = []
    for ni, node in enumerate(g.nodes):
        if "mesh" not in node:
            continue
        mesh_index = node["mesh"]
        mesh = g.json["meshes"][mesh_index]
        names = g.morph_names(mesh_index)
        skin = skins[node["skin"]] if "skin" in node else None
        if skin is not None:
            ibm = (g.accessor(skin["inverseBindMatrices"], True).reshape(-1, 4, 4).transpose(0, 2, 1)
                   if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(skin["joints"]), 1, 1)))
            jm = np.array([world[j] @ ibm[k] for k, j in enumerate(skin["joints"])])
            jmap = np.array([node_to_skel[j] for j in skin["joints"]])
        for pi, prim in enumerate(mesh.get("primitives", [])):
            if prim.get("mode", 4) != 4:
                continue
            a = prim["attributes"]
            if "POSITION" not in a:
                continue
            nverts = g.json["accessors"][a["POSITION"]]["count"]
            idx = (g.accessor(prim["indices"]).ravel().astype(np.int64) if "indices" in prim
                   else np.arange(nverts))
            if len(idx) < 3:
                continue
            used, tris = np.unique(idx, return_inverse=True)
            tris = tris.reshape(-1, 3)
            pos = g.accessor(a["POSITION"], True)[used]
            nrm = g.accessor(a["NORMAL"], True)[used] if "NORMAL" in a else None
            uv = g.accessor(a["TEXCOORD_0"], True)[used] if "TEXCOORD_0" in a else np.zeros((len(used), 2))
            morphs = []
            for k, t in enumerate(prim.get("targets", []) or []):
                dp = g.accessor(t["POSITION"], True)[used] if "POSITION" in t else np.zeros((len(used), 3))
                dn = g.accessor(t["NORMAL"], True)[used] if "NORMAL" in t else np.zeros((len(used), 3))
                morphs.append([names[k] if k < len(names) else "target_%d" % k, dp, dn])
            if skin is not None and "JOINTS_0" in a and "WEIGHTS_0" in a:
                jj = g.accessor(a["JOINTS_0"]).astype(np.int64)[used]
                ww = g.accessor(a["WEIGHTS_0"], True)[used]
                tot = ww.sum(axis=1, keepdims=True)
                ww = np.where(tot > 0, ww / np.where(tot > 0, tot, 1), np.array([1.0, 0, 0, 0]))
                T = np.einsum("vk,vkij->vij", ww, jm[jj])
                joints = jmap[jj]
            else:
                owner = ni
                while owner >= 0 and owner not in node_to_skel:
                    owner = g.parents[owner]
                T = np.repeat(world[ni][None], len(used), axis=0)
                joints = np.zeros((len(used), 4), np.int64)
                joints[:, 0] = node_to_skel.get(owner, 0)
                ww = np.zeros((len(used), 4))
                ww[:, 0] = 1.0
            L = T[:, :3, :3]
            pos = np.einsum("vij,vj->vi", L, pos) + T[:, :3, 3]
            nrm = _vertex_normals(pos, tris) if nrm is None else normalize(np.einsum("vij,vj->vi", L, nrm))
            for m in morphs:
                m[1] = np.einsum("vij,vj->vi", L, m[1])
                m[2] = np.einsum("vij,vj->vi", L, m[2])
            mat = prim.get("material", -1)
            mname = materials[mat].get("name", "material%d" % mat) if 0 <= mat < len(materials) else "mesh%d_%d" % (mesh_index, pi)
            source = node.get("name") or mesh.get("name") or "mesh%d" % mesh_index
            parts.append(Part(mname, source, mat, pos, nrm, uv, joints, ww, tris, morphs))
    return g, skel, parts


def transform(skel, parts, m):
    """Apply a 4x4 transform to an avatar (skeleton and meshes)."""
    skel.world = np.einsum("ij,njk->nik", m, skel.world)
    lin = m[:3, :3]
    for p in parts:
        p.pos = p.pos @ lin.T + m[:3, 3]
        p.nrm = normalize(p.nrm @ lin.T)
        for mo in p.morphs:
            mo[1] = mo[1] @ lin.T
            mo[2] = mo[2] @ lin.T


def crown_height(parts, prefer=("face", "head", "body")):
    best = None
    for key in prefer:
        c = [p for p in parts if key in p.source.lower() and "hair" not in p.source.lower()]
        if c:
            best = c
            break
    best = best or [p for p in parts if "hair" not in (p.source + p.name).lower()] or parts
    return max(float(p.pos[:, UP].max()) for p in best if len(p.pos))


# ---------------------------------------------------------------------- mapping
def map_bones(info, askel, bskel):
    """VRM humanoid name -> (avatar bone name, BG3 bone name)."""
    bnames = {n.lower(): n for n in bskel.names}
    used = set()
    result = {}
    for human, abone in info.human_bones.items():
        if abone not in askel.index:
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


def nearest_fallback(info, mapping, a_joints, b_joints):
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
            if (human.startswith("left") or human.startswith("right")) and q[0] * p[0] < 0:
                continue
            d = float(np.linalg.norm(q - p))
            if d < bd:
                best, bd = bname, d
        if best:
            mapping[human] = (abone, best)
            used.add(best)
    return mapping


def forward_vector(jts, mapping, which):
    """Horizontal forward direction from the feet (toe minus ankle)."""
    acc = np.zeros(3)
    for side in ("left", "right"):
        f, t = mapping.get(side + "Foot"), mapping.get(side + "Toes")
        if f and t and f[which] in jts and t[which] in jts:
            acc += jts[t[which]] - jts[f[which]]
    acc[UP] = 0
    if np.linalg.norm(acc) < 1e-6:
        return np.array([0, 0, 1.0])
    return acc / np.linalg.norm(acc)


def yaw_between(a, b):
    """Rotation about the up axis turning horizontal vector a onto b."""
    ang = np.arctan2(a[2] * b[0] - a[0] * b[2], a[0] * b[0] + a[2] * b[2])
    return axis_angle(np.array([0, 1.0, 0]), ang)


# ---------------------------------------------------------------------- posing
def _seg_children(mapping):
    seg = {}
    for parent, child in SEGMENTS:
        if parent in mapping and child in mapping and parent not in seg:
            seg[parent] = child
    return seg


def skin_parts(parts, D):
    """Deform parts by per-joint world deltas D (n,4,4); the result becomes the rest shape."""
    for p in parts:
        T = np.einsum("vk,vkij->vij", p.weights, D[p.joints])
        L = T[:, :3, :3]
        p.pos = np.einsum("vij,vj->vi", L, p.pos) + T[:, :3, 3]
        p.nrm = normalize(np.einsum("vij,vj->vi", L, p.nrm))
        for m in p.morphs:
            m[1] = np.einsum("vij,vj->vi", L, m[1])
            m[2] = np.einsum("vij,vj->vi", L, m[2])


def align_pose(askel, parts, mapping, b_joints):
    """Rotate avatar bones so every segment points like the BG3 rest pose, then bake it."""
    n = len(askel.names)
    D = np.tile(np.eye(4), (n, 1, 1))
    rest = askel.world.copy()

    def posed(i):
        return (D[i] @ rest[i])[:3, 3]

    seg_child = _seg_children(mapping)
    abone_to_human = {a: h for h, (a, _b) in mapping.items()}
    palm = {}
    for side in ("left", "right"):
        if mapping.get(side + "IndexProximal") and mapping.get(side + "LittleProximal"):
            palm[side + "Hand"] = (side + "IndexProximal", side + "LittleProximal")
            palm[side + "LowerArm"] = palm[side + "Hand"]
    order = sorted(range(n), key=askel.depth)
    for i in order:
        human = abone_to_human.get(askel.names[i])
        if human is None or human not in seg_child:
            continue
        child = seg_child[human]
        ci = askel.index[mapping[child][0]]
        head = posed(i)
        a_vec = posed(ci) - head
        b_vec = b_joints[mapping[child][1]] - b_joints[mapping[human][1]]
        if np.linalg.norm(a_vec) < 1e-6 or np.linalg.norm(b_vec) < 1e-6:
            continue
        rot = rotation_between(a_vec, b_vec)
        if human in palm:  # twist around the segment so the palm faces the same way
            p1, p2 = palm[human]
            av = rot @ (posed(askel.index[mapping[p1][0]]) - posed(askel.index[mapping[p2][0]]))
            bv = b_joints[mapping[p1][1]] - b_joints[mapping[p2][1]]
            axis = b_vec / np.linalg.norm(b_vec)
            av = av - axis * av.dot(axis)
            bv = bv - axis * bv.dot(axis)
            if np.linalg.norm(av) > 1e-6 and np.linalg.norm(bv) > 1e-6:
                ang = np.arccos(np.clip(normalize(av).dot(normalize(bv)), -1, 1))
                if np.cross(av, bv).dot(axis) < 0:
                    ang = -ang
                rot = axis_angle(axis, ang) @ rot
        M = about(head, rot)
        for k in askel.subtree(i):
            D[k] = M @ D[k]
    skin_parts(parts, D)
    askel.world = np.einsum("nij,njk->nik", D, rest)


# ---------------------------------------------------------------------- proportions
def humanoid_parents(askel, mapping):
    abone_to_human = {a: h for h, (a, _b) in mapping.items()}
    parents = {}
    for human, (abone, _b) in mapping.items():
        parents[human] = None
        for anc in askel.ancestors(askel.index[abone]):
            h = abone_to_human.get(askel.names[anc])
            if h is not None:
                parents[human] = h
                break
    return parents


def mapped_ancestor_humans(askel, mapping):
    """For every avatar joint: the humanoid bone it belongs to (itself or closest mapped ancestor)."""
    abone_to_human = {a: h for h, (a, _b) in mapping.items()}
    out = []
    for i, name in enumerate(askel.names):
        h = abone_to_human.get(name)
        if h is None:
            for anc in askel.ancestors(i):
                h = abone_to_human.get(askel.names[anc])
                if h is not None:
                    break
        out.append(h if h is not None else ("hips" if "hips" in mapping else None))
    return out


def conform_lengths(askel, parts, mapping, b_joints, amount):
    """Move joints toward BG3 limb lengths by `amount` (0..1) and deform meshes to match.

    Returns final avatar joint positions per humanoid bone."""
    a_j = askel.joints()
    parents = humanoid_parents(askel, mapping)
    seg_child = _seg_children(mapping)
    hips = "hips" if "hips" in mapping else None
    offsets = {}
    order = sorted(mapping.keys(), key=lambda h: askel.depth(askel.index[mapping[h][0]]))
    for human in order:
        abone, bbone = mapping[human]
        par = parents.get(human)
        if par is None:
            d = b_joints[bbone] - a_j[abone]
            if human == hips:
                offsets[human] = np.array([d[0], d[1] * amount, d[2]])
            else:
                offsets[human] = np.array([d[0], 0.0, d[2]])
            continue
        seg_a = a_j[abone] - a_j[mapping[par][0]]
        seg_b = b_joints[bbone] - b_joints[mapping[par][1]]
        la, lb = np.linalg.norm(seg_a), np.linalg.norm(seg_b)
        grow = np.zeros(3)
        if la > 1e-6:
            grow = seg_a / la * ((la + (lb - la) * amount) - la)
        offsets[human] = offsets[par] + grow

    n = len(askel.names)
    O0, O1, H0, H1 = (np.zeros((n, 3)) for _ in range(4))
    has_seg = np.zeros(n, bool)
    valid = np.zeros(n, bool)
    owner = mapped_ancestor_humans(askel, mapping)
    for i, name in enumerate(askel.names):
        h = owner[i]
        if h is None or h not in offsets:
            continue
        valid[i] = True
        O0[i] = offsets[h]
        if mapping[h][0] == name and h in seg_child:
            c = seg_child[h]
            has_seg[i] = True
            O1[i] = offsets[c]
            H0[i] = a_j[name]
            H1[i] = a_j[mapping[c][0]]

    for p in parts:
        acc = np.zeros_like(p.pos)
        total = np.zeros(len(p.pos))
        for k in range(p.joints.shape[1]):
            j = p.joints[:, k]
            w = p.weights[:, k] * valid[j]
            seg = H1[j] - H0[j]
            ll = (seg * seg).sum(axis=1)
            t = np.clip(((p.pos - H0[j]) * seg).sum(axis=1) / np.where(ll < 1e-12, 1, ll), 0, 1)
            d = np.where(has_seg[j][:, None], O0[j] + (O1[j] - O0[j]) * t[:, None], O0[j])
            acc += d * w[:, None]
            total += w
        disp = np.where(total[:, None] > 0, acc / np.where(total > 0, total, 1)[:, None], 0)
        p.pos = p.pos + disp
    return {h: a_j[mapping[h][0]] + offsets[h] for h in mapping}


# ---------------------------------------------------------------------- weights
def remap_weights(askel, bskel, parts, mapping):
    """Dense per-part weight matrices over the BG3 bones (p.W, shape (N, nBG3))."""
    owner = mapped_ancestor_humans(askel, mapping)
    fallback = bskel.index[mapping["hips"][1]] if "hips" in mapping else 0
    target = np.array([bskel.index[mapping[h][1]] if h in mapping else fallback for h in owner])
    nb = len(bskel.names)
    for p in parts:
        W = np.zeros((len(p.pos), nb))
        rows = np.arange(len(p.pos))
        for k in range(p.joints.shape[1]):
            np.add.at(W, (rows, target[p.joints[:, k]]), p.weights[:, k])
        p.W = W


def distribute_twist(bskel, parts, mapping, final_joints):
    """Share upper/lower limb weights with BG3 twist bones (e.g. ShoulderPart1_L)."""
    b_j = bskel.joints()
    for parent, child in SEGMENTS:
        if parent not in mapping or child not in mapping:
            continue
        bname, cname = mapping[parent][1], mapping[child][1]
        m = re.match(r"(.+?)(_[LRM])$", bname)
        if not m:
            continue
        stem, side = m.groups()
        rx = re.compile("^" + re.escape(stem) + r"(Part|Twist|Roll)\d*" + re.escape(side) + "$", re.I)
        twist = [n for n in bskel.names if rx.match(n)]
        if not twist:
            continue
        h0, h1 = b_j[bname], b_j[cname]
        seg = h1 - h0
        ll = seg.dot(seg)
        if ll < 1e-10:
            continue
        stations = sorted([(0.0, bname)] + [(float(np.clip((b_j[t] - h0).dot(seg) / ll, 0, 1)), t) for t in twist])
        ts = np.array([s[0] for s in stations])
        cols = [bskel.index[s[1]] for s in stations]
        a0, a1 = final_joints[parent], final_joints[child]
        aseg = a1 - a0
        al = max(aseg.dot(aseg), 1e-10)
        src = bskel.index[bname]
        for p in parts:
            w = p.W[:, src].copy()
            sel = w > 0
            if not sel.any():
                continue
            t = np.clip(((p.pos[sel] - a0) @ aseg) / al, 0, 1)
            k = np.clip(np.searchsorted(ts, t, side="right") - 1, 0, len(ts) - 1)
            nxt = np.minimum(k + 1, len(ts) - 1)
            span = ts[nxt] - ts[k]
            f = np.where((nxt > k) & (span > 1e-6), (t - ts[k]) / np.where(span > 1e-6, span, 1), 0.0)
            ws = w[sel]
            p.W[sel, src] = 0
            rows = np.nonzero(sel)[0]
            cols_arr = np.array(cols)
            np.add.at(p.W, (rows, cols_arr[k]), ws * (1 - f))
            np.add.at(p.W, (rows, cols_arr[nxt]), ws * f)


def finalize_weights(bskel, parts, mapping, limit=4):
    """Top `limit` influences per vertex, normalized; every mesh stays skinned (>= 2 bones)."""
    fallback = bskel.index[mapping["hips"][1]] if "hips" in mapping else 0
    for p in parts:
        W = p.W
        W[W < 1e-5] = 0
        empty = W.sum(axis=1) <= 0
        W[empty, fallback] = 1.0
        # LSLib turns a mesh weighted to a single bone into a rigid (unskinned) attachment
        used = np.nonzero(W.sum(axis=0) > 0)[0]
        if len(used) == 1:
            main = int(used[0])
            other = bskel.parents[main] if bskel.parents[main] >= 0 else (
                bskel.children[main][0] if bskel.children[main] else -1)
            if other >= 0:
                vi = int(np.argmin(((p.pos - bskel.pos(other)) ** 2).sum(axis=1)))
                W[vi, main] = 0.98
                W[vi, other] = 0.02
        idx = np.argsort(-W, axis=1)[:, :limit]
        w = np.take_along_axis(W, idx, axis=1)
        w = w / w.sum(axis=1, keepdims=True)
        w[w < 1e-6] = 0
        idx[w == 0] = idx[:, :1].repeat(limit, axis=1)[w == 0]
        p.out_joints = idx.astype(np.int64)
        p.out_weights = (w / w.sum(axis=1, keepdims=True)).astype(np.float32)
        del p.W


# ---------------------------------------------------------------------- export skeleton
def export_skeleton(bskel, mapping, final_joints, keep_proportions):
    """BG3 joint world matrices with joints moved onto the avatar (orientations kept)."""
    world = bskel.world.copy()
    if not keep_proportions:
        return world
    b_j = bskel.joints()
    delta = {b: final_joints[h] - b_j[b] for h, (_a, b) in mapping.items()}
    seg_child = {}
    for parent, child in SEGMENTS:
        if parent in mapping and child in mapping and mapping[parent][1] not in seg_child:
            seg_child[mapping[parent][1]] = mapping[child][1]
    for i, name in enumerate(bskel.names):
        if name in delta:
            d = delta[name]
        else:
            anc = next((a for a in bskel.ancestors(i) if bskel.names[a] in delta), None)
            if anc is None:
                d = np.zeros(3)
            else:
                aname = bskel.names[anc]
                d = delta[aname]
                child = seg_child.get(aname)
                if child:  # helper/twist bones along a limb segment
                    h0, h1 = b_j[aname], b_j[child]
                    seg = h1 - h0
                    if seg.dot(seg) > 1e-10:
                        t = float(np.clip((b_j[name] - h0).dot(seg) / seg.dot(seg), 0, 1))
                        d = d + (delta[child] - d) * t
        world[i, :3, 3] += d
    return world


def write_model(path, body, bskel, world, parts, scene_ext, model_name, skeleton_name="Dummy_Root"):
    """Write a skinned glb for LSLib: the BG3 skeleton (moved joints) + the given parts.

    LSLib names the GR2 skeleton after the top node of the armature, and the game finds a
    model's skeleton by that name (the ".Dummy_Root.0" end of a visual's Template). LSLib's
    own GR2->glb export drops that node, so it is put back here; without it the skeleton was
    called "Root_M", the game found nothing, and the character turned invisible."""
    w = G.GlbWriter()
    joint_set = set(bskel.nodes)
    keep = set()
    for j in bskel.nodes:
        n = j
        while n >= 0:
            keep.add(n)
            n = body.parents[n]
    keep = sorted(keep)
    new_index = {old: k for k, old in enumerate(keep)}
    orig_world = body.world_matrices()
    new_world = {old: orig_world[old] for old in keep}
    for si, old in enumerate(bskel.nodes):
        new_world[old] = world[si]
    for old in keep:
        src = body.nodes[old]
        node = {"name": body.node_name(old)}
        p = body.parents[old]
        local = np.linalg.inv(new_world[p]) @ new_world[old] if p >= 0 else new_world[old]
        if "matrix" in src or old not in joint_set:
            if "matrix" in src:
                node["matrix"] = [float(x) for x in local.T.ravel()]
            else:
                for key in ("translation", "rotation", "scale"):
                    if key in src:
                        node[key] = src[key]
        else:
            node["translation"] = [float(x) for x in local[:3, 3]]
            for key in ("rotation", "scale"):
                if key in src:
                    node[key] = src[key]
        kids = [new_index[c] for c in src.get("children", []) if c in new_index]
        if kids:
            node["children"] = kids
        w.add_node(node, root=p < 0)
    roots = list(w.json["scenes"][0]["nodes"])
    if skeleton_name and not (len(roots) == 1 and w.json["nodes"][roots[0]].get("name") == skeleton_name):
        top = w.add_node({"name": skeleton_name, "children": roots})
        w.json["scenes"][0]["nodes"] = [top]
    ibm = np.array([np.linalg.inv(world[i]).T.ravel() for i in range(len(bskel.nodes))], np.float32)
    w.json["skins"].append({"joints": [new_index[j] for j in bskel.nodes],
                            "inverseBindMatrices": w.accessor(ibm, "MAT4")})
    for order, p in enumerate(parts):
        morphs = [(m[0], m[1].astype(np.float32), m[2].astype(np.float32)) for m in p.morphs]
        mi = w.add_mesh(p.mesh_name, p.pos.astype(np.float32), normalize(p.nrm).astype(np.float32),
                        p.uv.astype(np.float32), p.out_joints, p.out_weights, p.tris, morphs)
        w.json["meshes"][mi]["extensions"] = {"EXT_lslib_profile": {
            "Rigid": False, "Cloth": False, "MeshProxy": False, "ProxyGeometry": False, "Spring": False,
            "Occluder": False, "ClothPhysics": False, "Cloth01": False, "Cloth02": False, "Cloth04": False,
            "Impostor": False, "ExportOrder": order, "LOD": 0, "LODDistance": 0, "ParentBone": ""}}
        w.add_node({"name": p.mesh_name, "mesh": mi, "skin": 0}, root=True)
    ext = {k: v for k, v in dict(scene_ext).items() if not (isinstance(v, dict) and not v)}
    ext.update({"MetadataVersion": 3, "ModelName": model_name})
    w.json["scenes"][0]["extensions"] = {"EXT_lslib_profile": ext}
    w.json["extensionsUsed"] = ["EXT_lslib_profile"]
    w.write(path)
