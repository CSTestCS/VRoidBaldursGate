"""Minimal glTF 2.0 / VRM (.glb) reader and writer built on numpy.

Only what the avatar builder needs: node hierarchy, skins, mesh primitives with
morph targets (sparse accessors included), embedded images, and writing skinned
meshes with morph targets for LSLib.
"""

import base64
import json
import struct

import numpy as np

COMPONENT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
COMPONENT_ID = {np.dtype(v): k for k, v in COMPONENT.items()}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
NORM_DIV = {np.int8: 127.0, np.uint8: 255.0, np.int16: 32767.0, np.uint16: 65535.0}


class GltfError(Exception):
    pass


# ---------------------------------------------------------------- math helpers
def quat_to_mat3(q):
    x, y, z, w = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def mat3_to_quat(m):
    t = m[0, 0] + m[1, 1] + m[2, 2]
    if t > 0:
        s = np.sqrt(t + 1.0) * 2
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s]
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        q = [0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    elif m[1, 1] > m[2, 2]:
        s = np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        q = [(m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    else:
        s = np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        q = [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s]
    q = np.array(q)
    return q / np.linalg.norm(q)


def trs_matrix(t=None, r=None, s=None):
    m = np.eye(4)
    rs = np.eye(3)
    if r is not None:
        rs = quat_to_mat3(r)
    if s is not None:
        rs = rs * np.asarray(s, float)[None, :]
    m[:3, :3] = rs
    if t is not None:
        m[:3, 3] = t
    return m


def node_local(node):
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    return trs_matrix(node.get("translation"), node.get("rotation"), node.get("scale"))


# ---------------------------------------------------------------- reading
class Gltf:
    def __init__(self, path):
        with open(path, "rb") as f:
            data = f.read()
        if data[:4] != b"glTF":
            raise GltfError("Not a .glb / .vrm file: " + str(path))
        off = 12
        self.json, self.bin = None, b""
        while off + 8 <= len(data):
            length, ctype = struct.unpack_from("<I4s", data, off)
            chunk = data[off + 8:off + 8 + length]
            if ctype == b"JSON":
                self.json = json.loads(chunk.decode("utf-8"))
            elif ctype == b"BIN\0":
                self.bin = chunk
            off += 8 + length
        if self.json is None:
            raise GltfError("glb without JSON chunk")
        j = self.json
        self.nodes = j.get("nodes", [])
        self.parents = [-1] * len(self.nodes)
        for i, n in enumerate(self.nodes):
            for c in n.get("children", []):
                self.parents[c] = i
        self._world = None

    # buffers / accessors
    def buffer_view(self, index):
        bv = self.json["bufferViews"][index]
        if bv.get("buffer", 0) != 0:
            raise GltfError("External buffers are not supported")
        start = bv.get("byteOffset", 0)
        return self.bin[start:start + bv["byteLength"]], bv.get("byteStride")

    def _read(self, view_index, offset, ctype, ncomp, count, stride=None):
        dt = np.dtype(COMPONENT[ctype])
        raw, bv_stride = self.buffer_view(view_index)
        stride = stride or bv_stride
        item = dt.itemsize * ncomp
        if stride and stride != item:
            buf = np.frombuffer(raw, np.uint8, count=stride * (count - 1) + item, offset=offset)
            rows = np.lib.stride_tricks.as_strided(buf, shape=(count, item), strides=(stride, 1))
            return rows.copy().view(dt).reshape(count, ncomp)
        return np.frombuffer(raw, dt, count=count * ncomp, offset=offset).reshape(count, ncomp).copy()

    def accessor(self, index, as_float=False):
        acc = self.json["accessors"][index]
        ncomp = NCOMP[acc["type"]]
        count = acc["count"]
        ctype = acc["componentType"]
        if "bufferView" in acc:
            arr = self._read(acc["bufferView"], acc.get("byteOffset", 0), ctype, ncomp, count)
        else:
            arr = np.zeros((count, ncomp), COMPONENT[ctype])
        sp = acc.get("sparse")
        if sp:
            idx = self._read(sp["indices"]["bufferView"], sp["indices"].get("byteOffset", 0),
                             sp["indices"]["componentType"], 1, sp["count"]).ravel().astype(np.int64)
            vals = self._read(sp["values"]["bufferView"], sp["values"].get("byteOffset", 0), ctype, ncomp, sp["count"])
            arr = arr.copy()
            arr[idx] = vals
        if as_float:
            if acc.get("normalized") and arr.dtype.type in NORM_DIV:
                return arr.astype(np.float64) / NORM_DIV[arr.dtype.type]
            return arr.astype(np.float64)
        return arr

    # nodes
    def world_matrices(self):
        if self._world is None:
            n = len(self.nodes)
            world = [None] * n

            def get(i):
                if world[i] is None:
                    p = self.parents[i]
                    local = node_local(self.nodes[i])
                    world[i] = local if p < 0 else get(p) @ local
                return world[i]

            for i in range(n):
                get(i)
            self._world = np.array(world) if n else np.zeros((0, 4, 4))
        return self._world

    def node_name(self, i):
        return self.nodes[i].get("name") or "node%d" % i

    # images
    def image_bytes(self, image_index):
        img = self.json["images"][image_index]
        if "bufferView" in img:
            return self.buffer_view(img["bufferView"])[0]
        uri = img.get("uri", "")
        if uri.startswith("data:"):
            return base64.b64decode(uri.split(",", 1)[1])
        raise GltfError("External image files are not supported (%s)" % uri)

    def morph_names(self, mesh_index):
        mesh = self.json["meshes"][mesh_index]
        names = (mesh.get("extras") or {}).get("targetNames")
        if not names:
            prims = mesh.get("primitives") or [{}]
            names = (prims[0].get("extras") or {}).get("targetNames")
        n = len((mesh.get("primitives") or [{}])[0].get("targets") or [])
        names = list(names or [])
        return [names[k] if k < len(names) else "target_%d" % k for k in range(n)]


# ---------------------------------------------------------------- writing
class GlbWriter:
    def __init__(self):
        self.json = {"asset": {"version": "2.0", "generator": "VRoid Avatar Maker"},
                     "buffers": [{"byteLength": 0}], "bufferViews": [], "accessors": [],
                     "nodes": [], "meshes": [], "skins": [], "scenes": [{"nodes": []}], "scene": 0}
        self.blob = bytearray()

    def _view(self, data, target=None):
        while len(self.blob) % 4:
            self.blob.append(0)
        bv = {"buffer": 0, "byteOffset": len(self.blob), "byteLength": len(data)}
        if target:
            bv["target"] = target
        self.blob += data
        self.json["bufferViews"].append(bv)
        return len(self.json["bufferViews"]) - 1

    def accessor(self, array, kind, target=None, minmax=False, dtype=None):
        a = np.ascontiguousarray(np.asarray(array, dtype=dtype or np.float32))
        if a.ndim == 1:
            a = a.reshape(-1, 1)
        acc = {"bufferView": self._view(a.tobytes(), target), "componentType": COMPONENT_ID[a.dtype],
               "count": int(a.shape[0]), "type": kind}
        if minmax and a.shape[0]:
            acc["min"] = [float(x) for x in a.min(axis=0)]
            acc["max"] = [float(x) for x in a.max(axis=0)]
        self.json["accessors"].append(acc)
        return len(self.json["accessors"]) - 1

    def add_node(self, node, root=False):
        self.json["nodes"].append(node)
        idx = len(self.json["nodes"]) - 1
        if root:
            self.json["scenes"][0]["nodes"].append(idx)
        return idx

    def add_mesh(self, name, pos, nrm, uv, joints, weights, tris, morphs=()):
        """morphs: list of (name, dpos, dnrm)."""
        attrs = {
            "POSITION": self.accessor(pos, "VEC3", 34962, minmax=True),
            "NORMAL": self.accessor(nrm, "VEC3", 34962),
            "TEXCOORD_0": self.accessor(uv, "VEC2", 34962),
            "JOINTS_0": self.accessor(joints, "VEC4", 34962,
                                      dtype=np.uint8 if int(np.max(joints, initial=0)) < 256 else np.uint16),
            "WEIGHTS_0": self.accessor(weights, "VEC4", 34962),
        }
        big = len(pos) > 65535
        prim = {"attributes": attrs, "mode": 4,
                "indices": self.accessor(np.asarray(tris).ravel(), "SCALAR", 34963,
                                         dtype=np.uint32 if big else np.uint16)}
        mesh = {"name": name, "primitives": [prim]}
        if morphs:
            prim["targets"] = [{"POSITION": self.accessor(dp, "VEC3", 34962, minmax=True),
                                "NORMAL": self.accessor(dn, "VEC3", 34962)} for _n, dp, dn in morphs]
            mesh["extras"] = {"targetNames": [n for n, _dp, _dn in morphs]}
            mesh["weights"] = [0.0] * len(morphs)
        self.json["meshes"].append(mesh)
        return len(self.json["meshes"]) - 1

    def write(self, path):
        for key in ("meshes", "skins", "accessors", "bufferViews"):
            if not self.json.get(key):
                self.json.pop(key, None)
        self.json["buffers"][0]["byteLength"] = len(self.blob)
        js = json.dumps(self.json, separators=(",", ":")).encode("utf-8")
        js += b" " * ((4 - len(js) % 4) % 4)
        blob = bytes(self.blob) + b"\0" * ((4 - len(self.blob) % 4) % 4)
        out = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(blob))
        out += struct.pack("<I4s", len(js), b"JSON") + js
        out += struct.pack("<I4s", len(blob), b"BIN\0") + blob
        with open(path, "wb") as f:
            f.write(out)
