"""Compare the pure-Python LZX fallback with the native decoder on real pages.

Run with Blender's Python:  python3.13 tests/lzx_fallback.py [n_pages_per_part]
"""
import os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from grfs_importer.yeti import big as B
from grfs_importer.yeti.lzx import PyLzx

GAME = os.environ.get("GRFS_GAME", os.path.expanduser("~/Library/Application Support/GRFS Recompiled/Game"))
n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
yb = B.YetiBig(GAME)
py = PyLzx(17)
random.seed(1)
bad = checked = 0
t_py = 0.0
for part in yb.parts:
    pages = random.sample(range(len(part.table)), n)
    for pg in pages:
        ref = part.page(pg)
        part.fh.seek(pg * B.PAGE)
        raw = part.fh.read(B.PAGE)
        p = part.first_frame if pg == 0 else 0
        want = part.table[pg]
        if raw[p:p + 2] == b"\0\0" and want == len(raw) - p - 2:
            continue  # stored page, nothing to decode
        py.reset()
        out, remain = [], want
        t = time.time()
        while remain > 0:
            if raw[p] == 0xFF:
                u = (raw[p + 1] << 8) | raw[p + 2]; cs = (raw[p + 3] << 8) | raw[p + 4]; p += 5
            else:
                cs = (raw[p] << 8) | raw[p + 1]; u = min(0x8000, remain); p += 2
            out.append(py.decode(raw[p:p + cs], u)); p += cs; remain -= u
        t_py += time.time() - t
        checked += 1
        if b"".join(out) != ref:
            bad += 1
            print("MISMATCH", part.name, pg)
print("pages checked %d, mismatches %d, python %.2f s/page" % (checked, bad, t_py / max(1, checked)))
sys.exit(1 if bad else 0)
