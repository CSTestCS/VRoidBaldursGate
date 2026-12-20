"""Reading VRM (0.x and 1.0) metadata straight from the .vrm (glb) file."""

import json
import struct

# VRM humanoid bone names (1.0 spelling). VRM 0.x uses the same names except
# thumbs, which are converted below.
HUMAN_BONES = [
    "hips", "spine", "chest", "upperChest", "neck", "head", "leftEye", "rightEye", "jaw",
    "leftShoulder", "leftUpperArm", "leftLowerArm", "leftHand",
    "rightShoulder", "rightUpperArm", "rightLowerArm", "rightHand",
    "leftUpperLeg", "leftLowerLeg", "leftFoot", "leftToes",
    "rightUpperLeg", "rightLowerLeg", "rightFoot", "rightToes",
]
for side in ("left", "right"):
    for finger in ("Thumb", "Index", "Middle", "Ring", "Little"):
        segs = ("Metacarpal", "Proximal", "Distal") if finger == "Thumb" else ("Proximal", "Intermediate", "Distal")
        for seg in segs:
            HUMAN_BONES.append(side + finger + seg)

VRM0_THUMB = {"ThumbProximal": "ThumbMetacarpal", "ThumbIntermediate": "ThumbProximal"}

# VRM 0.x preset names -> VRM 1.0 preset names
VRM0_PRESETS = {
    "a": "aa", "i": "ih", "u": "ou", "e": "ee", "o": "oh",
    "joy": "happy", "angry": "angry", "sorrow": "sad", "fun": "relaxed", "surprised": "surprised",
    "blink": "blink", "blink_l": "blinkLeft", "blink_r": "blinkRight", "neutral": "neutral",
    "lookup": "lookUp", "lookdown": "lookDown", "lookleft": "lookLeft", "lookright": "lookRight",
}

# Fallback shape names used by VRoid Studio models when expressions are missing.
VROID_FALLBACK = {
    "aa": "Fcl_MTH_A", "ih": "Fcl_MTH_I", "ou": "Fcl_MTH_U", "ee": "Fcl_MTH_E", "oh": "Fcl_MTH_O",
    "happy": "Fcl_ALL_Joy", "angry": "Fcl_ALL_Angry", "sad": "Fcl_ALL_Sorrow",
    "relaxed": "Fcl_ALL_Fun", "surprised": "Fcl_ALL_Surprised", "blink": "Fcl_EYE_Close",
}

RUNTIME_EXPRESSIONS = ["aa", "ih", "ou", "ee", "oh", "happy", "angry", "sad", "relaxed", "surprised", "blink"]


def read_glb_json(path):
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"glTF":
            raise ValueError("Not a VRM/glb file: " + path)
        length = struct.unpack("<I", f.read(4))[0]
        ctype = f.read(4)
        if ctype != b"JSON":
            raise ValueError("glb without JSON chunk")
        return json.loads(f.read(length).decode("utf-8"))


def clean_shape_name(name):
    """'Face_Blendshape.Fcl_MTH_A' / 'Face.M_F00_000_00_Fcl_MTH_A' -> 'Fcl_MTH_A'"""
    if not name:
        return name
    name = name.rsplit(".", 1)[-1]
    k = name.find("Fcl_")
    return name[k:] if k > 0 else name


class VrmInfo:
    def __init__(self, path):
        self.path = path
        self.gltf = read_glb_json(path)
        ext = self.gltf.get("extensions", {})
        self.version = 1 if "VRMC_vrm" in ext else (0 if "VRM" in ext else None)
        if self.version is None:
            raise ValueError("This glb has no VRM extension. Export your avatar from VRoid Studio as .vrm")
        self.title = self._title()
        self.human_bones = self._humanoid()          # humanoid name -> node name
        self.expressions = self._expressions()       # preset name -> [(shape name, weight)]

    def node_name(self, index):
        nodes = self.gltf.get("nodes", [])
        return nodes[index].get("name", "node%d" % index) if 0 <= index < len(nodes) else None

    def _title(self):
        ext = self.gltf["extensions"]
        if self.version == 1:
            return ext["VRMC_vrm"].get("meta", {}).get("name") or "Avatar"
        return ext["VRM"].get("meta", {}).get("title") or "Avatar"

    def _humanoid(self):
        ext = self.gltf["extensions"]
        out = {}
        if self.version == 1:
            for name, b in ext["VRMC_vrm"].get("humanoid", {}).get("humanBones", {}).items():
                out[name] = self.node_name(b.get("node", -1))
        else:
            for b in ext["VRM"].get("humanoid", {}).get("humanBones", []):
                name = b.get("bone")
                for old, new in VRM0_THUMB.items():
                    if name and name.endswith(old):
                        name = name[:-len(old)] + new
                out[name] = self.node_name(b.get("node", -1))
        return {k: v for k, v in out.items() if v}

    def _morph_name(self, mesh_index, morph_index):
        meshes = self.gltf.get("meshes", [])
        if not (0 <= mesh_index < len(meshes)):
            return None
        mesh = meshes[mesh_index]
        names = (mesh.get("extras") or {}).get("targetNames")
        if not names:
            prims = mesh.get("primitives", [])
            names = (prims[0].get("extras") or {}).get("targetNames") if prims else None
        if names and 0 <= morph_index < len(names):
            return clean_shape_name(names[morph_index])
        return "morph_%d" % morph_index

    def _expressions(self):
        ext = self.gltf["extensions"]
        result = {}
        if self.version == 1:
            exprs = ext["VRMC_vrm"].get("expressions", {})
            nodes = self.gltf.get("nodes", [])
            for group in ("preset", "custom"):
                for name, e in (exprs.get(group) or {}).items():
                    binds = []
                    for b in e.get("morphTargetBinds", []) or []:
                        node = b.get("node", -1)
                        mesh_index = nodes[node].get("mesh", -1) if 0 <= node < len(nodes) else -1
                        shape = self._morph_name(mesh_index, b.get("index", -1))
                        if shape:
                            binds.append((shape, float(b.get("weight", 1.0))))
                    if binds:
                        result[name] = binds
        else:
            master = ext["VRM"].get("blendShapeMaster", {})
            for g in master.get("blendShapeGroups", []) or []:
                preset = (g.get("presetName") or "").lower()
                name = VRM0_PRESETS.get(preset) or g.get("name") or preset
                binds = []
                for b in g.get("binds", []) or []:
                    shape = self._morph_name(b.get("mesh", -1), b.get("index", -1))
                    w = float(b.get("weight", 100.0))
                    if shape:
                        binds.append((shape, w / 100.0 if w > 1.0 else w))
                if binds:
                    result[name] = binds
        return result

    def runtime_expressions(self, available_shapes):
        """Expression -> list of {Shape, Weight} for the runtime, only with shapes that exist."""
        out = {}
        for name in RUNTIME_EXPRESSIONS:
            binds = [(s, w) for s, w in self.expressions.get(name, []) if s in available_shapes]
            if not binds and VROID_FALLBACK.get(name) in available_shapes:
                binds = [(VROID_FALLBACK[name], 1.0)]
            if binds:
                out[name] = [{"Shape": s, "Weight": round(w, 4)} for s, w in binds]
        return out

    def target_names(self):
        """glTF mesh name -> cleaned morph target names (mesh or first-primitive extras)."""
        out = {}
        for i, mesh in enumerate(self.gltf.get("meshes", [])):
            n = len((mesh.get("primitives") or [{}])[0].get("targets") or [])
            if n:
                out[mesh.get("name", "mesh%d" % i)] = [self._morph_name(i, k) for k in range(n)]
        return out

    def material_names(self):
        return [m.get("name", "material%d" % i) for i, m in enumerate(self.gltf.get("materials", []))]


# Guess the equipment slot a VRoid Studio outfit material belongs to.
SLOT_GUESSES = [
    (("shoe", "boot", "sock", "feet", "foot"), "Boots"),
    (("glove", "hand_acc"), "Gloves"),
    (("hat", "helm", "cap", "hood", "headwear", "ribbon_head"), "Helmet"),
    (("cloak", "cape", "mantle", "coat", "jacket", "outer"), "Cloak"),
    (("tops", "top_", "shirt", "onepiece", "dress", "bottoms", "pants", "skirt", "uniform", "cloth"), "Breast"),
    (("underwear", "inner", "bra", "panties"), "Underwear"),
    (("necklace", "choker", "amulet"), "Amulet"),
]
ALWAYS_PARTS = ("skin", "face", "eye", "hair", "brow", "lash", "mouth", "teeth", "tongue", "body")


def guess_slot(material_name):
    n = material_name.lower()
    for keys, slot in SLOT_GUESSES:
        if any(k in n for k in keys):
            return slot
    return ""
