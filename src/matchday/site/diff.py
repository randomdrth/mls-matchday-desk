"""Word diff for loop revisions. Punctuation is its own token; spacing comes from the text."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Literal, NamedTuple

# A word keeps inner joiners: 7:30, 1-1, 11.1, D.C, Montréal, Orlando's.
TOKEN = re.compile(r"[\w'’]+(?:[.:/\-][\w'’]+)*|[^\w\s]")


class Token(NamedTuple):
    text: str
    space_before: bool


class Segment(NamedTuple):
    op: Literal["same", "del", "ins"]
    text: str
    space_before: bool


def tokenize(s: str) -> list[Token]:
    out: list[Token] = []
    for m in TOKEN.finditer(s):
        space = m.start() > 0 and s[m.start() - 1].isspace()
        out.append(Token(m.group(), space))
    return out


def _segment(op: Literal["same", "del", "ins"], toks: list[Token]) -> Segment:
    text = toks[0].text + "".join((" " if t.space_before else "") + t.text for t in toks[1:])
    return Segment(op, text, toks[0].space_before)


def word_diff(before: str, after: str) -> list[Segment]:
    """Diff in reading order. Each segment says whether a space precedes it."""
    a, b = tokenize(before), tokenize(after)
    sm = SequenceMatcher(a=[t.text for t in a], b=[t.text for t in b], autojunk=False)
    out: list[Segment] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.append(_segment("same", b[j1:j2]))
            continue
        if tag in ("delete", "replace"):
            out.append(_segment("del", a[i1:i2]))
        if tag in ("insert", "replace"):
            out.append(_segment("ins", b[j1:j2]))
    return out
