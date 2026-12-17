"""Tag naming helpers (SPEC §2 datalogger/tags.py).

Tag format: ``{UNIT}.{MEAS}.{IDX}`` e.g. ``FCC.REACTOR.T.01``.
"""
from __future__ import annotations

import re

TAG_RE = re.compile(
    r"^[A-Z][A-Z0-9_]*(\.[A-Z][A-Z0-9_]*)+\.\d{1,3}$")  # UNIT.MEAS[.SUB].NN


def make_tag(unit: str, meas: str, idx: int | str = 1) -> str:
    """Build a tag like ``FCC.REACTOR.T.01`` from parts.

    ``meas`` may itself be dotted (e.g. ``"REACTOR.T"``); ``idx`` is
    zero-padded to two digits when numeric.
    """
    unit = unit.upper()
    meas = meas.upper()
    if isinstance(idx, int):
        idx_s = f"{idx:02d}"
    else:
        idx_s = str(idx).upper()
    return f"{unit}.{meas}.{idx_s}"


def parse_tag(tag: str) -> tuple[str, str, str]:
    """Split ``FCC.REACTOR.T.01`` into ``("FCC", "REACTOR.T", "01")``."""
    parts = tag.split(".")
    if len(parts) < 3:
        raise ValueError(f"invalid tag: {tag!r}")
    return parts[0], ".".join(parts[1:-1]), parts[-1]


def is_valid_tag(tag: str) -> bool:
    return bool(TAG_RE.match(tag))
