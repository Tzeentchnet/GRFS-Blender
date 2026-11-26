"""Read-only access to Xbox 360 disc images (XDVDFS / "XISO").

Ghost Recon Future Soldier ships on an XGD3 disc; the game partition starts at
0x2080000.  XGD2/XGD1 and plain XISO rips are also detected so the reader works
with other dumps of the same game.
"""
from __future__ import annotations

import os
import struct
import threading

SECTOR = 0x800
MAGIC = b"MICROSOFT*XBOX*MEDIA"
PARTITION_OFFSETS = (0x2080000, 0xFD90000, 0x18300000, 0x0)


class XisoError(Exception):
    pass


class XisoFile:
    """A file-like view of one file inside the image."""

    def __init__(self, iso: "XisoImage", offset: int, size: int, name: str):
        self._iso = iso
        self._base = offset
        self.size = size
        self.name = name
        self._pos = 0

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence == 1:
            pos += self._pos
        elif whence == 2:
            pos += self.size
        self._pos = max(0, pos)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def read(self, n: int = -1) -> bytes:
        if n < 0 or self._pos + n > self.size:
            n = max(0, self.size - self._pos)
        data = self._iso.read_at(self._base + self._pos, n)
        self._pos += len(data)
        return data

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class XisoImage:
    def __init__(self, path: str):
        self.path = path
        self._fh = open(path, "rb")
        self._lock = threading.Lock()
        self.partition = None
        for off in PARTITION_OFFSETS:
            self._fh.seek(off + 0x10000)
            if self._fh.read(20) == MAGIC:
                self.partition = off
                break
        if self.partition is None:
            raise XisoError("Not an Xbox 360 XDVDFS image: %s" % path)
        hdr = self.read_at(self.partition + 0x10000, 0x800)
        root_sector, root_size = struct.unpack_from("<II", hdr, 20)
        self.files: dict[str, tuple[int, int]] = {}
        self._walk(root_sector, root_size, "")

    # -- low level ------------------------------------------------------
    def read_at(self, offset: int, n: int) -> bytes:
        with self._lock:
            self._fh.seek(offset)
            return self._fh.read(n)

    def _walk(self, sector: int, size: int, prefix: str):
        if size == 0:
            return
        data = self.read_at(self.partition + sector * SECTOR, size)
        seen = set()
        stack = [0]
        while stack:
            off = stack.pop()
            if off in seen or off + 14 > len(data):
                continue
            seen.add(off)
            left, right, start, fsize, attr, nlen = struct.unpack_from("<HHIIBB", data, off)
            if left == 0xFFFF and right == 0xFFFF:
                continue
            name = data[off + 14: off + 14 + nlen].decode("latin-1")
            path = prefix + name
            if attr & 0x10:
                self._walk(start, fsize, path + "/")
            else:
                self.files[path.lower()] = (self.partition + start * SECTOR, fsize)
            if left and left != 0xFFFF:
                stack.append(left * 4)
            if right and right != 0xFFFF:
                stack.append(right * 4)

    # -- public ---------------------------------------------------------
    def exists(self, name: str) -> bool:
        return name.replace("\\", "/").lower() in self.files

    def open(self, name: str) -> XisoFile:
        key = name.replace("\\", "/").lower()
        if key not in self.files:
            raise FileNotFoundError(name)
        off, size = self.files[key]
        return XisoFile(self, off, size, name)

    def listdir(self):
        return sorted(self.files)

    def close(self):
        self._fh.close()


class GameSource:
    """Uniform access to game files from either an ISO or an extracted folder."""

    def __init__(self, path: str):
        path = os.path.expanduser(path)
        self.path = path
        self.iso = None
        if os.path.isfile(path):
            self.iso = XisoImage(path)
        elif not os.path.isdir(path):
            raise FileNotFoundError(path)
        self._index = None

    def _find_case(self, name: str):
        if self._index is None:
            self._index = {}
            for root, _dirs, files in os.walk(self.path):
                for f in files:
                    full = os.path.join(root, f)
                    rel = os.path.relpath(full, self.path).replace(os.sep, "/").lower()
                    self._index[rel] = full
        return self._index.get(name.replace("\\", "/").lower())

    def exists(self, name: str) -> bool:
        if self.iso:
            return self.iso.exists(name)
        return self._find_case(name) is not None

    def open(self, name: str):
        if self.iso:
            return self.iso.open(name)
        p = self._find_case(name)
        if not p:
            raise FileNotFoundError(name)
        return open(p, "rb")

    def size(self, name: str) -> int:
        if self.iso:
            return self.iso.files[name.replace("\\", "/").lower()][1]
        return os.path.getsize(self._find_case(name))

    def close(self):
        if self.iso:
            self.iso.close()
