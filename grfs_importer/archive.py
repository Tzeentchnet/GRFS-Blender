"""Shared, lazily opened archive (one per game path)."""
from __future__ import annotations

from .yeti.big import YetiBig

_open: dict = {}


def get(path: str) -> YetiBig:
    big = _open.get(path)
    if big is None:
        big = YetiBig(path)
        _open[path] = big
    return big


def close_all():
    for big in _open.values():
        try:
            big.close()
        except Exception:
            pass
    _open.clear()
