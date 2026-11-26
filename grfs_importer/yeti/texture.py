"""Textures: type 32 descriptor -> type 126 zlib pixel chunks.

See GhostReconFS/docs/ASSET_FORMATS.md §3.2.  All formats are stored linear
(not Xenos-tiled); only format 39 (DXN) has its 16-bit words byte-swapped.

Pure Python + numpy; no bpy.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

import numpy as np

# format code -> (name, bytes per 4x4 block or None, bytes per pixel or None)
FORMATS = {
    8: ("DXT1", 8, None),
    5: ("A8R8G8B8", None, 4),
    12: ("DXT5", 16, None),
    10: ("DXT3", 16, None),
    39: ("DXN", 16, None),
    40: ("CTX1", 8, None),
    4: ("RGBA8?", None, 4),
    15: ("L8?", None, 1),
}


class TextureError(Exception):
    pass


def mip_size(fmt: int, w: int, h: int) -> int:
    info = FORMATS.get(fmt)
    if info is None:
        raise TextureError("unknown texture format %d" % fmt)
    _n, block, bpp = info
    if block:
        return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
    return max(1, w) * max(1, h) * bpp


@dataclass
class Texture:
    key: int
    width: int
    height: int
    mip_count: int
    format: int
    array_flag: int
    flags: int
    chunks: list = field(default_factory=list)  # type 126 keys
    mips: dict = field(default_factory=dict)  # level -> bytes

    @property
    def format_name(self) -> str:
        return FORMATS.get(self.format, ("fmt%d" % self.format,))[0]

    def mip_dims(self, level: int):
        return max(1, self.width >> level), max(1, self.height >> level)


def parse_descriptor(key: int, deps, payload: bytes) -> Texture:
    if len(payload) < 12:
        raise TextureError("%08X: descriptor too short" % key)
    four, w, h, mips, fmt, arr, flags = struct.unpack_from("<IHHBBBB", payload, 0)
    if four != 4:
        raise TextureError("%08X: descriptor tag %d != 4" % (key, four))
    chunks = [d for d in deps if d != 0xFFFFFFFF]
    return Texture(key, w, h, mips, fmt, arr, flags, chunks)


def parse_chunk(payload: bytes):
    """Type 126 -> (format, first_mip, n_mips, pixel bytes).

    Two variants, told apart by the u16 after the format:
      4: u32 2, u16 fmt, u16 4, u32 chain total, u8 first, u8 count, zlib stream
      0: u32 2, u16 fmt, u16 0, u8 first, u8 count, raw mip bytes, u32 trailer
    """
    if len(payload) < 10:
        raise TextureError("pixel chunk too short")
    ver, fmt, mode = struct.unpack_from("<IHH", payload, 0)
    if ver != 2:
        raise TextureError("pixel chunk version %d" % ver)
    if mode == 0:
        return fmt, payload[8], payload[9], payload[10:]
    if mode != 4 or len(payload) < 16:
        raise TextureError("pixel chunk storage mode %d" % mode)
    first, count = payload[12], payload[13]
    try:
        data = zlib.decompressobj().decompress(payload[14:])
    except zlib.error as exc:
        raise TextureError("zlib: %s" % exc) from exc
    return fmt, first, count, data


def load(big, key: int) -> Texture:
    """Read a type 32 descriptor and all of its type 126 chunks."""
    deps, payload = big.read_split(key)
    tex = parse_descriptor(key, deps, payload)
    for ck in tex.chunks:
        if big.get(ck) is None:
            continue
        _d, cp = big.read_split(ck)
        fmt, first, count, data = parse_chunk(cp)
        p = 0
        for lvl in range(first, first + count):
            w, h = tex.mip_dims(lvl)
            n = mip_size(tex.format, w, h)
            if p + n > len(data):
                break
            tex.mips[lvl] = data[p:p + n]
            p += n
    return tex


def top_mip(tex: Texture):
    """(level, width, height, bytes) of the largest mip present."""
    if not tex.mips:
        raise TextureError("%08X: no pixel data" % tex.key)
    lvl = min(tex.mips)
    w, h = tex.mip_dims(lvl)
    return lvl, w, h, tex.mips[lvl]


# ---------------------------------------------------------------------------
# Block decoders (numpy, vectorised over all blocks). Output: uint8 RGBA (h, w, 4),
# row 0 = top of the image.

def _blocks(data: bytes, w: int, h: int, bsize: int):
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    arr = np.frombuffer(data, dtype=np.uint8, count=bw * bh * bsize).reshape(bh * bw, bsize)
    return arr, bw, bh


def _assemble(texels, bw, bh, w, h):
    # texels: (n_blocks, 16, C) row-major within block
    c = texels.shape[-1]
    img = texels.reshape(bh, bw, 4, 4, c).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, c)
    return img[:h, :w]


def _rgb565(v):
    v = v.astype(np.uint32)
    r = (v >> 11) & 31
    g = (v >> 5) & 63
    b = v & 31
    return np.stack([(r * 255 + 15) // 31, (g * 255 + 31) // 63, (b * 255 + 15) // 31], -1).astype(np.int32)


def _color_block(blk, force_four: bool):
    c0 = blk[:, 0].astype(np.uint16) | (blk[:, 1].astype(np.uint16) << 8)
    c1 = blk[:, 2].astype(np.uint16) | (blk[:, 3].astype(np.uint16) << 8)
    idx = (blk[:, 4].astype(np.uint32) | (blk[:, 5].astype(np.uint32) << 8)
           | (blk[:, 6].astype(np.uint32) << 16) | (blk[:, 7].astype(np.uint32) << 24))
    e0, e1 = _rgb565(c0), _rgb565(c1)
    four = (c0 > c1) | force_four
    p2 = np.where(four[:, None], (2 * e0 + e1) // 3, (e0 + e1) // 2)
    p3 = np.where(four[:, None], (e0 + 2 * e1) // 3, 0)
    pal = np.stack([e0, e1, p2, p3], 1)  # (n,4,3)
    alpha = np.full((len(blk), 4), 255, np.int32)
    alpha[:, 3] = np.where(four, 255, 0)
    sel = (idx[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3  # (n,16)
    rgb = np.take_along_axis(pal, sel[:, :, None].astype(np.intp).repeat(3, 2), 1)
    a = np.take_along_axis(alpha, sel.astype(np.intp), 1)
    return np.concatenate([rgb, a[:, :, None]], 2)


def _bc4_block(blk):
    a0 = blk[:, 0].astype(np.int32)
    a1 = blk[:, 1].astype(np.int32)
    bits = np.zeros(len(blk), np.uint64)
    for i in range(6):
        bits |= blk[:, 2 + i].astype(np.uint64) << np.uint64(8 * i)
    sel = ((bits[:, None] >> (np.uint64(3) * np.arange(16, dtype=np.uint64))) & np.uint64(7)).astype(np.intp)
    eight = a0 > a1
    pal = np.zeros((len(blk), 8), np.int32)
    pal[:, 0], pal[:, 1] = a0, a1
    for k in range(2, 8):
        v8 = ((8 - k) * a0 + (k - 1) * a1) // 7
        if k < 6:
            v6 = ((7 - k) * a0 + (k - 1) * a1) // 5
        else:
            v6 = np.full_like(a0, 0 if k == 6 else 255)
        pal[:, k] = np.where(eight, v8, v6)
    return np.take_along_axis(pal, sel, 1)


def decode_dxt1(data, w, h):
    blk, bw, bh = _blocks(data, w, h, 8)
    return _assemble(_color_block(blk, False), bw, bh, w, h).astype(np.uint8)


def decode_dxt5(data, w, h):
    blk, bw, bh = _blocks(data, w, h, 16)
    a = _bc4_block(blk[:, :8])
    rgb = _color_block(blk[:, 8:], True)
    rgb[:, :, 3] = a
    return _assemble(rgb, bw, bh, w, h).astype(np.uint8)


def decode_dxt3(data, w, h):
    blk, bw, bh = _blocks(data, w, h, 16)
    rgb = _color_block(blk[:, 8:], True)
    nib = np.stack([(blk[:, i // 2] >> (4 * (i % 2))) & 15 for i in range(16)], 1)
    rgb[:, :, 3] = nib.astype(np.int32) * 17
    return _assemble(rgb, bw, bh, w, h).astype(np.uint8)


def _normal_from_xy(x, y):
    """x, y in 0..255 -> RGBA with z rebuilt."""
    fx = x.astype(np.float32) / 127.5 - 1.0
    fy = y.astype(np.float32) / 127.5 - 1.0
    z = np.sqrt(np.clip(1.0 - fx * fx - fy * fy, 0.0, 1.0))
    b = np.round((z * 0.5 + 0.5) * 255).astype(np.int32)
    return np.stack([x.astype(np.int32), y.astype(np.int32), b, np.full_like(b, 255)], -1)


def swap16(data: bytes) -> bytes:
    a = np.frombuffer(data, dtype=np.uint8)
    if len(a) & 1:
        a = a[:-1]
    return a.reshape(-1, 2)[:, ::-1].tobytes()


def decode_dxn(data, w, h, swapped=True):
    if swapped:
        data = swap16(data)
    blk, bw, bh = _blocks(data, w, h, 16)
    x = _bc4_block(blk[:, :8])
    y = _bc4_block(blk[:, 8:])
    return _assemble(_normal_from_xy(x, y), bw, bh, w, h).astype(np.uint8)


def decode_ctx1(data, w, h):
    blk, bw, bh = _blocks(data, w, h, 8)
    x0, y0, x1, y1 = (blk[:, i].astype(np.int32) for i in range(4))
    idx = (blk[:, 4].astype(np.uint32) | (blk[:, 5].astype(np.uint32) << 8)
           | (blk[:, 6].astype(np.uint32) << 16) | (blk[:, 7].astype(np.uint32) << 24))
    sel = ((idx[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3).astype(np.intp)
    px = np.stack([x0, x1, (2 * x0 + x1) // 3, (x0 + 2 * x1) // 3], 1)
    py = np.stack([y0, y1, (2 * y0 + y1) // 3, (y0 + 2 * y1) // 3], 1)
    x = np.take_along_axis(px, sel, 1)
    y = np.take_along_axis(py, sel, 1)
    return _assemble(_normal_from_xy(x, y), bw, bh, w, h).astype(np.uint8)


def decode_bgra(data, w, h):
    a = np.frombuffer(data, dtype=np.uint8, count=w * h * 4).reshape(h, w, 4)
    return a[:, :, [2, 1, 0, 3]].copy()


def decode_l8(data, w, h):
    a = np.frombuffer(data, dtype=np.uint8, count=w * h).reshape(h, w)
    out = np.empty((h, w, 4), np.uint8)
    out[:, :, 0] = out[:, :, 1] = out[:, :, 2] = a
    out[:, :, 3] = 255
    return out


DECODERS = {
    8: decode_dxt1,
    12: decode_dxt5,
    10: decode_dxt3,
    39: decode_dxn,
    40: decode_ctx1,
    5: decode_bgra,
    4: decode_bgra,
    15: decode_l8,
}


def to_rgba(tex: Texture, level=None):
    """Decode one mip (default: the largest present) to uint8 RGBA (h, w, 4), top row first."""
    if level is None:
        level, w, h, data = top_mip(tex)
    else:
        w, h = tex.mip_dims(level)
        data = tex.mips[level]
    dec = DECODERS.get(tex.format)
    if dec is None:
        raise TextureError("%08X: no decoder for format %d" % (tex.key, tex.format))
    return dec(data, w, h)


def is_normal_map(tex: Texture) -> bool:
    return tex.format in (39, 40)


# ---------------------------------------------------------------------------
# DDS export (DX10 header) for research / external tools.

_DXGI = {8: 71, 10: 74, 12: 77, 39: 83, 5: 87}  # BC1, BC2, BC3, BC5, B8G8R8A8


def to_dds(tex: Texture) -> bytes:
    """DDS with every contiguous mip from the largest present.  Format 40 is
    written as RGBA8 (decoded), since CTX1 has no DXGI equivalent."""
    first = min(tex.mips)
    levels = []
    lvl = first
    while lvl in tex.mips:
        levels.append(lvl)
        lvl += 1
    w, h = tex.mip_dims(first)
    if tex.format in _DXGI:
        dxgi = _DXGI[tex.format]
        body = b"".join(swap16(tex.mips[l]) if tex.format == 39 else tex.mips[l] for l in levels)
        compressed = tex.format != 5
    else:
        dxgi = 28  # R8G8B8A8_UNORM
        body = b"".join(to_rgba(tex, l).tobytes() for l in levels)
        compressed = False
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000
    if compressed:
        flags |= 0x80000
        pitch = len(tex.mips[first]) if tex.format in _DXGI else w * 4
    else:
        flags |= 0x8
        pitch = w * 4
    hdr = struct.pack("<4sIIIIIII44x", b"DDS ", 124, flags, h, w, pitch, 0, len(levels))
    hdr += struct.pack("<II4sIIIII", 32, 0x4, b"DX10", 0, 0, 0, 0, 0)
    hdr += struct.pack("<IIIII", 0x1000 | (0x400000 if len(levels) > 1 else 0) | 0x8, 0, 0, 0, 0)
    hdr += struct.pack("<IIIII", dxgi, 3, 0, 1, 0)
    return hdr + body
