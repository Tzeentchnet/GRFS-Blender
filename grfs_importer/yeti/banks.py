"""Banks, data tables and weapons (ASSET_FORMATS.md §3.10).

Game data tables name objects by a bank ID and an element ID, not by key.
Each type 87 loader is one bank: its records give the element IDs of the
type 13 objects it lists, and links to other (bank, element) pairs that load
with them.  The type 129 weapon table gives each weapon's (bank, element).

Pure Python; reads only loaders, one config file and one table.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

NULL = 0xFFFFFFFF


@dataclass
class Record:
    element: int
    obj: int | None          # type 13 key; None for a named group
    name: str = ""           # named groups only
    links: list = field(default_factory=list)  # [(bank, element)]


def parse_loader(deps: list, p: bytes):
    """(bank ID, {element ID: Record}, [named groups]) of one type 87 payload."""
    bank, count = p[0], p[1]
    o, di = 2, 0
    recs: dict = {}
    groups: list = []
    for _ in range(count):
        eid = struct.unpack_from("<H", p, o)[0]
        o += 2
        name = ""
        named = eid >> 8 == 0xFE
        if named:
            end = p.index(b"\0", o)
            name = p[o:end].decode("latin-1")
            o = end + 1
        n = struct.unpack_from("<H", p, o)[0]
        o += 2
        links = [(p[o + 2 * i], p[o + 2 * i + 1]) for i in range(n)]
        o += 2 * n
        if named:
            groups.append(Record(eid, None, name, links))
        else:
            recs[eid] = Record(eid, deps[di], "", links)
            di += 1
    if di != len(deps):
        raise ValueError("loader uses %d of %d dependencies" % (di, len(deps)))
    return bank, recs, groups


def _memo(big, name, build):
    cache = big.__dict__.setdefault("_grfs_banks", {})
    if name not in cache:
        cache[name] = build()
    return cache[name]


def bank_index(big) -> dict:
    """{bank ID: {element ID: Record}} over every type 87 loader."""
    def build():
        out: dict = {}
        for e in big.by_type.get(87, []):
            try:
                deps, p = big.read_split(e)
                bank, recs, _groups = parse_loader(deps, p)
            except Exception:
                continue
            out.setdefault(bank, {}).update(recs)
        return out
    return _memo(big, "banks", build)


_BANK_NAME = re.compile(rb"BanksIndex\\([ -~]+?)\x00(....)", re.S)


def bank_names(big) -> dict:
    """{bank ID: name} from the ``BanksIndex\\<name>`` strings of type 121."""
    def build():
        out: dict = {}
        for e in big.by_type.get(121, []):
            try:
                _d, p = big.read_split(e)
            except Exception:
                continue
            for m in _BANK_NAME.finditer(p):
                out.setdefault(struct.unpack("<I", m.group(2))[0], m.group(1).decode("latin-1"))
        return out
    return _memo(big, "bank_names", build)


# --- type 129 data tables -------------------------------------------------

# bytes per stored row value, by column type; type 7 (curve) is a dependency key
_COL_SIZE = {0: 4, 1: 4, 2: 1, 4: 12, 5: 4, 7: 0, 15: 4}


def table_columns(p: bytes):
    """([(name, type)], offset of the first row) of a type 129 payload."""
    n = struct.unpack_from("<I", p, 8)[0]
    o, cols = 12, []
    for _ in range(n):
        end = p.index(b"\0", o)
        cols.append((p[o:end].decode("latin-1"), p[end + 1]))
        o = end + 6
    return cols, o


def read_table(deps: list, p: bytes) -> list:
    """Rows of a type 129 table as dicts (first column of each name wins).
    Raises ValueError for column types whose size is not known."""
    cols, o = table_columns(p)
    if any(t not in _COL_SIZE for _n, t in cols):
        raise ValueError("undecoded column type")
    stride = sum(_COL_SIZE[t] for _n, t in cols)
    n_curve = sum(1 for _n, t in cols if t == 7)
    body = len(p) - o - 4
    if stride == 0 or body % stride:
        raise ValueError("rows do not fill the table")
    rows = []
    for r in range(body // stride):
        b, di, row = o + r * stride, r * n_curve, {}
        for name, t in cols:
            if t == 7:
                v = deps[di] if di < len(deps) else NULL
                di += 1
            elif t == 1:
                v = struct.unpack_from("<f", p, b)[0]
            elif t == 2:
                v = p[b]
            elif t == 4:
                v = struct.unpack_from("<3f", p, b)
            else:
                v = struct.unpack_from("<I", p, b)[0]
            b += _COL_SIZE[t]
            row.setdefault(name, v)
        rows.append(row)
    return rows


_WEAPON_COLUMNS = (b"BankID\0", b"ElementID\0", b"WeaponNameID\0", b"InnerPartsBankID\0")


def weapon_rows(big) -> list:
    """Rows of the weapon table (``A2100471`` in this build), found by its columns."""
    def build():
        for e in big.by_type.get(129, []):
            try:
                deps, p = big.read_split(e)
            except Exception:
                continue
            if all(c in p[:8192] for c in _WEAPON_COLUMNS):
                try:
                    return read_table(deps, p)
                except ValueError:
                    continue
        return []
    return _memo(big, "weapons", build)


# --- weapon parts ---------------------------------------------------------

@dataclass
class WeaponPart:
    visual: int
    bank: int
    element: int
    weapon: int | None = None                  # weapon row UniqueID, for a weapon itself
    used_by: set = field(default_factory=set)  # weapon row UniqueIDs that load this part
    role: str = ""                             # "weapon", "inner parts", "nuts and bolts", "part"


def _visual_of(big, obj):
    if obj is None or obj == NULL or big.type_of(obj) != 13:
        return None
    try:
        start, _size, nd = big.file_header(big.get(obj))
        deps = struct.unpack_from("<%dI" % nd, big.read_global(start, 4 * nd), 0) if nd else ()
    except Exception:
        return None
    return next((d for d in deps if d != NULL and big.type_of(d) == 25), None)


WEAPON_BANK_NAMES = ("Weapons", "WeaponsCommon", "WeaponsNPC")


def weapon_banks(big) -> set:
    """Bank IDs that hold weapon meshes: the banks named above, and every bank
    a weapon row points at (bank 70, the inner parts, has no name).  Leaves
    out ``Gunsmith`` (the menu scene) and ``Weapons_Vehicles`` (turrets)."""
    names = bank_names(big)
    out = {b for b, n in names.items() if n in WEAPON_BANK_NAMES}
    for w in weapon_rows(big):
        for col in ("BankID", "InnerPartsBankID", "NutsAndBolts BankID"):
            b = w.get(col)
            if b is not None and b != NULL:
                out.add(b)
    return out


def weapon_parts(big) -> dict:
    """{visual key: WeaponPart} for every visual a weapon row reaches: the
    weapon, its inner parts and nuts-and-bolts, and every (bank, element) the
    weapon's loader record links to, followed through further links."""
    def build():
        banks = bank_index(big)
        out: dict = {}

        def add(bank, element, uid, role):
            rec = banks.get(bank, {}).get(element)
            if rec is None:
                return None
            vis = _visual_of(big, rec.obj)
            if vis is None:
                return rec
            part = out.get(vis)
            if part is None:
                part = out[vis] = WeaponPart(vis, bank, element, role=role)
            elif role == "weapon" or (part.role == "part" and role != "part"):
                part.role, part.bank, part.element = role, bank, element
            if role == "weapon":
                part.weapon = uid
            else:
                part.used_by.add(uid)
            return rec

        for w in weapon_rows(big):
            uid = w.get("UniqueID")
            rec = add(w.get("BankID"), w.get("ElementID"), uid, "weapon")
            add(w.get("InnerPartsBankID"), w.get("InnerPartsElementID"), uid, "inner parts")
            add(w.get("NutsAndBolts BankID"), w.get("NutsAndBolts ElementID"), uid, "nuts and bolts")
            seen, todo = set(), list(rec.links) if rec else []
            while todo:
                be = todo.pop()
                if be in seen:
                    continue
                seen.add(be)
                sub = add(be[0], be[1], uid, "part")
                if sub is not None:
                    todo.extend(sub.links)
        return out
    return _memo(big, "weapon_parts", build)
