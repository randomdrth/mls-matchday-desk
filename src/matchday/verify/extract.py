"""Number extractor for the verifier.

Extracts all numeric values present in text, covering:
- Integers and decimals: 4, 3.5
- Signed values (preceded by space/punctuation): +4.2, -1.5
- Percents: 42%, 3.5%
- Ordinals: 3rd, 1st -> 3, 1
- Record tokens: 3W, 2D, 1L -> 3, 2, 1
- Spelled cardinal numbers: zero through twenty
- Spelled ordinal numbers: first through twentieth
- Date strings: "October 18, 2025" (extract_dates)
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

# Spelled ordinals: first through twentieth
_SPELLED_ORDINALS: dict[str, int] = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "eleventh": 11,
    "twelfth": 12,
    "thirteenth": 13,
    "fourteenth": 14,
    "fifteenth": 15,
    "sixteenth": 16,
    "seventeenth": 17,
    "eighteenth": 18,
    "nineteenth": 19,
    "twentieth": 20,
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

_SPELLED_ORDINALS_RE = re.compile(
    r"\b(" + "|".join(_SPELLED_ORDINALS.keys()) + r")\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# English nominal-number table (SPEC 18 rule 3)
# ---------------------------------------------------------------------------
# Number words used as nouns or adjectives — not as quantities.
# Each entry is (regex_pattern, description).  The regex matches the WORD
# only (not the whole phrase), so only the word is blanked when scrubbing.
# Applied in extract_claim_numbers() before spelled-number extraction.
#
# Pattern convention: a zero-width lookahead anchors the nominal context;
# only the number-word token itself is consumed by the match.
_NOMINAL_NUMBER_PATTERNS_EN: list[tuple[str, str]] = [
    # "two sides / two teams / two clubs / two legs" — collective noun phrase
    (r"\btwo\b(?=\s+(?:sides?|teams?|clubs?|legs?))", "collective noun"),
    # "first N matches/games/appearances" — ordinal-adjective before a count
    (r"\bfirst\b(?=\s+\d)", "ordinal-adjective before a count"),
]


def _scrub_nominal_numbers(text: str) -> str:
    """Replace nominal number words with spaces before spelled-number extraction.

    Only the matched number word is replaced, preserving surrounding text
    so that other numbers in the same phrase (e.g. 'first 8 matches' -> ' 8 matches')
    are still extracted correctly.
    """
    for pattern, _ in _NOMINAL_NUMBER_PATTERNS_EN:
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    return text


# Date pattern: "October 18, 2025" or "April 22, 2026"
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE_RE = re.compile(
    r"\b(?:" + _MONTHS + r")\s+\d{1,2},?\s+\d{4}\b",
    re.IGNORECASE,
)


def extract_numbers(text: str) -> set[float]:
    """Return all numeric values present in text.

    Applies patterns in priority order so that "+4.2" yields 4.2 (positive),
    "3rd" yields 3.0, "3W" yields 3.0, "five" yields 5.0, and "first" yields 1.0.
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


def extract_claim_numbers(text: str) -> set[float]:
    """Return all numeric values in claim text, including spelled ordinals.

    Use this for claim text in the verifier.  Do NOT use it for fact text
    (fact generators use 'first meeting' in HEAD_TO_HEAD text where 'first'
    is nominal, not a numeric rank, so ordinal extraction would produce
    false positives against fact values).

    Nominal number words listed in _NOMINAL_NUMBER_PATTERNS_EN are excluded
    before spelled-number extraction so that "two sides" does not yield 2.0
    and "first 8 matches" does not yield 1.0.
    """
    # Regex-based numbers are not affected by nominal scrubbing.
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

    # Scrub nominal contexts before extracting spelled numbers/ordinals.
    scrubbed = _scrub_nominal_numbers(text)
    for m in _SPELLED_RE.finditer(scrubbed):
        nums.add(float(_SPELLED[m.group(1).lower()]))
    for m in _SPELLED_ORDINALS_RE.finditer(scrubbed):
        nums.add(float(_SPELLED_ORDINALS[m.group(1).lower()]))
    return nums


def extract_dates(text: str) -> list[str]:
    """Return full date strings found in text, e.g. ['October 18, 2025'].

    Used by the verifier to compare dates as whole strings against fact
    display/values before falling back to raw number extraction.
    """
    return [m.group(0) for m in _DATE_RE.finditer(text)]
