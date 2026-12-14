"""Number extractor for the verifier.

Extracts all numeric values present in text, covering:
- Integers and decimals: 4, 3.5
- Signed values (preceded by space/punctuation): +4.2, -1.5
- Percents: 42%, 3.5%
- Ordinals: 3rd, 1st -> 3, 1
- Record tokens: 3W, 2D, 1L -> 3, 2, 1
- Spelled numbers: one through twenty
"""

from __future__ import annotations

import re

_SPELLED: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
}

# Master pattern: alternatives tried left-to-right (most specific first).
# Signed numbers require NOT being preceded by a word char (digit/letter/underscore)
# so that hyphens in "3W-1D-1L" or "3-1" are not misread as negative signs.
_MASTER_RE = re.compile(
    r"(?<!\w)(?P<signed>[+-]\d+(?:\.\d+)?)\b"  # +4.2 or -3 (not in record tokens)
    r"|(?P<percent>\d+(?:\.\d+)?)%"  # 42%, 3.5%
    r"|\b(?P<ordinal>\d+)(?:st|nd|rd|th)\b"  # 3rd, 1st
    r"|\b(?P<record>\d+)(?=[WDLwdl]\b)"  # 3W, 2D (lookahead keeps digit clean)
    r"|\b(?P<decimal>\d+\.\d+)\b"  # 3.5
    r"|\b(?P<integer>\d+)\b",  # 42
    re.IGNORECASE,
)

_SPELLED_RE = re.compile(
    r"\b(" + "|".join(_SPELLED.keys()) + r")\b",
    re.IGNORECASE,
)


def extract_numbers(text: str) -> set[float]:
    """Return all numeric values present in text.

    Applies patterns in priority order so that "+4.2" yields 4.2 (positive),
    "3rd" yields 3.0, "3W" yields 3.0, and "five" yields 5.0.
    Hyphens used as separators (e.g. "3-1", "3W-1D-1L") are not read as negative signs.
    """
    nums: set[float] = set()

    for m in _MASTER_RE.finditer(text):
        gd = m.groupdict()
        if gd["signed"] is not None:
            nums.add(float(gd["signed"]))
        elif gd["percent"] is not None:
            nums.add(float(gd["percent"]))
        elif gd["ordinal"] is not None:
            nums.add(float(gd["ordinal"]))
        elif gd["record"] is not None:
            nums.add(float(gd["record"]))
        elif gd["decimal"] is not None:
            nums.add(float(gd["decimal"]))
        elif gd["integer"] is not None:
            nums.add(float(gd["integer"]))

    for m in _SPELLED_RE.finditer(text):
        nums.add(float(_SPELLED[m.group(1).lower()]))

    return nums
