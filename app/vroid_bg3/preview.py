"""3D preview of a VRoid avatar for the program window.

A small software renderer (numpy + Pillow, no graphics drivers needed): every
triangle is drawn flat-shaded in its texture colour, back to front. It shows the
avatar exactly as the in-game mod would for a given set of equipped gear slots,
using the same visibility rule (see part_visible and the mod's VRA.PartVisible).
"""

import numpy as np
from PIL import Image, ImageDraw

from . import fitting
from .builder import ALPHA_HINTS, base_color_source, decode_image

HIGHLIGHT = np.array([255.0, 190.0, 0.0])
BACKGROUND = (58, 62, 70)


def part_visible(rule, equipped):
    """Same rule as the in-game mod: Always / Equipped / Empty (per gear slot)."""
    slot = (rule or {}).get("slot", "")
    when = (rule or {}).get("show_when", "Always") if slot else "Always"
    if when in ("Always", "", None):
        return True
    if when == "Never":
        return False
    has = bool(equipped.get(slot))
    return has if when == "Equipped" else not has


def _rot(yaw, pitch):
    cy, sy, cp, sp = np.cos(yaw), np.sin(yaw), np.cos(pitch), np.sin(pitch)
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    return rx @ ry


class AvatarPreview:
    def __init__(self, vrm_path, log=None):
        g, _skel, parts = fitting.load_model(vrm_path)
        js = g.json
        ext = js.get("extensions", {})
        # Show the avatar facing the camera (+Z). VRM 1.0 faces +Z, VRM 0.x faces -Z.
        flip = "VRMC_vrm" not in ext and "VRM" in ext
        mats = js.get("materials", [])
        textures = {}
        self.parts = []  # (name, verts, tris, face colours, double sided)
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for p in parts:
            if not len(p.tris):
                continue
            pos = p.pos.copy()
            if flip:
                pos[:, 0] *= -1
                pos[:, 2] *= -1
            mat = mats[p.material] if 0 <= p.material < len(mats) else {}
            src = base_color_source(js, p.material)
            if src is not None and src not in textures:
                try:
                    textures[src] = decode_image(g.image_bytes(src)).astype(np.float32)
                except Exception as e:  # unreadable texture: plain colour
                    if log:
                        log("Preview: texture %d not readable (%s)" % (src, e))
                    textures[src] = None
            img = textures.get(src)
            factor = np.array((mat.get("pbrMetallicRoughness") or {}).get("baseColorFactor", [1, 1, 1, 1]), np.float32)
            if img is not None:
                h, w = img.shape[:2]
                uv = np.mod(p.uv, 1.0)
                tuv = uv[p.tris]                                   # (t, 3, 2)
                samples = np.concatenate([tuv, tuv.mean(axis=1, keepdims=True)], axis=1)
                x = np.clip((samples[..., 0] * w).astype(int), 0, w - 1)
                y = np.clip((samples[..., 1] * h).astype(int), 0, h - 1)
                col = img[y, x].mean(axis=1) * factor * np.array([1, 1, 1, 1], np.float32)
            else:
                col = np.tile(factor * 255.0, (len(p.tris), 1))
            keep = np.ones(len(p.tris), bool)
            if mat.get("alphaMode", "OPAQUE") != "OPAQUE" or any(k in p.name.lower() for k in ALPHA_HINTS):
                keep = col[:, 3] > 0.35 * 255   # see-through bits of hair cards, lashes, lace
            tris = p.tris[keep]
            if not len(tris):
                continue
            self.parts.append((p.name, pos, tris, col[keep, :3], bool(mat.get("doubleSided", False))))
            lo, hi = np.minimum(lo, pos.min(axis=0)), np.maximum(hi, pos.max(axis=0))
        if not self.parts:
            raise ValueError("The avatar has no visible meshes")
        self.center = (lo + hi) / 2
        self.size = float(max(hi[1] - lo[1], (hi[0] - lo[0]), 0.1))
        self.names = sorted({n for n, *_ in self.parts})
        self.triangles = sum(len(t) for _n, _p, t, _c, _d in self.parts)
        self._last = None

    def render(self, width, height, visible=None, yaw=0.0, pitch=0.0, zoom=1.0, highlight=None, pick=False):
        """An RGB image (or with pick=True an int image of part index + 1, 0 = background)."""
        rot = _rot(yaw, pitch)
        scale = zoom * height * 0.92 / self.size
        polys, depth, colors, ids = [], [], [], []
        light = np.array([0.35, 0.55, 0.75])
        light /= np.linalg.norm(light)
        for k, (name, pos, tris, col, double) in enumerate(self.parts):
            if visible is not None and name not in visible:
                continue
            v = (pos - self.center) @ rot.T
            tv = v[tris]                                            # (t, 3, 3)
            n = np.cross(tv[:, 1] - tv[:, 0], tv[:, 2] - tv[:, 0])
            ln = np.linalg.norm(n, axis=1)
            n = n / np.where(ln > 0, ln, 1)[:, None]
            front = n[:, 2] > 0
            if not double:
                tv, n, c = tv[front], n[front], col[front]
            else:
                n = np.where(front[:, None], n, -n)
                c = col
            if not len(tv):
                continue
            shade = 0.45 + 0.55 * np.clip(n @ light, 0, 1)
            c = c * shade[:, None]
            if highlight is not None and name == highlight:
                c = c * 0.35 + HIGHLIGHT * 0.65
            sx = width / 2 + tv[..., 0] * scale
            sy = height / 2 - tv[..., 1] * scale
            polys.append(np.stack([sx, sy], axis=-1))
            depth.append(tv[..., 2].mean(axis=1))
            colors.append(np.clip(c, 0, 255).astype(np.uint8))
            ids.append(np.full(len(tv), k + 1, np.int32))
        if pick:
            img = Image.new("I", (width, height), 0)
        else:
            img = Image.new("RGB", (width, height), BACKGROUND)
        if not polys:
            return img
        polys = np.concatenate(polys)
        order = np.argsort(np.concatenate(depth), kind="stable")    # far to near
        pts = polys[order].reshape(len(order), 6).tolist()
        draw = ImageDraw.Draw(img)
        if pick:
            fills = np.concatenate(ids)[order].tolist()
            for p, f in zip(pts, fills):
                draw.polygon(p, fill=f)
        else:
            fills = [tuple(c) for c in np.concatenate(colors)[order].tolist()]
            for p, f in zip(pts, fills):
                draw.polygon(p, fill=f, outline=f)
        return img

    def pick(self, width, height, x, y, **view):
        """Name of the part under a pixel, or None."""
        img = self.render(width, height, pick=True, **view)
        if not (0 <= x < width and 0 <= y < height):
            return None
        k = img.getpixel((int(x), int(y)))
        return self.parts[k - 1][0] if k else None
