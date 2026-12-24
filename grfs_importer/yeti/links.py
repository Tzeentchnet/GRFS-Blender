"""Links that run against the dependency direction: which placed objects
(type 13) use a visual, the names that can be found for a visual, and the
clips that belong to a character.

The archive has no file names (ASSET_FORMATS.md §1), but some entries carry
editor strings that name what uses them:

- type 86 collision names (``c_PRO-GLO-DeskC_CN``), reached from a type 13
  object through its type 81 collision and type 80 hulls; the object's type 25
  visual takes the name (9,689 of 13,324 visuals, none ambiguous);
- type 19 action-set names (``Kozak``) and type 87 loader names
  (``Loader-for-All-Ghosts``) of sets that list a type 13 object using the
  visual;
- type 134 rig names after ``EditorSectionStartHere`` (``vh-BTR90-GRFS``).

A character's clips come from the type 111 animation sets its type 13 objects
depend on (111 → 111 …, 111 → 48 bank → 50 clip, 48 → 49 → 50), and from the
type 19 action sets that list those objects.

Pure Python; reads only dependency lists and a few short payloads.
"""
from __future__ import annotations

import re
import struct

NULL = 0xFFFFFFFF

_SET_NAME = re.compile(rb"CHNKacte.{10}([ -~]{2,})\x00", re.S)
_LOADER_NAME = re.compile(rb"\xfe([A-Za-z][ -~]{2,})\x00")
_RIG_NAME = re.compile(rb"EditorSectionStartHere\x00[^ -~]{0,16}([A-Za-z][ -~]{2,})\x00")


def deps_of(big, key_or_entry) -> list:
    """Dependency keys only, without reading the payload."""
    e = key_or_entry if not isinstance(key_or_entry, int) else big.get(key_or_entry)
    if e is None:
        return []
    start, _size, nd = big.file_header(e)
    if not nd:
        return []
    return list(struct.unpack_from("<%dI" % nd, big.read_global(start, 4 * nd), 0))


def _memo(big, name, build):
    cache = big.__dict__.setdefault("_grfs_links", {})
    if name not in cache:
        cache[name] = build()
    return cache[name]


def object_index(big) -> dict:
    """{type 13 key: deps} for every type 13 object with a type 25 visual, and
    {visual key: [type 13 keys]} (about 2 s, once per archive)."""
    def build():
        deps_by_obj, users = {}, {}
        for e in big.by_type.get(13, []):
            try:
                d = deps_of(big, e)
            except Exception:
                continue
            vis = next((k for k in d if k != NULL and big.type_of(k) == 25), None)
            if vis is None:
                continue
            deps_by_obj[e.key] = d
            users.setdefault(vis, []).append(e.key)
        return deps_by_obj, users
    return _memo(big, "objects", build)


def geometry_users(big) -> dict:
    """{type 27 geometry or type 115 buffer key: visual key}, over every part
    and level of detail.  A shared geometry goes to a visual that has it as
    its first part, if there is one."""
    def build():
        first, rest = {}, {}
        for e in big.by_type.get(25, []):
            try:
                geos = [k for k in deps_of(big, e) if k != NULL and big.type_of(k) == 27]
            except Exception:
                continue
            for i, g in enumerate(geos):
                (rest if i else first).setdefault(g, e.key)
        users = {**rest, **first}
        for g, vis in list(users.items()):
            try:
                buf = deps_of(big, g)
            except Exception:
                continue
            if buf:
                users.setdefault(buf[0], vis)
        return users
    return _memo(big, "geometry", build)


def _set_index(big) -> dict:
    """{type 13 key: [(set type, set key)]} for type 19 action sets and type 87 loaders."""
    def build():
        out = {}
        for t in (19, 87):
            for e in big.by_type.get(t, []):
                try:
                    d = deps_of(big, e)
                except Exception:
                    continue
                for k in d:
                    if k != NULL and big.type_of(k) == 13:
                        out.setdefault(k, []).append((t, e.key))
        return out
    return _memo(big, "sets", build)


def set_name(big, key: int) -> str:
    try:
        _d, p = big.read_split(key)
    except Exception:
        return ""
    m = (_SET_NAME if big.type_of(key) == 19 else _LOADER_NAME).search(p)
    if not m:
        return ""
    # loaders: 'oLoader-for-All-Ghosts', 'vRU_Soundbank' (editor prefixes o, v)
    return re.sub(r"^[ov](?=[A-Z])", "", m.group(1).decode("latin-1"))


def rig_name(payload: bytes) -> str:
    m = _RIG_NAME.search(payload)
    return m.group(1).decode("latin-1") if m else ""


def clean_collision_name(name: str) -> str:
    """``c_PRO-GLO-DeskC_CN`` -> ``PRO-GLO-DeskC``."""
    if name.startswith("c_"):
        name = name[2:]
    return re.sub(r"_(RT|CN|sb\d*|RT_sb\d*)$", "", name)


def collision_names(big) -> dict:
    """{type 81 key: first type 86 hull name}."""
    names86 = {}
    for e in big.by_type.get(86, []):
        try:
            _d, p = big.read_split(e)
            names86[e.key] = p[8:].split(b"\0")[0].decode("latin-1")
        except Exception:
            pass
    out = {}
    for e in big.by_type.get(81, []):
        try:
            d = deps_of(big, e)
        except Exception:
            continue
        for k in d:
            if k == NULL or big.type_of(k) != 80:
                continue
            hd = deps_of(big, k)
            if hd and hd[0] in names86:
                out[e.key] = names86[hd[0]]
                break
    return out


def visual_names(big, progress=None) -> dict:
    """{visual key: name} from collision names, else action-set or loader names."""
    deps_by_obj, users = object_index(big)
    coll = collision_names(big)
    sets = _set_index(big)
    set_names: dict = {}
    out = {}
    for n, (vis, objs) in enumerate(users.items()):
        if progress and n % 500 == 0:
            progress(n / max(1, len(users)))
        name = ""
        for o in objs:
            c = next((k for k in deps_by_obj[o] if k != NULL and big.type_of(k) == 81), None)
            if c in coll:
                name = clean_collision_name(coll[c])
                break
        if not name:
            found = []
            for o in objs:
                for t, s in sets.get(o, ()):
                    if s not in set_names:
                        set_names[s] = set_name(big, s)
                    if set_names[s]:
                        found.append((0 if t == 19 else 1, set_names[s]))
            if found:
                name = min(found)[1]
        if name:
            out[vis] = name
    return out


def _bank_clips(big, bank: int, out: list):
    for k in deps_of(big, bank):
        t = big.type_of(k) if k != NULL else None
        if t == 50:
            out.append(k)
        elif t == 49:
            out.extend(c for c in deps_of(big, k) if c != NULL and big.type_of(c) == 50)


def character_clips(big, visual_key: int) -> list:
    """Clip keys for a visual, in bank order, without repeats."""
    deps_by_obj, users = object_index(big)
    sets = _set_index(big)
    clips: list = []
    seen111 = set()

    def walk111(k):
        if k in seen111:
            return
        seen111.add(k)
        for d in deps_of(big, k):
            t = big.type_of(d) if d != NULL else None
            if t == 111:
                walk111(d)
            elif t == 48:
                _bank_clips(big, d, clips)
            elif t == 50:
                clips.append(d)

    for o in users.get(visual_key, []):
        for d in deps_by_obj[o]:
            if d != NULL and big.type_of(d) == 111:
                walk111(d)
        for t, s in sets.get(o, ()):
            if t == 19:
                clips.extend(c for c in deps_of(big, s) if c != NULL and big.type_of(c) == 50)
    return list(dict.fromkeys(clips))
