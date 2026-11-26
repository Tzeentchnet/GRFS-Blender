"""Levels: type 54 manifest -> type 4 worlds -> type 7 object lists -> type 13
objects (matrix, visual, per-instance colours, collision).

See GhostReconFS/docs/ASSET_FORMATS.md §3.4 and §3.7.  Pure Python + numpy.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

NULL = 0xFFFFFFFF


@dataclass
class PlacedObject:
    key: int
    flags: int
    matrix: tuple  # 16 floats; rows = world X, Y, Z axes and translation
    visual: int | None
    colours: int | None  # type 28 key
    collision: int | None  # type 81 key
    skeleton_set: int | None  # type 117 key

    def matrix_rows(self):
        m = self.matrix
        return (m[0:4], m[4:8], m[8:12], m[12:16])


@dataclass
class World:
    key: int
    name: str
    object_keys: list = field(default_factory=list)


@dataclass
class Level:
    key: int
    worlds: list
    manifest_objects: list  # every type 13 key in the manifest
    group_names: dict  # world key -> name

    @property
    def name(self) -> str:
        names = list(dict.fromkeys(self.group_names.values()))
        return ("%08X %s" % (self.key, names[0])) if names else "%08X" % self.key


def parse_object(big, key: int) -> PlacedObject | None:
    try:
        deps, p = big.read_split(key)
    except Exception:
        return None
    if len(p) < 0x4F:
        return None
    flags = struct.unpack_from("<I", p, 4)[0]
    m = struct.unpack_from("<16f", p, 0x0F)
    by = {}
    for d in deps:
        t = big.type_of(d)
        if t is not None and t not in by:
            by[t] = d
    return PlacedObject(key, flags, m, by.get(25), by.get(28), by.get(81), by.get(117))


def parse_colours(p: bytes) -> np.ndarray:
    """Type 28: u16 count, count x RGBA (memory order R, G, B, A)."""
    n = struct.unpack_from("<H", p, 0)[0]
    return np.frombuffer(p, np.uint8, count=4 * n, offset=2).reshape(n, 4)


def load_colours(big, key: int) -> np.ndarray:
    _d, p = big.read_split(key)
    return parse_colours(p)


def parse_world_names(big, key: int) -> dict:
    """Type 95: map world keys to their WRG1 group names (only 12 levels have them)."""
    deps, p = big.read_split(key)
    worlds = [d for d in deps if big.type_of(d) == 4]
    out = {}
    pos = 0
    i = 0
    while True:
        i = p.find(b"WRG1", i)
        if i < 0:
            break
        o = i + 12
        end = p.find(b"\0", o)
        if end < 0:
            break
        name = p[o:end].decode("latin-1", "replace")
        o = end + 1 + 4
        if o + 2 > len(p):
            break
        cnt = struct.unpack_from("<H", p, o)[0]
        for w in worlds[pos:pos + cnt]:
            out[w] = name
        pos += cnt
        i = o
    return out


def load_level(big, key: int) -> Level:
    deps, _p = big.read_split(key)
    names = {}
    worlds = []
    objs = []
    for d in deps:
        t = big.type_of(d)
        if t == 95:
            try:
                names.update(parse_world_names(big, d))
            except Exception:
                pass
        elif t == 4:
            worlds.append(d)
        elif t == 13:
            objs.append(d)
    out = []
    for i, w in enumerate(worlds):
        try:
            wdeps, _wp = big.read_split(w)
        except Exception:
            continue
        lists = [d for d in wdeps if big.type_of(d) == 7]
        okeys = []
        for lk in lists:
            ldeps, _lp = big.read_split(lk)
            okeys.extend(d for d in ldeps if big.type_of(d) == 13)
        out.append(World(w, names.get(w, "World %02d %08X" % (i, w)), okeys))
    return Level(key, out, objs, names)


def list_levels(big) -> list:
    """(key, n_deps) for every type 54 level manifest."""
    out = []
    for e in big.by_type.get(54, []):
        try:
            _s, _size, nd = big.file_header(e)
        except Exception:
            continue
        out.append((e.key, nd))
    return out


# ---------------------------------------------------------------------------
# Collision: type 81 -> 80 hull -> 86 name

@dataclass
class Hull:
    key: int
    name: str
    points: np.ndarray  # (n,3) float32, visual-local space
    triangles: np.ndarray  # (t,3) uint16, counter-clockwise
    surface: np.ndarray  # (t,) uint16 tag; 1..k index the k-entry surface table, 0 = none


def parse_hull(key: int, p: bytes, name: str = "") -> Hull:
    """Type 80 after its dependency: u16 n, n x f32[3] points, u16 t,
    t x (u16 surface, u16 i0, i1, i2), t x f32[3] face normals, then a table of
    16-byte surface entries (one per surface tag) and a fixed 42-byte tail."""
    n = struct.unpack_from("<H", p, 0)[0]
    pts = np.frombuffer(p, "<f4", count=3 * n, offset=2).reshape(n, 3).copy()
    o = 2 + 12 * n
    tris = np.zeros((0, 3), np.uint16)
    surf = np.zeros(0, np.uint16)
    if o + 2 <= len(p):
        t = struct.unpack_from("<H", p, o)[0]
        if o + 2 + 8 * t <= len(p):
            rec = np.frombuffer(p, "<u2", count=4 * t, offset=o + 2).reshape(t, 4)
            if t == 0 or rec[:, 1:].max() < n:
                tris, surf = rec[:, 1:].copy(), rec[:, 0].copy()
    return Hull(key, name, pts, tris, surf)


def load_hulls(big, collision_key: int) -> list:
    deps, _p = big.read_split(collision_key)
    out = []
    for d in deps:
        if big.type_of(d) != 80:
            continue
        hdeps, hp = big.read_split(d)
        name = ""
        if hdeps and big.type_of(hdeps[0]) == 86:
            _nd, np_ = big.read_split(hdeps[0])
            name = np_[8:].split(b"\0")[0].decode("latin-1", "replace")
        out.append(parse_hull(d, hp, name))
    return out
