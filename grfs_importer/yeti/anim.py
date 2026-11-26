"""Skeletons (type 134) and animation clips (type 50, versions 4, 5 and 6).

See GhostReconFS/docs/ASSET_FORMATS.md §3.5 and §3.6.  Bones are identified by
the CRC-32 of their name everywhere.  Clip headers are little-endian; track
values are big-endian.
"""
from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass, field

import numpy as np


class AnimError(Exception):
    pass


def bone_hash(name: str) -> int:
    return zlib.crc32(name.encode("latin-1")) & 0xFFFFFFFF


# ---------------------------------------------------------------------------
# Type 134 skeleton

@dataclass
class RigBone:
    hash: int
    parent_hash: int | None
    translation: tuple
    rotation: tuple  # x, y, z, w (parent-relative)
    name: str = ""
    parent: int = -1


def parse_skeleton(p: bytes) -> list:
    count, h0, _z = struct.unpack_from("<III", p, 3)
    t = struct.unpack_from("<3f", p, 15)
    q = struct.unpack_from("<4f", p, 27)
    bones = [RigBone(h0, None, t, q)]
    o = 0x2B
    for _ in range(count - 1):
        _u, h, ph = struct.unpack_from("<III", p, o)
        t = struct.unpack_from("<3f", p, o + 12)
        q = struct.unpack_from("<4f", p, o + 24)
        bones.append(RigBone(h, ph, t, q))
        o += 40
    names = _find_names(p, o, count)
    for b, n in zip(bones, names):
        b.name = n
    by_hash = {b.hash: i for i, b in enumerate(bones)}
    for b in bones:
        b.parent = by_hash.get(b.parent_hash, -1) if b.parent_hash is not None else -1
        if not b.name:
            b.name = "bone_%08X" % b.hash
    return bones


def _find_names(p, start, count):
    """The name table (u16 count, u16 byte length, NUL-separated) follows some
    undecoded tables; find it by its count and check the first name's CRC."""
    for o in range(start, len(p) - 4):
        n, ln = struct.unpack_from("<HH", p, o)
        if n != count or o + 4 + ln > len(p):
            continue
        names = p[o + 4:o + 4 + ln].split(b"\0")[:count]
        if len(names) == count:
            return [x.decode("latin-1") for x in names]
    return [""] * count


# ---------------------------------------------------------------------------
# Type 50 clip
#
# Track header: u16 size, u8 channel, u8 format.  ``size`` counts the values
# only.  Formats with their own key times store them first (padded to 4):
#   fmt  times          values                     n
#   0x00 every frame    f32                        frame count
#   0x0A every frame    3 x f32                    frame count
#   0x01 u8 [n]         f32                        size / 4
#   0x02 u16 BE [n]     f32                        size / 4
#   0x07 u8 [n]         3 x f32                    size / 12
#   0x08 u16 BE [n]     3 x f32                    size / 12
#   0x04 -              3 x f32, constant          1
#   0x0F -              f32, constant              1
#   0x0E -              packed quaternion, const.  1 (6 bytes + 2 pad)
#   0x0B clip table     packed quaternion          key count
#   0x0C clip table     f32                        key count
#   0x0D clip table     3 x f32                    key count
#   0x09 in each key    u64 BE key: frame (11 bits), dropped component (2),
#                       3 x 17-bit sign-magnitude values / 65535 / sqrt(2)
#                                                  size / 8   (version 4)
# Values are big-endian.  Channels:
#   0x00-0x02, 0x0F-0x11  translation x, y, z      (scalar)
#   0x03, 0x0E            translation              (vector)
#   0x04-0x06             Euler x, y, z radians, q = Rz * Ry * Rx (scalar)
#   0x07 / 0x08 / 0x09 / 0x0A  quaternion with x / y / z / w dropped
#                         (the other three in x, y, z, w order; dropped = +sqrt(1 - sum))
#   0x0C                  camera field of view, degrees
#   0x0D                  rotation, packed quaternion
#   0x0B                  rotation, 64-bit keys (format 9, version 4)
#
# Versions 4 and 5 use the same records and tracks.  Version 4 has the frame
# rate as an f32 at 0x04 and its records start at 0x13; neither has a
# clip-wide key table.

TRANS_SCALAR = {0x00: 0, 0x01: 1, 0x02: 2, 0x0F: 0, 0x10: 1, 0x11: 2}
TRANS_VECTOR = (0x03, 0x0E)
EULER = {0x04: 0, 0x05: 1, 0x06: 2}
QUAT_DROP = {0x07: 0, 0x08: 1, 0x09: 2, 0x0A: 3}
FOV = 0x0C
ROT_PACKED = 0x0D

_OWN_TIMES = {0x01: ("u1", 4), 0x02: (">u2", 4), 0x07: ("u1", 12), 0x08: (">u2", 12)}
_WIDTH = {0x00: 1, 0x0A: 3, 0x01: 1, 0x02: 1, 0x07: 3, 0x08: 3, 0x04: 3, 0x0F: 1, 0x0C: 1, 0x0D: 3}


@dataclass
class Track:
    channel: int
    format: int
    data: bytes  # values only
    times: np.ndarray | None = None  # own key times (formats 1, 2, 7, 8)


@dataclass
class BoneRecord:
    hash: int
    kind: int  # 2 bone, 1 clip root (hash 0), 9 camera / object
    tracks: list = field(default_factory=list)


def _sample(times, values, at):
    """Linear interpolation of (n,k) values keyed at ``times`` onto ``at``."""
    if len(times) == 1:
        return np.repeat(values[:1], len(at), 0)
    return np.stack([np.interp(at, times, values[:, i]) for i in range(values.shape[1])], 1)


def _quat_from_euler(e):
    """(n,3) radians -> (n,4) xyzw, q = Rz * Ry * Rx."""
    hx, hy, hz = e[:, 0] / 2, e[:, 1] / 2, e[:, 2] / 2
    cx, sx, cy, sy, cz, sz = np.cos(hx), np.sin(hx), np.cos(hy), np.sin(hy), np.cos(hz), np.sin(hz)
    return np.stack([
        sx * cy * cz - cx * sy * sz,
        cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz,
        cx * cy * cz + sx * sy * sz,
    ], 1)


def _quat_from_dropped(v, drop):
    q = np.zeros((len(v), 4))
    q[:, [i for i in range(4) if i != drop]] = v
    q[:, drop] = np.sqrt(np.clip(1.0 - (v * v).sum(1), 0.0, 1.0))
    return q


def _nlerp_resample(times, q, at):
    if len(times) == 1:
        return np.repeat(q[:1], len(at), 0)
    q = q.copy()
    for i in range(1, len(q)):
        if np.dot(q[i], q[i - 1]) < 0:
            q[i] = -q[i]
    out = _sample(times, q, at)
    return out / np.linalg.norm(out, axis=1, keepdims=True)


@dataclass
class Clip:
    key: int
    version: int
    frame_count: int
    records: list
    key_times: np.ndarray  # the clip-wide key table (frame numbers)
    complete: bool = True  # False if the record walk stopped early
    fps: float = 30.0  # stored only in version 4 (always 30.0 there)

    def track_values(self, tr: Track):
        """(times[n], values[n,k]) for one track; None if the format is unknown."""
        fmt = tr.format
        if fmt == 0x09:
            return unpack_keyed64(tr.data)
        k = _WIDTH.get(fmt)
        if k is None:
            return None
        if fmt in (0x00, 0x0A):
            times = np.arange(self.frame_count, dtype=np.float64)
        elif fmt in _OWN_TIMES:
            times = tr.times.astype(np.float64)
        elif fmt in (0x04, 0x0F):
            times = np.zeros(1)
        else:  # 0x0B, 0x0C, 0x0D: clip key table
            times = self.key_times.astype(np.float64) if len(self.key_times) else np.zeros(1)
        n = len(times)
        vals = np.frombuffer(tr.data, ">f4", count=min(k * n, len(tr.data) // 4))
        n = len(vals) // k
        return times[:n], vals[:n * k].reshape(n, k).astype(np.float64)

    def bone_curves(self, rec: BoneRecord):
        """(times, quats[n,4] xyzw or None, locs[n,3] or None) for one record,
        every channel resampled onto the union of its key times.  Missing
        translation components are NaN (keep the rest value)."""
        rot_tracks, loc_tracks, euler = [], {}, {}
        for tr in rec.tracks:
            ch, fmt = tr.channel, tr.format
            if ch == ROT_PACKED and fmt == 0x0E:
                rot_tracks.append((np.zeros(1), unpack_quats(tr.data[:6]).astype(np.float64)))
                continue
            if ch == ROT_PACKED and fmt == 0x0B:
                n = len(self.key_times) or 1
                t = self.key_times.astype(np.float64) if len(self.key_times) else np.zeros(1)
                rot_tracks.append((t, unpack_quats(tr.data[:6 * n]).astype(np.float64)))
                continue
            tv = self.track_values(tr)
            if tv is None or not len(tv[0]):
                continue
            t, v = tv
            if fmt == 0x09:
                rot_tracks.append((t, v))
            elif ch in QUAT_DROP and v.shape[1] == 3:
                rot_tracks.append((t, _quat_from_dropped(v, QUAT_DROP[ch])))
            elif ch in EULER and v.shape[1] == 1:
                euler[EULER[ch]] = (t, v[:, 0])
            elif ch in TRANS_SCALAR and v.shape[1] == 1:
                loc_tracks[TRANS_SCALAR[ch]] = (t, v[:, 0])
            elif ch in TRANS_VECTOR and v.shape[1] == 3:
                for i in range(3):
                    loc_tracks[i] = (t, v[:, i])
        all_t = [t for t, _ in rot_tracks] + [t for t, _ in loc_tracks.values()] + [t for t, _ in euler.values()]
        if not all_t:
            return np.zeros(1, np.float32), None, None
        times = np.unique(np.concatenate(all_t))
        rot = None
        if rot_tracks:
            t, q = rot_tracks[-1]
            rot = _nlerp_resample(t, q, times)
        elif euler:
            e = np.zeros((len(times), 3))
            for i, (t, v) in euler.items():
                e[:, i] = np.interp(times, t, v) if len(t) > 1 else v[0]
            rot = _quat_from_euler(e)
        locs = None
        if loc_tracks:
            locs = np.full((len(times), 3), np.nan)
            for i, (t, v) in loc_tracks.items():
                locs[:, i] = np.interp(times, t, v) if len(t) > 1 else v[0]
        return (times.astype(np.float32),
                None if rot is None else rot.astype(np.float32),
                None if locs is None else locs.astype(np.float32))

    def fov_curve(self, rec: BoneRecord):
        for tr in rec.tracks:
            if tr.channel == FOV:
                tv = self.track_values(tr)
                if tv is not None:
                    return tv[0], tv[1][:, 0]
        return None


# ---------------------------------------------------------------------------
# Root motion (ASSET_FORMATS.md §3.6, "Clip root record")

def _qmul_xyzw(a, b):
    ax, ay, az, aw = a.T
    bx, by, bz, bw = b.T
    return np.stack([
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ], 1)


def _qrot_xyzw(q, v):
    u, w = q[:, :3], q[:, 3:]
    t = 2.0 * np.cross(u, v)
    return v + w * t + np.cross(u, t)


def _resample(times, rot, loc, at):
    times = times.astype(np.float64)
    r = None if rot is None else _nlerp_resample(times, rot.astype(np.float64), at)
    l = None
    if loc is not None:
        l = np.stack([np.interp(at, times, loc[:, i]) if len(times) > 1 else np.full(len(at), loc[0, i])
                      for i in range(3)], 1)
    return r, l


def root_record(clip: Clip):
    """The kind 1 record (root motion), or None."""
    return next((r for r in clip.records if r.kind == 1), None)


def remove_root_motion(clip: Clip, times, rot, loc, rest_rot, rest_loc):
    """Hold a skeleton root (the Hips) in place.

    ``times, rot, loc`` are the root bone's curves from ``bone_curves`` (rot
    xyzw, loc with NaN for components at rest); ``rest_*`` is its rest
    transform.  The kind 1 record is the character's ground trajectory, so
    the bone is moved by ``R0 · R(t)⁻¹``: whatever the trajectory adds after
    the first frame is taken off, and the clip keeps its starting place and
    facing.  Returns (times, rot, loc) on the union of both key times, or
    None if the clip has no animated root record.
    """
    root = root_record(clip)
    if root is None:
        return None
    rt, rrot, rloc = clip.bone_curves(root)
    if rrot is None and rloc is None:
        return None
    at = np.unique(np.concatenate([np.asarray(times, np.float64), rt.astype(np.float64)]))
    hr, hl = _resample(times, rot, loc, at)
    rest_rot = np.asarray(rest_rot, np.float64)
    rest_loc = np.asarray(rest_loc, np.float64)
    if hr is None:
        hr = np.tile(rest_rot, (len(at), 1))
    hl = np.tile(rest_loc, (len(at), 1)) if hl is None else np.where(np.isnan(hl), rest_loc, hl)
    qr, lr = _resample(rt, rrot, rloc, at)
    if qr is None:
        qr = np.tile([0.0, 0.0, 0.0, 1.0], (len(at), 1))
    lr = np.zeros((len(at), 3)) if lr is None else np.nan_to_num(lr)
    inv = qr * np.array([-1.0, -1.0, -1.0, 1.0])
    d = _qmul_xyzw(np.repeat(qr[:1], len(at), 0), inv)
    out_rot = _qmul_xyzw(d, hr)
    out_loc = _qrot_xyzw(d, hl - lr) + lr[0]
    return at.astype(np.float32), out_rot.astype(np.float32), out_loc.astype(np.float32)


def clip_summary(clip: Clip):
    """(bone hashes, cameras, objects) of a clip, for the browser."""
    bones = sorted({r.hash for r in clip.records if r.kind == 2})
    cams = sum(1 for r in clip.records if r.kind == 9 and any(t.channel == FOV for t in r.tracks))
    objs = sum(1 for r in clip.records if r.kind == 9) - cams
    return bones, cams, objs


_INV = 1.0 / 16383.0 / math.sqrt(2.0)


def unpack_quats(data: bytes) -> np.ndarray:
    """Packed 6-byte quaternions (3 BE u16, sign-magnitude, largest dropped) -> (n,4) xyzw."""
    w = np.frombuffer(data, ">u2", count=len(data) // 2).reshape(-1, 3).astype(np.int32)
    top = (w & 0x8000) != 0
    sign = np.where(w & 0x4000, -1.0, 1.0)
    val = sign * (w & 0x3FFF) * _INV
    dropped = np.full(len(w), 3, np.int64)  # w
    for i in range(3):
        dropped = np.where(top[:, i], i, dropped)
    out = np.zeros((len(w), 4), np.float64)
    fill = np.array([[j for j in range(4) if j != d] for d in range(4)])  # (4,3)
    cols = fill[dropped]  # (n,3)
    np.put_along_axis(out, cols, val, 1)
    rest = np.sqrt(np.clip(1.0 - (val * val).sum(1), 0.0, 1.0))
    out[np.arange(len(w)), dropped] = rest
    return out.astype(np.float32)


def unpack_keyed64(data: bytes):
    """Format 9: (frames[n], quats[n,4] xyzw) from 64-bit BE keys."""
    k = np.frombuffer(data, ">u8", count=len(data) // 8).astype(np.uint64)
    frames = (k >> np.uint64(53)).astype(np.float64)
    drop = ((k >> np.uint64(51)) & np.uint64(3)).astype(np.int64)
    raw = np.stack([((k >> np.uint64(34 - 17 * i)) & np.uint64(0x1FFFF)).astype(np.int64) for i in range(3)], 1)
    val = np.where(raw & 0x10000, -1.0, 1.0) * (raw & 0xFFFF) / 65535.0 / math.sqrt(2.0)
    fill = np.array([[j for j in range(4) if j != d] for d in range(4)])
    q = np.zeros((len(k), 4))
    np.put_along_axis(q, fill[drop], val, 1)
    q[np.arange(len(k)), drop] = np.sqrt(np.clip(1.0 - (val * val).sum(1), 0.0, 1.0))
    return frames, q


def parse_clip(key: int, p: bytes) -> Clip:
    ver = p[0]
    if ver not in (4, 5, 6):
        raise AnimError("%08X: clip version %d not supported" % (key, ver))
    n_rec = p[1]
    frames = struct.unpack_from("<H", p, 2)[0]
    fps = 30.0
    o = 0x10
    if ver == 4:
        fps = struct.unpack_from("<f", p, 4)[0] or 30.0
        o = 0x13
    recs = []
    complete = True
    for _ in range(n_rec):
        if o + 6 > len(p):
            complete = False
            break
        h, kind, nt = struct.unpack_from("<IBB", p, o)
        if kind not in (1, 2, 9):
            complete = False
            break
        q = o + 6
        rec = BoneRecord(h, kind)
        bad = False
        for _t in range(nt):
            size, ch, fmt = struct.unpack_from("<HBB", p, q)
            q += 4
            times = None
            if fmt in _OWN_TIMES:
                dt, per = _OWN_TIMES[fmt]
                n = size // per
                tbytes = n * np.dtype(dt).itemsize
                times = np.frombuffer(p, dt, count=n, offset=q) if q + tbytes <= len(p) else None
                q += (tbytes + 3) & ~3
            if times is None and fmt in _OWN_TIMES or q + size > len(p) or ch > 0x11:
                bad = True
                break
            rec.tracks.append(Track(ch, fmt, p[q:q + size], times))
            q += size
        if bad:
            complete = False
            break
        recs.append(rec)
        o = q
    times = np.zeros(0, np.float32)
    if ver != 6:  # no clip-wide key table
        return Clip(key, ver, frames, recs, times, complete, fps)
    # trailer: u32 (0 in short clips, otherwise an unknown value), u32 own key,
    # u16 key count, key times
    tail = o
    if not complete or tail + 8 > len(p) or struct.unpack_from("<I", p, tail + 4)[0] != key:
        complete = False  # the walk did not end on the trailer
        tail = p.rfind(struct.pack("<I", key)) - 4
    if 0 <= tail and tail + 10 <= len(p):
        _unk, own = struct.unpack_from("<II", p, tail)
        if own == key:
            nk = struct.unpack_from("<H", p, tail + 8)[0]
            dt = "<u2" if frames > 255 else "u1"
            size = 2 if frames > 255 else 1
            if tail + 10 + nk * size <= len(p):
                times = np.frombuffer(p, dt, count=nk, offset=tail + 10).astype(np.float32)
    return Clip(key, ver, frames, recs, times, complete, fps)


def load_clip(big, key: int) -> Clip:
    _d, p = big.read_split(key)
    return parse_clip(key, p)


def load_skeleton(big, key: int) -> list:
    _d, p = big.read_split(key)
    return parse_skeleton(p)
