"""Uncompressed DDS writer (B8G8R8A8 with a full mip chain).

BG3 loads uncompressed DDS textures, so no texture compressor is needed. Input is
an RGBA float or uint8 array (height, width, 4), top row first.
"""

import struct

try:
    import numpy as np
except ImportError:  # Blender always ships numpy
    np = None

DDSD_CAPS, DDSD_HEIGHT, DDSD_WIDTH, DDSD_PITCH = 0x1, 0x2, 0x4, 0x8
DDSD_PIXELFORMAT, DDSD_MIPMAPCOUNT = 0x1000, 0x20000
DDPF_ALPHAPIXELS, DDPF_RGB = 0x1, 0x40
DDSCAPS_COMPLEX, DDSCAPS_TEXTURE, DDSCAPS_MIPMAP = 0x8, 0x1000, 0x400000


def _to_u8(rgba):
    if rgba.dtype != np.uint8:
        rgba = np.clip(rgba * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return rgba


def _downsample(img):
    h, w = img.shape[:2]
    nh, nw = max(1, h // 2), max(1, w // 2)
    f = img.astype(np.float32)
    if h > 1:
        f = (f[0:nh * 2:2] + f[1:nh * 2:2]) * 0.5
    if w > 1:
        f = (f[:, 0:nw * 2:2] + f[:, 1:nw * 2:2]) * 0.5
    return np.clip(f + 0.5, 0, 255).astype(np.uint8)


def resize_pow2(img, max_size=2048):
    """Nearest power-of-two size not above max_size (box-filtered when shrinking)."""
    h, w = img.shape[:2]

    def p2(n):
        p = 1
        while p * 2 <= n:
            p *= 2
        return min(p, max_size)

    th, tw = p2(h), p2(w)
    while img.shape[0] >= th * 2 and img.shape[1] >= tw * 2:
        img = _downsample(img)
    if img.shape[0] != th or img.shape[1] != tw:
        ys = (np.arange(th) * img.shape[0] / th).astype(int)
        xs = (np.arange(tw) * img.shape[1] / tw).astype(int)
        img = img[ys][:, xs]
    return img


def encode(rgba, mipmaps=True):
    img = _to_u8(np.asarray(rgba))
    if img.shape[2] == 3:
        img = np.concatenate([img, np.full(img.shape[:2] + (1,), 255, np.uint8)], axis=2)
    img = resize_pow2(img)
    levels = [img]
    if mipmaps:
        while levels[-1].shape[0] > 1 or levels[-1].shape[1] > 1:
            levels.append(_downsample(levels[-1]))
    h, w = img.shape[:2]
    flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PITCH | DDSD_PIXELFORMAT
    caps = DDSCAPS_TEXTURE
    if len(levels) > 1:
        flags |= DDSD_MIPMAPCOUNT
        caps |= DDSCAPS_COMPLEX | DDSCAPS_MIPMAP
    header = struct.pack(
        "<4sIIIIIII44sIIIIIIIIIIIII",
        b"DDS ", 124, flags, h, w, w * 4, 0, len(levels), b"\0" * 44,
        32, DDPF_RGB | DDPF_ALPHAPIXELS, 0, 32, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000,
        caps, 0, 0, 0, 0)
    out = bytearray(header)
    for lv in levels:
        bgra = lv[..., [2, 1, 0, 3]]
        out += np.ascontiguousarray(bgra).tobytes()
    return bytes(out), w, h, len(levels)


def solid(color, size=4):
    """A small solid-colour texture, e.g. a flat normal map."""
    arr = np.zeros((size, size, 4), np.uint8)
    arr[...] = color
    return encode(arr)


def decode_header(data):
    """(width, height, mip count) of a DDS written by `encode` (used by tests)."""
    _magic, _size, _flags, h, w, _pitch, _depth, mips = struct.unpack_from("<4sIIIIIII", data, 0)
    return w, h, mips
