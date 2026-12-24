"""Render meshes: type 25 visual -> 27 geometry header -> 115 vertex/index buffers,
plus type 35 skins.

See GhostReconFS/docs/ASSET_FORMATS.md §3.3 and §3.5.  Pure Python + numpy.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

NULL = 0xFFFFFFFF


class MeshError(Exception):
    pass


# ---------------------------------------------------------------------------
# Type 27: geometry header

@dataclass
class Batch:
    first_vertex: int
    vertex_count: int
    first_index: int
    tri_count: int
    first_submesh: int
    submesh_count: int
    flags: int
    material: int  # index into the part's material list (see parse_geometry)
    palette: list = field(default_factory=list)
    x: int = 0  # the raw 'x' byte (1 in every batch that has draw records)


@dataclass
class Geometry:
    key: int
    buffer_key: int
    flags: int
    batches: list
    total_vertices: int
    total_indices: int
    bbox: tuple

    @property
    def skinned(self) -> bool:
        return bool(self.flags & 1)


def parse_geometry(key: int, deps, p: bytes) -> Geometry:
    if not deps:
        raise MeshError("%08X: geometry without buffer key" % key)
    o = 0
    n_batches = p[o]; o += 1
    two, _id = struct.unpack_from("<II", p, o); o += 8
    if two != 2:
        raise MeshError("%08X: geometry tag %d != 2" % (key, two))
    flags = p[o]; o += 2  # flags, unknown byte
    a = struct.unpack_from("<H", p, o)[0]; o += 2
    if a:
        o += 2
    batches = []
    for _ in range(n_batches):
        fv, vc, fi, tc, fs, sc = struct.unpack_from("<6H", p, o); o += 12
        bflags, x = p[o], p[o + 1]; o += 2
        mat = x
        if bflags & 0x80:
            # draw records, then the batch's material index; 'x' is then always 1
            n = p[o]; o += 1
            o += 8 * n
            mat = p[o]; o += 1
        pc = p[o]; o += 1
        pal = list(p[o:o + pc]); o += pc
        batches.append(Batch(fv, vc, fi, tc, fs, sc, bflags, mat, pal, x))
    if o >= len(p) or p[o] != 0x20:
        raise MeshError("%08X: geometry trailer not found" % key)
    o += 1
    tv, ti, _z = struct.unpack_from("<3H", p, o); o += 6
    bbox = struct.unpack_from("<6f", p, o)
    return Geometry(key, deps[0], flags, batches, tv, ti, bbox)


# ---------------------------------------------------------------------------
# Type 115: buffers

@dataclass
class Buffers:
    key: int
    vertex_count: int
    index_count: int
    submeshes: list  # [(vertex_count, index_count)]
    centre: tuple
    radius: float
    skinned: bool
    vertices: np.ndarray  # raw (n, 32) uint8
    indices: np.ndarray  # (index_count,) uint32

    # decoded attributes ------------------------------------------------
    def positions(self) -> np.ndarray:
        v = self.vertices[:, 0:8].copy().view("<i2").astype(np.float64)
        xyz, w = v[:, :3], v[:, 3:4]
        c = np.asarray(self.centre, np.float64)
        return (c + xyz / 32767.0 * (w / 32767.0) * self.radius).astype(np.float32)

    def uv(self, slot: int) -> np.ndarray:
        """UV set 0..2 (slot 2 only on static buffers), D3D convention (v down)."""
        off = 8 + 4 * slot
        return self.vertices[:, off:off + 4].copy().view("<i2").astype(np.float32) / 1024.0

    def colour(self) -> np.ndarray:
        """Static only: RGBA bytes at 0x14, memory order R, G, B, A."""
        return self.vertices[:, 20:24].copy()

    @staticmethod
    def _unpack1010(word):
        out = np.empty((len(word), 3), np.float32)
        for i in range(3):
            v = ((word >> (10 * i)) & 0x3FF).astype(np.int32)
            v = np.where(v >= 512, v - 1024, v)
            out[:, i] = v / 511.0
        return out

    def normals(self) -> np.ndarray:
        return self._unpack1010(self.vertices[:, 24:28].copy().view("<u4")[:, 0])

    def tangents(self) -> np.ndarray:
        return self._unpack1010(self.vertices[:, 28:32].copy().view("<u4")[:, 0])

    def bone_weights(self) -> np.ndarray:
        return self.vertices[:, 16:20].astype(np.float32) / 255.0

    def bone_slots(self) -> np.ndarray:
        return self.vertices[:, 20:24].copy()


TRAILER = 12  # bytes after the index buffer


def parse_buffers(key: int, p: bytes) -> Buffers:
    ver, four, stride = struct.unpack_from("<IIB", p, 0)
    if ver != 3 or stride != 32:
        raise MeshError("%08X: buffer version %d stride %d" % (key, ver, stride))
    vc = struct.unpack_from("<H", p, 0x09)[0]
    ic = struct.unpack_from("<I", p, 0x0B)[0]
    ns = p[0x19]
    x = struct.unpack_from("<I", p, 0x2B)[0]
    cx, cy, cz, r = struct.unpack_from("<4f", p, 0x37)
    subs = []
    for i in range(ns):
        b = 0x4F + 0x80 * i
        subs.append(struct.unpack_from(">HH", p, b + 8))
    # The vertex declaration follows the submesh blocks; only two layouts exist
    # and type 27 flag bit 0 says which (exact), so the caller sets ``skinned``.
    skinned = False
    vb = x + 15 + 6 * ns
    expect = vb + 32 * vc + 2 * ic + TRAILER
    if expect != len(p):
        vb = _scan_vb(p, vc, ic)
        if vb is None:
            raise MeshError("%08X: vertex buffer not found (size %d, expected %d)" % (key, len(p), expect))
    verts = np.frombuffer(p, np.uint8, count=32 * vc, offset=vb).reshape(vc, 32)
    idx = np.frombuffer(p, "<u2", count=ic, offset=vb + 32 * vc).astype(np.uint32)
    return Buffers(key, vc, ic, subs, (cx, cy, cz), r, skinned, verts, idx)


def _scan_vb(p, vc, ic):
    """Fallback for the few buffers with extra data: the IB ends TRAILER bytes
    before the end, so try that first, then scan for a VB start whose IB is in range."""
    vb = len(p) - TRAILER - 2 * ic - 32 * vc
    for cand in [vb] + list(range(0x4F, len(p) - 32 * vc - 2 * ic)):
        if cand < 0:
            continue
        idx = np.frombuffer(p, "<u2", count=ic, offset=cand + 32 * vc)
        if ic and idx.max() < vc:
            return cand
    return None


# ---------------------------------------------------------------------------
# Type 25: visual

@dataclass
class Visual:
    """Dependencies: for each part a type 27 geometry, then its material slots
    (type 30, or 0xFFFFFFFF for an empty slot), then the type 35 skin or
    0xFFFFFFFF.  The payload says how they group: ``pieces`` parts per level
    of detail, ``lods`` levels (0 = none), LOD-major, so part i is LOD
    ``i // pieces``.  All pieces share the skin."""
    key: int
    parts: list  # [(geometry key, [material key or None])]
    skin_key: int | None
    pieces: int = 1
    lods: int = 0
    lod_ranges: list = field(default_factory=list)  # [(a, b)] per LOD, unknown units

    @property
    def geometry_key(self) -> int:
        return self.parts[0][0]

    @property
    def material_keys(self) -> list:
        return self.parts[0][1]

    def lod_of(self, part: int) -> int:
        return part // max(1, self.pieces)


def parse_visual_header(p: bytes):
    """(pieces, lods, lod ranges, material count per part) from a type 25 payload.

    ``u8 ?, u8 ?, u8 flags, u8 ?, u8 0x80 | pieces, u32 0, u8 lods, u8 0,
    f32 (a, b) × lods, u16 material count × (pieces × max(lods, 1)), …``."""
    if len(p) < 11 or not p[4] & 0x80:
        return None
    pieces, lods = p[4] & 0x7F, p[9]
    o = 11
    ranges = [struct.unpack_from("<2f", p, o + 8 * i) for i in range(lods)]
    o += 8 * lods
    n = pieces * max(lods, 1)
    if o + 2 * n > len(p):
        return None
    return pieces, lods, ranges, list(struct.unpack_from("<%dH" % n, p, o))


def parse_visual(big, key: int, deps, p: bytes = b"") -> Visual:
    if not deps:
        raise MeshError("%08X: visual has no dependencies" % key)
    head = parse_visual_header(p) if p else None
    if head is not None:
        pieces, lods, ranges, counts = head
        parts, o = [], 0
        for c in counts:
            if o + 1 + c > len(deps):
                head = None
                break
            parts.append((deps[o], [None if d == NULL else d for d in deps[o + 1:o + 1 + c]]))
            o += 1 + c
        if head is not None:
            tail = deps[o] if o < len(deps) else NULL
            skin = tail if tail != NULL and big.type_of(tail) == 35 else None
            return Visual(key, parts, skin, pieces, lods, ranges)
    # fallback: walk the keys by type
    parts = [(deps[0], [])]
    skin = None
    for d in deps[1:]:
        t = big.type_of(d)
        if t == 30:
            parts[-1][1].append(d)
        elif t == 27:
            parts.append((d, []))
        elif t == 35:
            skin = d
            break
        elif d == NULL:
            parts[-1][1].append(None)
    return Visual(key, parts, skin, len(parts), 0)


# ---------------------------------------------------------------------------
# Type 35: skin

@dataclass
class SkinBone:
    hash: int
    parent: int
    translation: tuple
    rotation: tuple  # x, y, z, w
    bind: tuple  # 16 floats, row-major, translation in row 3
    inverse_bind: tuple
    name: str = ""


def parse_skin(key: int, p: bytes) -> list:
    n = p[1]
    o = 3
    bones = []
    for _ in range(n):
        h, parent = struct.unpack_from("<Ib", p, o)
        t = struct.unpack_from("<3f", p, o + 8)
        q = struct.unpack_from("<4f", p, o + 36)
        bind = struct.unpack_from("<16f", p, o + 68)
        inv = struct.unpack_from("<16f", p, o + 132)
        bones.append(SkinBone(h, parent, t, q, bind, inv))
        o += 196
    for b in bones:
        ln = p[o]
        b.name = p[o + 1:o + ln].split(b"\0")[0].decode("latin-1")
        o += 1 + ln
    return bones


# ---------------------------------------------------------------------------
# Convenience: everything a builder needs for one visual

@dataclass
class MeshData:
    visual: Visual
    geometry: Geometry
    buffers: Buffers
    skin: list | None  # [SkinBone]
    part: int = 0

    def material_for_batch(self, i: int) -> int | None:
        """Material key for batch i, or None for an empty slot.  An index past
        the list (a few batches whose index just counts batches) takes the last."""
        mats = self.visual.parts[self.part][1]
        if not mats:
            return None
        idx = self.geometry.batches[i].material
        return mats[idx] if 0 <= idx < len(mats) else mats[-1]

    def submesh_batches(self) -> np.ndarray:
        """Batch index of each type 115 submesh."""
        out = np.zeros(len(self.buffers.submeshes), np.int32)
        for bi, b in enumerate(self.geometry.batches):
            out[b.first_submesh:b.first_submesh + b.submesh_count] = bi
        return out

    def triangle_batches(self) -> np.ndarray:
        """Batch index for each triangle, from the submesh ranges in type 115."""
        sb = self.submesh_batches()
        counts = np.array([ic // 3 for _vc, ic in self.buffers.submeshes], np.int64)
        return np.repeat(sb, counts)

    def vertex_batches(self) -> np.ndarray:
        sb = self.submesh_batches()
        counts = np.array([vc for vc, _ic in self.buffers.submeshes], np.int64)
        return np.repeat(sb, counts)

    def skin_weights(self):
        """(bone_index[n,4], weight[n,4]) into the skin's bone list, via batch palettes."""
        if not self.skin or not self.buffers.skinned:
            return None
        slots = self.buffers.bone_slots().astype(np.int64)
        w = self.buffers.bone_weights()
        vb = self.vertex_batches()
        bones = np.zeros_like(slots)
        for bi, b in enumerate(self.geometry.batches):
            sel = vb == bi
            if not sel.any():
                continue
            pal = np.asarray(b.palette or [0], np.int64)
            if len(pal) == 1:  # one bone: 3 visuals (18101919, …) hold other data in the weight bytes
                bones[sel], w[sel] = pal[0], (1.0, 0.0, 0.0, 0.0)
                continue
            s = np.clip(slots[sel], 0, len(pal) - 1)
            bones[sel] = pal[s]
        return bones, w


def _load_part(big, vis: Visual, part: int, skin) -> MeshData:
    gkey = vis.parts[part][0]
    gdeps, gp = big.read_split(gkey)
    geo = parse_geometry(gkey, gdeps, gp)
    if big.get(geo.buffer_key) is None:
        raise MeshError("%08X: buffer %08X missing" % (geo.key, geo.buffer_key))
    _bd, bp = big.read_split(geo.buffer_key)
    buf = parse_buffers(geo.buffer_key, bp)
    buf.skinned = geo.skinned
    return MeshData(vis, geo, buf, skin, part)


def _visual_and_skin(big, visual_key):
    vdeps, vp = big.read_split(visual_key)
    vis = parse_visual(big, visual_key, vdeps, vp)
    skin = None
    if vis.skin_key is not None:
        _sd, sp = big.read_split(vis.skin_key)
        skin = parse_skin(vis.skin_key, sp)
    return vis, skin


def load(big, visual_key: int, part: int = 0) -> MeshData:
    vis, skin = _visual_and_skin(big, visual_key)
    return _load_part(big, vis, part, skin)


def load_parts(big, visual_key: int, lods: bool = True) -> list:
    """MeshData for every part of a visual (they share the skin).  With
    ``lods`` False, only the parts of the most detailed level."""
    vis, skin = _visual_and_skin(big, visual_key)
    return [_load_part(big, vis, i, skin) for i in range(len(vis.parts))
            if lods or vis.lod_of(i) == 0]
