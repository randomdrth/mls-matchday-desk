"""Word diff for loop revisions."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Literal

Op = tuple[Literal["same", "del", "ins"], str]


def word_diff(before: str, after: str) -> list[Op]:
    """Word-level diff. Returns runs of (op, text) in reading order."""
    a, b = before.split(), after.split()
    out: list[Op] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(("same", " ".join(a[i1:i2])))
            continue
        if tag in ("delete", "replace"):
            out.append(("del", " ".join(a[i1:i2])))
        if tag in ("insert", "replace"):
            out.append(("ins", " ".join(b[j1:j2])))
    return out
