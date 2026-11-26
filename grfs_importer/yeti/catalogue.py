"""Asset catalogue for the browser: one row per importable asset, with a
human-readable label.  The archive has no file names (§1 of ASSET_FORMATS.md),
so labels are built from keys, cheap header facts and the editor names that
``links`` finds (collision, action-set, loader and rig names).  Cached as JSON;
``last.json`` in the cache folder points at the last scan so that the browser
can be refilled when Blender starts.
"""
from __future__ import annotations

import json
import os
import struct

from . import texture as T
from . import banks as BK
from . import links as LK
from .anim import clip_summary, parse_clip, parse_skeleton

CATEGORIES = (
    ("LEVEL", "Levels", "Type 54 level manifests"),
    ("CHARACTER", "Characters", "Skinned visuals with a human rig (80+ bones)"),
    ("SKINNED", "Rigged props", "Skinned visuals that are not characters (doors, vehicles…)"),
    ("WEAPON", "Weapon parts", "Visuals in the weapon banks: weapons, their inner parts and the shared "
                               "attachments (sights, underbarrels, bipods)"),
    ("STATIC", "Static meshes", "Type 25 visuals without a skin"),
    ("TEXTURE", "Textures", "Type 32 texture descriptors"),
    ("ANIM", "Animations", "Type 50 clips, with their type 48 bank"),
    ("SKELETON", "Skeletons", "Type 134 rigs (the two shared human rigs and their copies)"),
)

CACHE_VERSION = 9
LAST = "last.json"


def _read_head(big, e, n):
    start, size, nd = big.file_header(e)
    data = big.read_global(start, min(size, 4 * nd + n))
    deps = list(struct.unpack_from("<%dI" % nd, data, 0)) if nd else []
    return deps, data[4 * nd:], size - 4 * nd


def clip_banks(big) -> dict:
    """Clip key -> the first type 48 bank that lists it (ASSET_FORMATS.md §3.6)."""
    out: dict = {}
    for e in big.by_type.get(48, []):
        try:
            deps, _p = big.read_split(e)
        except Exception:
            continue
        for d in deps:
            t = big.type_of(d)
            if t == 50:
                out.setdefault(d, e.key)
            elif t == 49:
                try:
                    sub, _q = big.read_split(d)
                except Exception:
                    continue
                for c in sub:
                    if big.type_of(c) == 50:
                        out.setdefault(c, e.key)
    return out


def _weapon_label(part, bank_name: str) -> str:
    """What a weapon-bank visual is, from the weapon table (ASSET_FORMATS.md §3.10)."""
    where = "%s %d:%d" % (bank_name or "bank", part.bank, part.element)
    users = sorted(u for u in part.used_by if u != part.weapon)
    if part.weapon is not None:
        role = "weapon %d" % part.weapon
        if users:
            role += ", also loaded by %d other weapon%s" % (len(users), "" if len(users) == 1 else "s")
        return "%s  %s" % (where, role)
    if not users:
        return where
    whose = "weapon %d" % users[0] if len(users) == 1 else "%d weapons" % len(users)
    role = {"inner parts": "inner parts of", "nuts and bolts": "nuts and bolts of"}.get(part.role, "part of")
    return "%s  %s %s" % (where, role, whose)


def weapon_rows(big, vis_names: dict, vis_info: dict) -> list:
    """WEAPON rows: every visual in a weapon bank, weapons first (by weapon
    row), then the parts by bank and element.  Loader-group names
    (``Loader_all_InnerParts``) are left out: they name a group, not the part."""
    try:
        parts = BK.weapon_parts(big)
        banks = BK.bank_index(big)
        names = BK.bank_names(big)
        wanted = BK.weapon_banks(big)
    except Exception as exc:  # the weapon table or loaders did not parse
        print("GRFS: no weapon parts: %s" % exc)
        return []
    found: dict = {}
    for b in sorted(wanted):
        for el, rec in sorted(banks.get(b, {}).items()):
            vis = BK._visual_of(big, rec.obj)
            if vis is None or vis in found:
                continue
            found[vis] = parts.get(vis) or BK.WeaponPart(vis, b, el, role="unlinked")
    out = []
    for vis, part in found.items():
        name = vis_names.get(vis, "")
        if name.startswith("Loader"):
            name = ""
        label = "%08X  %s%s" % (vis, _weapon_label(part, names.get(part.bank, "")), "  " + name if name else "")
        if vis in vis_info:
            label += "  (%s)" % vis_info[vis]
        order = (0, part.weapon) if part.weapon is not None else (1, part.bank * 65536 + part.element)
        out.append((order, ["WEAPON", vis, label, len(part.used_by) + (part.weapon is not None)]))
    out.sort(key=lambda x: x[0])
    return [r for _o, r in out]


def build(big, progress=None) -> dict:
    """{"rows": [[category, key, label, sort_value, ...]], "bone_sets": [...]}.

    Animation rows carry a fifth value: an index into ``bone_sets`` (the
    sorted bone hashes of the clip), or -1 for clips without bone records."""
    rows = []
    meta: dict = {"rows": rows}
    steps = [54, 25, 32, 50, 134]
    total = sum(len(big.by_type.get(t, [])) for t in steps)
    done = 0

    def tick():
        nonlocal done
        done += 1
        if progress and done % 500 == 0:
            progress(0.3 + 0.7 * done / max(1, total))

    vis_names = LK.visual_names(big, (lambda f: progress(0.3 * f)) if progress else None)
    tex_name: dict = {}  # texture key -> name of the first named visual that uses it

    # levels: name from the first type 95 world-group name, if any
    from .level import parse_world_names
    for e in big.by_type.get(54, []):
        tick()
        try:
            deps, _p, _s = _read_head(big, e, 0)
        except Exception:
            continue
        n_obj = sum(1 for d in deps if big.type_of(d) == 13)
        n_world = sum(1 for d in deps if big.type_of(d) == 4)
        name = ""
        for d in deps:
            if big.type_of(d) == 95:
                try:
                    names = parse_world_names(big, d)
                except Exception:
                    names = {}
                if names:
                    name = next(iter(names.values()))
                    break
        label = "%08X%s  (%d worlds, %d objects)" % (e.key, "  " + name if name else "", n_world, n_obj)
        rows.append(["LEVEL", e.key, label, n_obj])

    vis_info: dict = {}  # visual key -> "(bones, root, materials)" text, for the weapon rows
    for e in big.by_type.get(25, []):
        tick()
        try:
            deps, _p, _s = _read_head(big, e, 0)
        except Exception:
            continue
        skin = next((d for d in deps if big.type_of(d) == 35), None)
        mats = [d for d in deps if big.type_of(d) == 30]
        n_mat = len(set(mats))
        name = vis_names.get(e.key, "")
        if name:
            for m in mats:
                try:
                    for t in LK.deps_of(big, m):
                        if t != LK.NULL and big.type_of(t) in (32, 255):
                            tex_name.setdefault(t, name)
                except Exception:
                    pass
        named = "%08X  %s" % (e.key, name) if name else "%08X" % e.key
        if skin is None:
            vis_info[e.key] = "%d mat" % n_mat
            rows.append(["STATIC", e.key, "%s  (%d mat)" % (named, n_mat), n_mat])
            continue
        try:
            _sd, sp, _ss = _read_head(big, skin, 3)
            n_bones = sp[1]
            # first bone name is after the 196-byte records
            start, size, nd = big.file_header(skin)
            full = big.read_global(start + 4 * nd, size - 4 * nd)
            o = 3 + 196 * n_bones
            root = full[o + 1:o + full[o]].split(b"\0")[0].decode("latin-1")
        except Exception:
            n_bones, root = 0, "?"
        cat = "CHARACTER" if n_bones >= 80 else "SKINNED"
        vis_info[e.key] = "%d bones, root %s, %d mat" % (n_bones, root, n_mat)
        rows.append([cat, e.key, "%s  (%d bones, root %s, %d mat)" % (named, n_bones, root, n_mat), n_bones])

    rows.extend(weapon_rows(big, vis_names, vis_info))

    # normal maps are listed through their type 255 entry: give the texture its name
    for k, nm in list(tex_name.items()):
        if big.type_of(k) == 255:
            try:
                for t in LK.deps_of(big, k):
                    if t != LK.NULL and big.type_of(t) == 32:
                        tex_name.setdefault(t, nm)
            except Exception:
                pass
    for e in big.by_type.get(32, []):
        tick()
        try:
            _d, p, _s = _read_head(big, e, 12)
            _four, w, h, mips, fmt = struct.unpack_from("<IHHBB", p, 0)
        except Exception:
            continue
        fname = T.FORMATS.get(fmt, ("fmt%d" % fmt,))[0]
        used = "  (%s)" % tex_name[e.key] if e.key in tex_name else ""
        rows.append(["TEXTURE", e.key, "%08X  %d×%d %s%s" % (e.key, w, h, fname, used), w * h])

    # clips: bank (type 48, directly or through type 49), bones, cameras
    bank_of = clip_banks(big)
    set_index: dict = {}
    for e in big.by_type.get(50, []):
        tick()
        try:
            _d, p = big.read_split(e)
            clip = parse_clip(e.key, p)
        except Exception:
            continue
        bones, cams, objs = clip_summary(clip)
        parts = ["%d frames" % clip.frame_count]
        if bones:
            parts.append("%d bones" % len(bones))
        if cams:
            parts.append("%d cameras" % cams)
        if objs:
            parts.append("%d objects" % objs)
        label = "%08X  %s" % (e.key, ", ".join(parts))
        if e.key in bank_of:
            label += "  bank %08X" % bank_of[e.key]
        bone_set = set_index.setdefault(tuple(bones), len(set_index)) if bones else -1
        rows.append(["ANIM", e.key, label, clip.frame_count, bone_set])
    meta["bone_sets"] = [list(b) for b in set_index]

    for e in big.by_type.get(134, []):
        tick()
        rname = ""
        try:
            _d, p = big.read_split(e)
            rname = LK.rig_name(p)
            rig = parse_skeleton(p)
            n, root = len(rig), rig[0].name
        except Exception:
            n, root = 0, "?"
        named = "%08X  %s" % (e.key, rname) if rname else "%08X" % e.key
        rows.append(["SKELETON", e.key, "%s  rig, %d bones, root %s" % (named, n, root), n])
    return meta


def cache_path(cache_dir: str, big) -> str:
    return os.path.join(cache_dir, "catalogue_%s_%d.json" % (big.build, len(big.entries)))


def _read(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc["catalogue"] if doc.get("version") == CACHE_VERSION else None


def load_or_build(big, cache_dir: str, progress=None, rebuild=False) -> dict:
    """The catalogue (see ``build``), from the cache when it is current.
    Records it as the last scan (see ``load_last``)."""
    path = cache_path(cache_dir, big)
    cat = None if rebuild or not os.path.exists(path) else _read(path)
    if cat is None:
        cat = build(big, progress)
        os.makedirs(cache_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"version": CACHE_VERSION, "catalogue": cat}, fh)
    try:
        with open(os.path.join(cache_dir, LAST), "w", encoding="utf-8") as fh:
            json.dump({"catalogue": os.path.basename(path), "build": big.build}, fh)
    except OSError:
        pass
    return cat


def load_last(cache_dir: str):
    """The catalogue of the last scan, read without opening the archive, or None."""
    try:
        with open(os.path.join(cache_dir, LAST), "r", encoding="utf-8") as fh:
            last = json.load(fh)
    except (OSError, ValueError):
        return None
    cat = _read(os.path.join(cache_dir, os.path.basename(last.get("catalogue", ""))))
    return cat
