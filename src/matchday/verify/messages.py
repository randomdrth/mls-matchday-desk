"""Plain-language checker messages (English).

The verifier writes short technical reasons, joined with "; " when a claim fails more than
one check. This module turns them into sentences a non-engineer can read. Every reason the
verifier can write has a rule here; tests/test_site.py fails if one is missing.

Reasons are parsed by matching known patterns in order, not by splitting on "; ", because
one reason ("all-time is forbidden; data starts 2013") contains "; " itself.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from dataclasses import dataclass


class UnmappedReason(ValueError):
    """A checker reason with no plain-language rule."""


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _list(m: re.Match[str]) -> list:
    return list(ast.literal_eval(m.group("list")))


def _numbers(m: re.Match[str]) -> str:
    nums = [_num(x) for x in _list(m)]
    verb = "doesn't" if len(nums) == 1 else "don't"
    return f"{_join(nums)} {verb} appear in the cited facts"


def _names(m: re.Match[str]) -> str:
    names = [f"'{n}'" for n in _list(m)]
    if len(names) == 1:
        return f"{names[0]} isn't a team or player in this match"
    return f"{_join(names)} aren't teams or players in this match"


@dataclass(frozen=True)
class Rule:
    prefix: str  # literal start of the verifier's reason string
    pattern: str  # regex for the whole reason, matched at the current position
    plain: Callable[[re.Match[str]], str]


_LIST = r"(?P<list>\[[^\]]*\])"


def _fixed(text: str) -> Callable[[re.Match[str]], str]:
    return lambda m: text


RULES: list[Rule] = [
    Rule("numbers not in cited facts: ", r"numbers not in cited facts: " + _LIST, _numbers),
    Rule("names not tied to fixture: ", r"names not tied to fixture: " + _LIST, _names),
    Rule("no fact citations", r"no fact citations", _fixed("The claim cites no facts")),
    Rule(
        "unknown fact ids: ",
        r"unknown fact ids: " + _LIST,
        _fixed("It cites a fact that was not retrieved for this match"),
    ),
    Rule(
        "irrelevant facts: ",
        r"irrelevant facts: " + _LIST,
        _fixed("It cites a fact about neither team in this match"),
    ),
    Rule(
        "all-time is forbidden; data starts 2013",
        r"all-time is forbidden; data starts 2013",
        _fixed('It says "all-time", but the data only goes back to 2013'),
    ),
    Rule(
        "sole-position claim but cited fact shows tied",
        r"sole-position claim but cited fact shows tied",
        _fixed("It says the team holds a place alone, but the cited fact shows a tie"),
    ),
    Rule(
        "claim says 'home' but cited fact is for 'away'",
        r"claim says 'home' but cited fact is for 'away'",
        _fixed("It says home, but the cited fact is an away record"),
    ),
    Rule(
        "claim says 'away' but cited fact is for 'home'",
        r"claim says 'away' but cited fact is for 'home'",
        _fixed("It says away, but the cited fact is a home record"),
    ),
    Rule(
        "claim uses season window but cited fact is for 'last N'",
        r"claim uses season window but cited fact is for 'last N'",
        _fixed("It talks about the season, but the cited fact covers only recent matches"),
    ),
    Rule(
        "claim uses 'since YEAR' scope but cited fact is for 'last N'",
        r"claim uses 'since YEAR' scope but cited fact is for 'last N'",
        _fixed('It says "since" a year, but the cited fact covers only recent matches'),
    ),
    Rule(
        "claim says 'unbeaten' but cited fact is for a 'winless' run",
        r"claim says 'unbeaten' but cited fact is for a 'winless' run",
        _fixed("It says unbeaten, but the cited fact is a winless run"),
    ),
    Rule(
        "claim says 'winless' but cited fact is for a winning/unbeaten run",
        r"claim says 'winless' but cited fact is for a winning/unbeaten run",
        _fixed("It says winless, but the cited fact is a winning or unbeaten run"),
    ),
    Rule(
        "claim says 'scored' but cited fact is for 'conceded'",
        r"claim says 'scored' but cited fact is for 'conceded'",
        _fixed("It says scored, but the cited fact counts goals conceded"),
    ),
    Rule(
        "claim says 'conceded' but cited fact is for 'scored'",
        r"claim says 'conceded' but cited fact is for 'scored'",
        _fixed("It says conceded, but the cited fact counts goals scored"),
    ),
]

_COMPILED = [(re.compile(r.pattern), r) for r in RULES]


def plain_reasons(reason: str) -> list[str]:
    """Plain-language sentences for a raw checker reason. Raises UnmappedReason."""
    out: list[str] = []
    pos = 0
    s = reason.strip()
    while pos < len(s):
        for rx, rule in _COMPILED:
            m = rx.match(s, pos)
            if m:
                out.append(rule.plain(m))
                pos = m.end()
                if s.startswith("; ", pos):
                    pos += 2
                break
        else:
            raise UnmappedReason(f"no plain-language rule for checker reason: {s[pos:]!r}")
    return out


def plain_reason(reason: str) -> str:
    """One string: sentences joined, each ending with a period."""
    return " ".join(p + "." for p in plain_reasons(reason))
