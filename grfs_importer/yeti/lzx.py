"""LZX (Xbox 360 XMemCompress) decompression.

Uses the bundled native decoder (native/lzx.c, loaded with ctypes) when it is
available; it is compiled on demand with the system C compiler if no prebuilt
library matches the platform.  A pure Python decoder is kept as a fallback so
the add-on still works (slowly) on machines without a compiler.
"""
from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE_DIR = os.path.join(os.path.dirname(_HERE), "native")

_lib = None
_lib_error = None


def _lib_name():
    if sys.platform == "darwin":
        return "liblzx.dylib"
    if sys.platform.startswith("win"):
        return "lzx.dll"
    return "liblzx.so"


def _try_build(out_path: str) -> bool:
    src = os.path.join(NATIVE_DIR, "lzx.c")
    if not os.path.exists(src):
        return False
    cmds = []
    if sys.platform.startswith("win"):
        cmds.append(["cl", "/O2", "/LD", src, "/Fe:" + out_path])
    else:
        for cc in ("cc", "clang", "gcc"):
            cmds.append([cc, "-O2", "-shared", "-fPIC", "-o", out_path, src])
    for cmd in cmds:
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=120)
            return os.path.exists(out_path)
        except Exception:
            continue
    return False


def _load():
    global _lib, _lib_error
    if _lib is not None or _lib_error is not None:
        return _lib
    path = os.path.join(NATIVE_DIR, _lib_name())
    try:
        # Prebuilt: macOS universal (liblzx.dylib), Windows x64 (lzx.dll).
        # Elsewhere, or if the prebuilt library will not load, compile lzx.c.
        try:
            lib = ctypes.CDLL(path)
        except OSError:
            _try_build(path)
            lib = ctypes.CDLL(path)
        lib.lzx_create.restype = ctypes.c_void_p
        lib.lzx_create.argtypes = [ctypes.c_int]
        lib.lzx_reset.argtypes = [ctypes.c_void_p]
        lib.lzx_free.argtypes = [ctypes.c_void_p]
        lib.lzx_decode_frame.restype = ctypes.c_int
        lib.lzx_decode_frame.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
        ]
        _lib = lib
    except Exception as e:  # pragma: no cover - platform dependent
        _lib_error = "%s (%s)" % (e, platform.platform())
    return _lib


def native_available() -> bool:
    return _load() is not None


def backend_name() -> str:
    return "native C" if native_available() else "pure Python (slow)"


class LzxError(Exception):
    pass


class LzxDecoder:
    """Stateful decoder: call reset() at stream start, then decode() per frame."""

    def __init__(self, window_bits: int = 17):
        self.window_bits = window_bits
        lib = _load()
        if lib:
            self._ctx = lib.lzx_create(window_bits)
            self._py = None
        else:
            self._ctx = None
            self._py = PyLzx(window_bits)

    def reset(self):
        if self._ctx:
            _lib.lzx_reset(self._ctx)
        else:
            self._py.reset()

    def decode(self, data: bytes, out_len: int) -> bytes:
        if self._ctx:
            buf = ctypes.create_string_buffer(out_len)
            r = _lib.lzx_decode_frame(self._ctx, data, len(data), buf, out_len)
            if r < 0:
                raise LzxError("LZX frame decode failed (%d)" % r)
            return buf.raw
        return self._py.decode(data, out_len)

    def __del__(self):
        try:
            if self._ctx and _lib:
                _lib.lzx_free(self._ctx)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Pure Python fallback (same algorithm as native/lzx.c)
# ---------------------------------------------------------------------------
class _Bits:
    __slots__ = ("d", "p", "buf", "n")

    def __init__(self, d):
        self.d = d
        self.p = 0
        self.buf = 0
        self.n = 0

    def fill(self):
        d = self.d
        while self.n <= 16:
            p = self.p
            if p + 1 < len(d):
                w = d[p] | (d[p + 1] << 8)
            elif p < len(d):
                w = d[p]
            else:
                w = 0
            self.p = p + 2
            self.buf = ((self.buf << 16) | w) & 0xFFFFFFFFFFFF
            self.n += 16

    def read(self, k):
        if k == 0:
            return 0
        self.fill()
        self.n -= k
        return (self.buf >> self.n) & ((1 << k) - 1)

    def peek16(self):
        self.fill()
        return (self.buf >> (self.n - 16)) & 0xFFFF

    def drop(self, k):
        self.n -= k


def _table(lens, bits=16):
    t = [-1] * (1 << bits)
    count = [0] * 17
    for l in lens:
        count[l] += 1
    count[0] = 0
    code = 0
    nxt = [0] * 17
    for i in range(1, 17):
        code = (code + count[i - 1]) << 1
        nxt[i] = code
    for s, l in enumerate(lens):
        if l:
            c = nxt[l]
            nxt[l] += 1
            st = c << (bits - l)
            t[st: st + (1 << (bits - l))] = [s] * (1 << (bits - l))
    return t


class PyLzx:
    def __init__(self, window_bits=17):
        self.wsize = 1 << window_bits
        slots = {20: 42, 21: 50}.get(window_bits, window_bits * 2)
        self.main_syms = 256 + slots * 8
        self.extra = []
        self.base = []
        b = 0
        for i in range(52):
            e = 0 if i < 4 else min((i - 2) // 2, 17)
            self.extra.append(e)
            self.base.append(b)
            b += 1 << e
        self.reset()

    def reset(self):
        self.win = bytearray(self.wsize)
        self.pos = 0
        self.out_pos = 0
        self.R = [1, 1, 1]
        self.header = False
        self.btype = 0
        self.remaining = 0
        self.main_len = [0] * self.main_syms
        self.len_len = [0] * 249

    def _sym(self, bits, table, lens):
        s = table[bits.peek16()]
        if s < 0:
            raise LzxError("bad huffman code")
        bits.drop(lens[s])
        return s

    def _lengths(self, bits, lens, first, last):
        pre = [bits.read(4) for _ in range(20)]
        pt = _table(pre)
        i = first
        while i < last:
            z = self._sym(bits, pt, pre)
            if z == 17:
                y = bits.read(4) + 4
                for _ in range(y):
                    if i < last:
                        lens[i] = 0
                        i += 1
            elif z == 18:
                y = bits.read(5) + 20
                for _ in range(y):
                    if i < last:
                        lens[i] = 0
                        i += 1
            elif z == 19:
                y = bits.read(1) + 4
                z = self._sym(bits, pt, pre)
                v = (lens[i] - z) % 17
                for _ in range(y):
                    if i < last:
                        lens[i] = v
                        i += 1
            else:
                lens[i] = (lens[i] - z) % 17
                i += 1

    def decode(self, data, out_len):
        bits = _Bits(data)
        mask = self.wsize - 1
        win = self.win
        start = self.out_pos
        togo = out_len - (self.pos - self.out_pos)
        if not self.header:
            if bits.read(1):
                bits.read(16)
                bits.read(16)
            self.header = True
        while togo > 0:
            if self.remaining == 0:
                self.btype = bits.read(3)
                hi = bits.read(16)
                lo = bits.read(8)
                self.remaining = (hi << 8) | lo
                if self.btype == 2:
                    self.al_len = [bits.read(3) for _ in range(8)]
                    self.al_t = _table(self.al_len)
                if self.btype in (1, 2):
                    self._lengths(bits, self.main_len, 0, 256)
                    self._lengths(bits, self.main_len, 256, self.main_syms)
                    self.main_t = _table(self.main_len)
                    self._lengths(bits, self.len_len, 0, 249)
                    self.len_t = _table(self.len_len)
                elif self.btype == 3:
                    bits.fill()
                    drop = bits.n & 15
                    if drop == 0 and bits.n >= 16:
                        drop = 16
                    bits.n -= drop
                    bits.p -= (bits.n // 16) * 2
                    bits.n = 0
                    bits.buf = 0
                    p = bits.p
                    self.R = list(int.from_bytes(data[p + 4 * k: p + 4 * k + 4], "little") for k in range(3))
                    bits.p += 12
                else:
                    raise LzxError("bad block type %d" % self.btype)
            run = min(self.remaining, togo)
            togo -= run
            self.remaining -= run
            if self.btype == 3:
                p = bits.p
                for k in range(run):
                    win[(self.pos + k) & mask] = data[p + k]
                self.pos += run
                bits.p += run
                bits.n = 0
                bits.buf = 0
                continue
            R = self.R
            while run > 0:
                s = self._sym(bits, self.main_t, self.main_len)
                if s < 256:
                    win[self.pos & mask] = s
                    self.pos += 1
                    run -= 1
                    continue
                s -= 256
                ml = s & 7
                if ml == 7:
                    ml += self._sym(bits, self.len_t, self.len_len)
                ml += 2
                slot = s >> 3
                if slot == 0:
                    off = R[0]
                elif slot == 1:
                    off = R[1]
                    R[1] = R[0]
                    R[0] = off
                elif slot == 2:
                    off = R[2]
                    R[2] = R[0]
                    R[0] = off
                else:
                    e = self.extra[slot]
                    off = self.base[slot] - 2
                    if self.btype == 2 and e >= 3:
                        if e > 3:
                            off += bits.read(e - 3) << 3
                        off += self._sym(bits, self.al_t, self.al_len)
                    else:
                        off += bits.read(e)
                    R[2] = R[1]
                    R[1] = R[0]
                    R[0] = off
                src = self.pos - off
                for k in range(ml):
                    win[(self.pos + k) & mask] = win[(src + k) & mask]
                self.pos += ml
                run -= ml
            if run < 0:
                self.remaining += run
                togo += run
        self.out_pos = start + out_len
        out = bytearray(out_len)
        for k in range(out_len):
            out[k] = win[(start + k) & mask]
        return bytes(out)
