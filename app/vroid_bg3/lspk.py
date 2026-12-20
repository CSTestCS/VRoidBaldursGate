"""Pure-Python writer for Baldur's Gate 3 .pak archives (LSPK version 18).

This mirrors LSLib's PackageWriter_V15<LSPKHeader16, FileEntry18> so that mod
packages can be produced without any external tool.  File payloads are stored
uncompressed (which the game accepts); the file list is LZ4-block encoded as the
format requires, using a literal-only LZ4 encoder that needs no native library.

Layout:
    "LSPK" | Header16 | file data (each padded to 64 bytes) | file list
    Header16: u32 Version, u64 FileListOffset, u32 FileListSize, u8 Flags,
              u8 Priority, u8[16] MD5, u16 NumParts            (36 bytes)
    File list: u32 NumFiles, u32 CompressedSize, LZ4 block of FileEntry18[]
    FileEntry18: char[256] Name, u32 Offset lo, u16 Offset hi, u8 Part,
                 u8 Flags, u32 SizeOnDisk, u32 UncompressedSize  (272 bytes)
"""

import hashlib
import os
import struct

SIGNATURE = b"LSPK"
VERSION = 18
HEADER_FMT = "<IQIBB16sH"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 36
ENTRY_FMT = "<256sIHBBII"
ENTRY_SIZE = struct.calcsize(ENTRY_FMT)  # 272
PADDING = 0x40


def lz4_block_literals(data: bytes) -> bytes:
    """Encode `data` as a valid LZ4 block made of a single literal-only sequence."""
    n = len(data)
    out = bytearray()
    if n < 15:
        out.append(n << 4)
    else:
        out.append(0xF0)
        rest = n - 15
        while rest >= 255:
            out.append(255)
            rest -= 255
        out.append(rest)
    out += data
    return bytes(out)


def lz4_block_decode(src: bytes, size: int) -> bytes:
    """Minimal LZ4 block decoder (used by tests and for reading back packages)."""
    dst = bytearray()
    i = 0
    while i < len(src):
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]
        i += lit
        if i >= len(src):
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        ml = token & 15
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(dst) - off
        for k in range(ml):
            dst.append(dst[start + k])
    if len(dst) != size:
        raise ValueError("LZ4 size mismatch")
    return bytes(dst)


def write_package(pak_path, files, priority=0):
    """Write a package.

    files: list of (archive_path, bytes) tuples; archive paths use '/'.
    """
    entries = []
    md5 = hashlib.md5()
    with open(pak_path, "wb") as f:
        f.write(SIGNATURE)
        f.write(b"\0" * HEADER_SIZE)  # placeholder, rewritten at the end
        for name, data in files:
            name = name.replace("\\", "/")
            encoded = name.encode("utf-8")
            if len(encoded) >= 256:
                raise ValueError("Path too long for package: " + name)
            offset = f.tell()
            f.write(data)
            md5.update(data)
            # Pad relative to the end of the header (LSLib V16+ behaviour)
            align_to = f.tell() - HEADER_SIZE - 4
            pad = (PADDING - align_to % PADDING) % PADDING
            f.write(b"\xAD" * pad)
            entries.append((encoded, offset, len(data)))

        file_list = bytearray()
        for encoded, offset, size in entries:
            file_list += struct.pack(
                ENTRY_FMT, encoded, offset & 0xFFFFFFFF, (offset >> 32) & 0xFFFF,
                0, 0, size, 0)  # flags 0 = uncompressed; UncompressedSize 0 when stored
        compressed = lz4_block_literals(bytes(file_list))
        list_offset = f.tell()
        f.write(struct.pack("<II", len(entries), len(compressed)))
        f.write(compressed)
        list_size = f.tell() - list_offset

        digest = bytes((b + 1) & 0xFF for b in md5.digest())
        f.seek(4)
        f.write(struct.pack(HEADER_FMT, VERSION, list_offset, list_size, 0, priority, digest, 1))


def read_package(pak_path):
    """Return {name: bytes} for an uncompressed (or stored) v18 package."""
    with open(pak_path, "rb") as f:
        blob = f.read()
    if blob[:4] != SIGNATURE:
        raise ValueError("Not an LSPK file")
    version, list_offset, list_size, _flags, _prio, _md5, _parts = struct.unpack_from(HEADER_FMT, blob, 4)
    if version != VERSION:
        raise ValueError("Unsupported package version %d" % version)
    count, csize = struct.unpack_from("<II", blob, list_offset)
    raw = lz4_block_decode(blob[list_offset + 8:list_offset + 8 + csize], count * ENTRY_SIZE)
    out = {}
    for k in range(count):
        name, lo, hi, _part, flags, on_disk, _unc = struct.unpack_from(ENTRY_FMT, raw, k * ENTRY_SIZE)
        if flags & 0x0F:
            raise ValueError("Compressed entries are not supported by this reader")
        off = lo | (hi << 32)
        out[name.split(b"\0", 1)[0].decode("utf-8")] = blob[off:off + on_disk]
    return out


def collect_folder(root):
    """Collect every file below `root` as (relative_path, bytes)."""
    result = []
    for base, _dirs, names in os.walk(root):
        for n in sorted(names):
            full = os.path.join(base, n)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as fh:
                result.append((rel, fh.read()))
    result.sort(key=lambda x: x[0])
    return result
