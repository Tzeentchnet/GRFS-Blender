"""Yeti engine ``Yeti.big*`` archives (Ghost Recon Future Soldier, Xbox 360).

Container layout (all multi-byte page-table values big-endian)::

    u32 magic 0x0FF512ED, u32 version 1, u64 build id
    u32 page_uncompressed_size[n_pages]       one per 128 KiB page
    pages: each page is either
        * a run of XMemCompress LZX frames (u16 BE compressed size, or
          0xFF + u16 uncompressed + u16 compressed), LZX state reset per page,
          last frame holds the remainder of the page's uncompressed size; or
        * a stored page: u16 0 followed by raw bytes (table value == page bytes - 2)

The concatenated decompressed pages form a "YBIG" stream (little-endian)::

    0x00 'YBIG', u16 version 0x0401, u16 part number
    0x08 u64 split size, u64 index offset (0x10000)
    0x18 u64 global start, u64 global end     (range of global space in this part)
    0x28 u64 build stamp
    0x10000 index (part 0 only):
        u32 n_types, u32 n_entries, u32 flags, u32 0, u32 crc, u32 0, u32 ?, 'PDC-BLD-...'[32]
        u32 ?, u32 0, u16 ?, '/Data/'[40]
        entry[n_entries]: u32 value, u32 key, u8 type, u8 is_group
    file data, addressed in a global space shared by all parts:
        global = value * 8 + data_base
        u32 size, u32 n_deps, u32 deps[n_deps], type data
        (size counts everything after itself: n_deps, deps and data)

Entries flagged ``is_group`` are assets stored more than once (once per level
that loads them).  value = (count << 27) | first selects ``count`` values from
the group list (key 0x1000, type 3: u32 n, u8 3, u32 value[n]); each is a
record offset / 8 like a file entry's value.  All copies are equivalent, so
the first is read.

See GhostReconFS/docs/ASSET_FORMATS.md §2.
"""
from __future__ import annotations

import bisect
import os
import struct
import threading
from collections import OrderedDict

from .lzx import LzxDecoder
from .xiso import GameSource

PAGE = 0x20000
BIG_MAGIC = 0x0FF512ED
GROUP_LIST_KEY = 0x1000
NULL_KEY = 0xFFFFFFFF
PART_NAMES = ("Yeti.big", "Yeti.big1", "Yeti.big2", "Yeti.big3",
              "Yeti.big4", "Yeti.big5", "Yeti.big6", "Yeti.big7")


class BigError(Exception):
    pass


class BigPart:
    """One compressed Yeti.big* file, providing random access to its YBIG stream."""

    def __init__(self, fh, size: int, name: str, cache_pages: int = 48):
        self.fh = fh
        self.size = size
        self.name = name
        self._lock = threading.Lock()
        fh.seek(0)
        magic, version = struct.unpack(">II", fh.read(8))
        if magic != BIG_MAGIC:
            raise BigError("%s: bad magic %08x" % (name, magic))
        fh.read(8)
        n_pages = (size + PAGE - 1) // PAGE
        self.table = struct.unpack(">%dI" % n_pages, fh.read(4 * n_pages))
        self.first_frame = 16 + 4 * n_pages
        cum = [0]
        for t in self.table:
            cum.append(cum[-1] + t)
        self.cum = cum
        self.stream_size = cum[-1]
        self._dec = LzxDecoder(17)
        self._cache: OrderedDict[int, bytes] = OrderedDict()
        self._cache_pages = cache_pages
        hdr = self.read(0, 0x30)
        if hdr[:4] != b"YBIG":
            raise BigError("%s: decompressed stream is not YBIG" % name)
        (self.version, self.part, self.split_size, self.index_offset,
         self.global_start, self.global_end, self.stamp) = struct.unpack_from("<HHQQQQQ", hdr, 4)

    def page(self, pg: int) -> bytes:
        with self._lock:
            hit = self._cache.get(pg)
            if hit is not None:
                self._cache.move_to_end(pg)
                return hit
            self.fh.seek(pg * PAGE)
            raw = self.fh.read(PAGE)
            p = self.first_frame if pg == 0 else 0
            want = self.table[pg]
            if raw[p:p + 2] == b"\0\0" and want == len(raw) - p - 2:
                out = raw[p + 2:p + 2 + want]
            else:
                parts = []
                remain = want
                dec = self._dec
                dec.reset()
                while remain > 0:
                    if raw[p] == 0xFF:
                        u = (raw[p + 1] << 8) | raw[p + 2]
                        cs = (raw[p + 3] << 8) | raw[p + 4]
                        p += 5
                    else:
                        cs = (raw[p] << 8) | raw[p + 1]
                        u = min(0x8000, remain)
                        p += 2
                    if cs == 0:
                        raise BigError("%s page %d: truncated" % (self.name, pg))
                    parts.append(dec.decode(raw[p:p + cs], u))
                    p += cs
                    remain -= u
                out = b"".join(parts)
            self._cache[pg] = out
            if len(self._cache) > self._cache_pages:
                self._cache.popitem(last=False)
            return out

    def read(self, off: int, n: int) -> bytes:
        if n <= 0:
            return b""
        pg = bisect.bisect_right(self.cum, off) - 1
        chunks = []
        got = 0
        while got < n and pg < len(self.table):
            d = self.page(pg)
            st = off - self.cum[pg] if got == 0 else 0
            piece = d[st:st + (n - got)]
            chunks.append(piece)
            got += len(piece)
            pg += 1
        return b"".join(chunks)


class Entry:
    __slots__ = ("index", "key", "type", "value", "is_group")

    def __init__(self, index, key, typ, value, is_group):
        self.index = index
        self.key = key
        self.type = typ
        self.value = value
        self.is_group = is_group

    @property
    def offset(self) -> int:
        return self.value * 8

    def __repr__(self):
        return "<Entry %08X type=%d%s>" % (self.key, self.type, " group" if self.is_group else "")


class YetiBig:
    """The full multi-part archive set."""

    def __init__(self, source_path: str):
        self.source = GameSource(source_path)
        self.parts: list[BigPart] = []
        for name in PART_NAMES:
            if not self.source.exists(name):
                continue
            fh = self.source.open(name)
            self.parts.append(BigPart(fh, self.source.size(name), name))
        if not self.parts:
            raise BigError("No Yeti.big archives found in %s" % source_path)
        self.parts.sort(key=lambda p: p.part)
        self._starts = [p.global_start for p in self.parts]
        self._read_index()

    # ------------------------------------------------------------------
    def _read_index(self):
        p0 = self.parts[0]
        base = p0.index_offset
        hdr = p0.read(base, 0x80)
        self.n_types, n = struct.unpack_from("<II", hdr, 0)
        self.build = hdr[0x1C:0x3C].split(b"\0")[0].decode("latin-1")
        rec_start = base + 0x80
        raw = p0.read(rec_start, n * 10)
        self.entries: list[Entry] = []
        self.by_key: dict[int, Entry] = {}
        self.by_type: dict[int, list[Entry]] = {}
        try:
            import numpy as np
            dt = np.dtype([("v", "<u4"), ("k", "<u4"), ("t", "u1"), ("g", "u1")])
            arr = np.frombuffer(raw, dtype=dt, count=n)
            vals = arr["v"].tolist(); keys = arr["k"].tolist()
            types = arr["t"].tolist(); grp = arr["g"].tolist()
        except Exception:
            vals, keys, types, grp = [], [], [], []
            for i in range(n):
                v, k, t, g = struct.unpack_from("<IIBB", raw, i * 10)
                vals.append(v); keys.append(k); types.append(t); grp.append(g)
        for i in range(n):
            e = Entry(i, keys[i], types[i], vals[i], bool(grp[i]))
            self.entries.append(e)
            self.by_key[e.key] = e
            self.by_type.setdefault(e.type, []).append(e)
        # global data space starts right after the record table (8-aligned),
        # expressed relative to the index offset of part 0.
        rec_end = rec_start + n * 10
        self.data_base = ((rec_end + 7) & ~7) - base
        self._groups = None

    # ------------------------------------------------------------------
    def _locate(self, glob: int):
        i = bisect.bisect_right(self._starts, glob) - 1
        if i < 0:
            raise BigError("offset %x before first part" % glob)
        part = self.parts[i]
        return part, glob - part.global_start + part.index_offset

    def read_global(self, glob: int, n: int) -> bytes:
        out = []
        while n > 0:
            part, off = self._locate(glob)
            avail = part.global_end - glob
            take = min(n, avail) if avail > 0 else n
            chunk = part.read(off, take)
            if not chunk:
                break
            out.append(chunk)
            n -= len(chunk)
            glob += len(chunk)
        return b"".join(out)

    # ------------------------------------------------------------------
    # Records.  A file entry's value, and every value in the group list, is
    # an offset / 8 into the global data space.  At that offset:
    #     u32 size, u32 n_deps, u32 deps[n_deps], type-specific data
    # where ``size`` counts every byte after itself, the n_deps word included.
    def _record_at(self, value: int):
        """(start, size, n_deps): where the dependency keys start, and the bytes
        from there to the end of the record (keys and payload)."""
        glob = value * 8 + self.data_base
        size, n_deps = struct.unpack("<II", self.read_global(glob, 8))
        return glob + 8, max(0, size - 4), n_deps

    def _group_list(self):
        """Values of the group list (key 0x1000, type 3): ``u32 n, u8 3, u32 value[n]``."""
        if self._groups is None:
            e = self.by_key.get(GROUP_LIST_KEY)
            if e is None or e.is_group:
                self._groups = ()
            else:
                start, size, _nd = self._record_at(e.value)
                data = self.read_global(start, size)
                n = struct.unpack_from("<I", data, 0)[0]
                self._groups = struct.unpack_from("<%dI" % n, data, 5)
        return self._groups

    def group_values(self, e: Entry) -> list[int]:
        """Record offsets (/8) of every stored copy of a group entry."""
        count = e.value >> 27
        first = e.value & 0x7FFFFFF
        return list(self._group_list()[first:first + count])

    def _resolve(self, e) -> "Entry":
        if isinstance(e, int):
            e = self.by_key[e]
        return e

    def file_header(self, e):
        """(start, size, n_deps) of an entry's record.  Groups read their first copy."""
        e = self._resolve(e)
        if e.is_group:
            vals = self.group_values(e)
            if not vals:
                raise BigError("group %08X has no stored copies" % e.key)
            return self._record_at(vals[0])
        return self._record_at(e.value)

    def read(self, e) -> bytes:
        """Dependency keys and payload, without the size and n_deps words."""
        start, size, _nd = self.file_header(e)
        return self.read_global(start, size)

    def read_split(self, e):
        """(deps, payload): the dependency keys and the type-specific data after them."""
        start, size, n_deps = self.file_header(e)
        data = self.read_global(start, size)
        nd = min(n_deps, len(data) // 4)
        deps = struct.unpack_from("<%dI" % nd, data, 0) if nd else ()
        return list(deps), data[4 * nd:]

    def size_of(self, e) -> int:
        """Bytes of the dependency keys and payload."""
        return self.file_header(e)[1]

    def get(self, key: int):
        """Entry for key, or None (also for 0xFFFFFFFF)."""
        if key == NULL_KEY:
            return None
        return self.by_key.get(key)

    def type_of(self, key: int):
        e = self.get(key)
        return e.type if e is not None else None

    def deps_of_type(self, deps, typ: int) -> list[int]:
        return [k for k in deps if self.type_of(k) == typ]

    def close(self):
        for p in self.parts:
            try:
                p.fh.close()
            except Exception:
                pass
        self.source.close()
