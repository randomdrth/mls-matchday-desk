"""Remove prompt fact labels (F0, F1, ...) that a model copied into claim text.

The draft and revise prompts label facts F0, F1, ... for citation in `fact_ids`.
Some models also write the labels into the claim text ("... appearances. F2").
Code removes them after draft and after each revise round and counts them.

A label is `F` plus digits standing alone: no letter, digit or underscore on either
side, and no decimal part. "F1F", "OF1", "3F1" and "F1.5" are left untouched.
"""

from __future__ import annotations

import re

_LABEL = r"(?<![\w.])(?<!\d\.)F\d+(?!\w)(?!\.\d)"
_SEP = r"\s*(?:,|;|/|&|\band\b)\s*"
_LIST = rf"{_LABEL}(?:{_SEP}{_LABEL})*"

_LABEL_RE = re.compile(_LABEL)
# A bracketed list "(F1)", "[F1, F3]" goes with its brackets.
_BRACKETED_RE = re.compile(rf"\s*[(\[]\s*{_LIST}\s*[)\]]")
_LIST_RE = re.compile(rf"\s*{_LIST}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,;:!?)\]])")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_DOUBLE_PERIOD_RE = re.compile(r"\.\s*\.(?!\.)")


def strip_labels(text: str) -> tuple[str, int]:
    """Return (text without fact labels, number of labels removed).

    Text without labels is returned unchanged.
    """
    count = len(_LABEL_RE.findall(text))
    if count == 0:
        return text, 0
    out = _BRACKETED_RE.sub("", text)
    out = _LIST_RE.sub("", out)
    out = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", out)
    out = _MULTI_SPACE_RE.sub(" ", out)
    out = _DOUBLE_PERIOD_RE.sub(".", out)
    return out.strip(), count


def strip_claim_labels(claims: list[dict]) -> tuple[list[dict], int]:
    """Strip labels from each claim's text. Returns (new claims, total labels removed)."""
    total = 0
    out: list[dict] = []
    for claim in claims:
        text, n = strip_labels(claim["text"])
        total += n
        out.append({**claim, "text": text} if n else claim)
    return out, total
