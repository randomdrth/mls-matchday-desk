"""Claim verifier: deterministic, code-only, no LLM.

For each claim, given its cited facts and the fixture:

  UNSUPPORTED       : claim has no fact_ids
  CITATION          : every fact_id exists in retrieved_facts
  RETRIEVAL_IRRELEVANT: every cited fact has at least one subject that is a
                        fixture team (direct or via co-subject)
  NUMBER            : every number in the claim matches a value or display in
                        the cited facts, after rounding to display precision
  NAME              : every team or player mentioned (lexicon from cache) is a
                        fixture entity or a subject of a cited fact
  CONTEXT           : (a) "all-time" always fails; (b) sole-position phrases
                        ("<league> leaders", "leads <league>", "top of <league>") fail when any
                        cited fact's display contains "tied"

Statuses: VERIFIED, FAILED (with error_types and reason), UNSUPPORTED.
"""

from __future__ import annotations

import re
import unicodedata

from matchday.config import settings
from matchday.verify.extract import extract_claim_numbers, extract_dates, extract_numbers
from matchday.verify.taxonomy import ClaimResult, ErrorType, VerifyStatus

# ---------------------------------------------------------------------------
# CONTEXT: sole-position patterns
# ---------------------------------------------------------------------------

_league = re.escape(settings.league_display_name)
_SOLE_POSITION_RE = re.compile(
    rf"\b{_league}\s+leaders?\b"
    rf"|\bleads\s+(?:the\s+)?{_league}\b"
    rf"|\btop\s+of\s+(?:the\s+)?{_league}\b",
    re.IGNORECASE,
)


def _is_sole_position_claim(text: str) -> bool:
    return bool(_SOLE_POSITION_RE.search(text))


def _cited_fact_has_tied(cited_facts: list[dict]) -> bool:
    """Return True if any cited fact's display values or qualifiers contain 'tied'."""
    for f in cited_facts:
        for v in f.get("display", {}).values():
            if isinstance(v, str) and "tied" in v.lower():
                return True
        for q in f.get("qualifiers", []):
            if "tied" in q.lower():
                return True
    return False


# ---------------------------------------------------------------------------
# NUMBER helpers
# ---------------------------------------------------------------------------


def _fact_supported_numbers(fact: dict) -> set[float]:
    """Collect all numeric values a fact supports (values dict + display strings)."""
    nums: set[float] = set()
    for v in fact.get("values", {}).values():
        if isinstance(v, (int, float)):
            nums.add(float(v))
        elif isinstance(v, str):
            nums.update(extract_numbers(v))
    for v in fact.get("display", {}).values():
        if isinstance(v, str):
            # Use extract_claim_numbers so spelled ordinals stored in display
            # (e.g. display["first_meeting"] = "first") are recognised.
            nums.update(extract_claim_numbers(v))
    return nums


def _fact_date_strings(fact: dict) -> set[str]:
    """Collect all date strings stored in a fact's values or display."""
    dates: set[str] = set()
    for v in fact.get("values", {}).values():
        if isinstance(v, str):
            for d in extract_dates(v):
                dates.add(d.lower())
    for v in fact.get("display", {}).values():
        if isinstance(v, str):
            for d in extract_dates(v):
                dates.add(d.lower())
    return dates


def _numbers_match(claim_num: float, supported: set[float]) -> bool:
    """Check if claim_num matches any supported number after rounding (0-2 dp)."""
    for prec in range(3):
        rounded = round(claim_num, prec)
        for sn in supported:
            if round(sn, prec) == rounded:
                return True
    return False


def _check_numbers(claim_text: str, cited_facts: list[dict]) -> tuple[bool, str]:
    """Return (passed, reason). passed=True means no NUMBER errors."""
    # Collect all supported numbers from cited facts
    supported: set[float] = set()
    fact_dates: set[str] = set()
    for f in cited_facts:
        supported.update(_fact_supported_numbers(f))
        fact_dates.update(_fact_date_strings(f))

    # Find date strings in claim; if they match a fact date, their contained
    # numbers are considered covered (don't double-count as free numbers)
    claim_dates = extract_dates(claim_text)
    covered_spans: list[tuple[int, int]] = []
    for cd in claim_dates:
        if cd.lower() in fact_dates:
            # Locate span(s) in claim_text
            for m in re.finditer(re.escape(cd), claim_text, re.IGNORECASE):
                covered_spans.append((m.start(), m.end()))
            # Date string matched a fact value; extract_numbers on date itself
            # would already be in supported via _fact_supported_numbers, so OK.

    # Remove covered date spans from claim text before number extraction
    scrubbed = list(claim_text)
    for start, end in covered_spans:
        for i in range(start, end):
            scrubbed[i] = " "
    scrubbed_text = "".join(scrubbed)

    claim_nums = extract_claim_numbers(scrubbed_text)

    unmatched = [n for n in claim_nums if not _numbers_match(n, supported)]
    if unmatched:
        return False, f"numbers not in cited facts: {sorted(unmatched)}"
    return True, ""


# ---------------------------------------------------------------------------
# RETRIEVAL_IRRELEVANT helpers
# ---------------------------------------------------------------------------


def _is_fact_relevant(fact: dict, home_id: str, away_id: str) -> bool:
    """A fact is relevant if any team subject is a fixture team."""
    fixture_ids = {home_id, away_id}
    for s in fact.get("subjects", []):
        if s.get("kind") == "team" and s.get("id") in fixture_ids:
            return True
    return False


# ---------------------------------------------------------------------------
# CONTEXT: qualifier group conflict detection
# ---------------------------------------------------------------------------

# Qualifier groups per SPEC 9.1.
# Each group defines keywords to look for in claim text and in fact qualifiers.
# A conflict is: claim text uses qualifier X from group G, AND the ONLY
# cited facts that have a qualifier from group G use a different value Y.
# (If no cited fact has any qualifier from group G, there is no conflict.)


def _check_context_qualifiers(
    claim_text: str,
    cited_facts: list[dict],
) -> tuple[bool, str]:
    """Check qualifier group conflicts between claim text and fact qualifiers.

    Groups (SPEC 9.1):
      location:  {home, away, road}
      window:    {last N, season, since YEAR}
      outcome:   {unbeaten, winless}  (mutually exclusive streaks)
      direction: {scored, conceded}

    Returns (passed, reason). passed=True means no CONTEXT errors.
    """
    # Gather all qualifier strings from cited facts, lowercase
    fact_quals: list[str] = []
    for f in cited_facts:
        for q in f.get("qualifiers", []):
            fact_quals.append(q.lower())

    if not fact_quals:
        return True, ""

    # ----- Location group: {home, away, road} -----
    claim_home = bool(re.search(r"\bhome\b", claim_text, re.IGNORECASE))
    claim_away = bool(re.search(r"\b(?:away|road)\b", claim_text, re.IGNORECASE))

    if claim_home and not claim_away:
        # At least one fact must have "home" qualifier; if only "away" is present, conflict
        has_home_qual = any(re.search(r"\bhome\b", q) for q in fact_quals)
        has_away_qual = any(re.search(r"\b(?:away|road)\b", q) for q in fact_quals)
        if has_away_qual and not has_home_qual:
            return False, "claim says 'home' but cited fact is for 'away'"

    if claim_away and not claim_home:
        has_home_qual = any(re.search(r"\bhome\b", q) for q in fact_quals)
        has_away_qual = any(re.search(r"\b(?:away|road)\b", q) for q in fact_quals)
        if has_home_qual and not has_away_qual:
            return False, "claim says 'away' but cited fact is for 'home'"

    # ----- Window group: {last N, season, since YEAR} -----
    claim_last_n = bool(re.search(r"\blast\s+\d+\b", claim_text, re.IGNORECASE))
    claim_season = bool(
        re.search(r"\bthis\s+season\b", claim_text, re.IGNORECASE)
        or re.search(r"\b\d{4}\s+season\b", claim_text, re.IGNORECASE)
    )
    claim_since = bool(re.search(r"\bsince\s+\d{4}\b", claim_text, re.IGNORECASE))

    # Window group: only flag pure-season or pure-since claims against last-N facts.
    # "last 5 matches this season" combines both qualifiers and is NOT a conflict.

    if claim_season and not claim_last_n:
        has_last_n_qual = any(re.search(r"\blast\s+\d+\b", q) for q in fact_quals)
        has_season_qual = any(
            re.search(r"\b\d{4}\s+season\b", q) or q == "regular season" for q in fact_quals
        )
        # Only flag if ALL cited facts are last-N-scoped (none have a season qualifier)
        if has_last_n_qual and not has_season_qual:
            return False, "claim uses season window but cited fact is for 'last N'"

    if claim_since and not claim_last_n:
        has_last_n_qual = any(re.search(r"\blast\s+\d+\b", q) for q in fact_quals)
        has_since_qual = any(re.search(r"\bsince\b", q) for q in fact_quals)
        if has_last_n_qual and not has_since_qual:
            return False, "claim uses 'since YEAR' scope but cited fact is for 'last N'"

    # ----- Outcome group: {unbeaten, winless} -----
    # Flag only when no cited fact supports the claimed outcome type.
    # A team can be simultaneously unbeaten and winless (all draws), so the
    # presence of a "winless run" fact does NOT contradict "unbeaten" when
    # there is also an "unbeaten run" fact.  Subject-scoping is NOT applied
    # here; see evals/MUTATIONS.md for the documented limitation.
    claim_unbeaten = bool(re.search(r"\bunbeaten\b", claim_text, re.IGNORECASE))
    claim_winless = bool(re.search(r"\bwinless\b", claim_text, re.IGNORECASE))

    if claim_unbeaten:
        has_unbeaten_support = any(q in ("unbeaten run", "winning streak") for q in fact_quals)
        if any("winless" in q for q in fact_quals) and not has_unbeaten_support:
            return False, "claim says 'unbeaten' but cited fact is for a 'winless' run"
    if claim_winless:
        has_winless_support = any("winless" in q for q in fact_quals)
        if (
            any(q in ("winning streak", "unbeaten run") for q in fact_quals)
            and not has_winless_support
        ):
            return False, "claim says 'winless' but cited fact is for a winning/unbeaten run"

    # ----- Direction group: {scored, conceded} -----
    # Applies when fact qualifiers explicitly distinguish direction (rare with current generators).
    claim_scored = bool(re.search(r"\bscored\b", claim_text, re.IGNORECASE))
    claim_conceded = bool(re.search(r"\bconceded\b", claim_text, re.IGNORECASE))

    if claim_scored and not claim_conceded:
        if any("conceded" in q and "scored" not in q for q in fact_quals):
            return False, "claim says 'scored' but cited fact is for 'conceded'"
    if claim_conceded and not claim_scored:
        if any("scored" in q and "conceded" not in q for q in fact_quals):
            return False, "claim says 'conceded' but cited fact is for 'scored'"

    return True, ""


# ---------------------------------------------------------------------------
# NAME helpers
# ---------------------------------------------------------------------------


def _normalize(s: str) -> str:
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower().strip()


def _build_name_lexicon(store) -> list[tuple[str, str, str]]:
    """Return [(name, kind, entity_id)] for all teams and players in the cache.

    Entries where the same normalized name maps to more than one entity_id
    are removed: they are ambiguous short names (e.g. "New York" matches
    both NYCFC and RBNY) and would produce false NAME flags.
    """
    if store is None:
        return []
    entries: list[tuple[str, str, str]] = []
    team_name_to_id: dict[str, str] = {}
    for row in store.teams.iter_rows(named=True):
        tid = row["team_id"]
        for field in ("team_name", "team_short_name", "team_abbreviation"):
            val = row.get(field, "")
            if val and len(val) >= 2:
                entries.append((val, "team", tid))
        team_name_to_id[row["team_name"]] = tid

    # Add aliases from entities module
    try:
        from matchday.data.entities import TEAM_ALIASES

        for alias, canonical in TEAM_ALIASES.items():
            if canonical in team_name_to_id:
                entries.append((alias, "team", team_name_to_id[canonical]))
    except ImportError:
        pass

    # Players (full name only; require >= 4 chars to avoid common words)
    for row in store.players.iter_rows(named=True):
        name = row.get("player_name", "")
        if name and len(name) >= 4:
            entries.append((name, "player", row["player_id"]))

    # Remove entries where the normalized name is shared by >1 entity_id.
    # (e.g. "New York" is team_short_name for both NYCFC and RBNY.)
    norm_to_ids: dict[str, set[str]] = {}
    for name, kind, eid in entries:
        key = _normalize(name)
        norm_to_ids.setdefault(key, set()).add(eid)
    entries = [
        (name, kind, eid) for name, kind, eid in entries if len(norm_to_ids[_normalize(name)]) == 1
    ]

    return entries


def _check_names(
    claim_text: str,
    cited_facts: list[dict],
    fixture: dict,
    store,
) -> tuple[bool, str]:
    """Return (passed, reason). passed=True means no NAME errors.

    Uses a greedy longest-match scan: lexicon entries are tried longest-first;
    once a span is matched, shorter entries cannot fire at overlapping positions.
    This prevents "New York City FC" being consumed as a fixture-team match and
    then "New York" re-firing on the same span.
    """
    lexicon = _build_name_lexicon(store)
    if not lexicon:
        return True, ""

    fixture_team_ids = {fixture.get("home_team_id"), fixture.get("away_team_id")}

    # Build cited subject set
    cited_subject_ids: set[str] = set()
    for f in cited_facts:
        for s in f.get("subjects", []):
            cited_subject_ids.add(s.get("id", ""))

    # Sort lexicon longest-name-first for greedy matching
    lexicon_sorted = sorted(lexicon, key=lambda x: -len(x[0]))

    # Track character positions already consumed by a valid match
    consumed: set[int] = set()
    invalid: list[str] = []

    for name, kind, eid in lexicon_sorted:
        if len(name) < 2:
            continue
        pattern = re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE)
        for m in pattern.finditer(claim_text):
            span = set(range(m.start(), m.end()))
            if span & consumed:
                continue  # overlaps an already-consumed span; skip
            # Determine whether this match is valid
            is_valid = (kind == "team" and eid in fixture_team_ids) or (eid in cited_subject_ids)
            if is_valid:
                consumed.update(span)
            else:
                invalid.append(name)
                consumed.update(span)  # consume even invalid matches to prevent re-fire

    if invalid:
        return (
            False,
            f"names not tied to fixture: {sorted(set(invalid), key=len, reverse=True)[:3]}",
        )
    return True, ""


# ---------------------------------------------------------------------------
# Main verifier
# ---------------------------------------------------------------------------


def verify_claims(
    claims: list[dict],
    retrieved_facts: list[dict],
    fixture: dict,
    store=None,
) -> list[ClaimResult]:
    """Verify each claim against its cited facts and the fixture.

    Args:
        claims: Serialized Claim objects from NotesDraft.
        retrieved_facts: All facts available for this run (includes F0).
        fixture: Serialized Fixture (game_id, home_team_id, away_team_id, ...).
        store: Optional DataStore for NAME lexicon. Pass None to skip NAME check.

    Returns one ClaimResult per claim.
    """
    facts_by_id: dict[str, dict] = {f["fact_id"]: f for f in retrieved_facts}
    home_id = fixture.get("home_team_id", "")
    away_id = fixture.get("away_team_id", "")

    results: list[ClaimResult] = []

    for claim in claims:
        cid = claim.get("claim_id", "")
        text = claim.get("text", "")
        fact_ids: list[str] = claim.get("fact_ids", [])

        # --- UNSUPPORTED ---
        if not fact_ids:
            results.append(
                ClaimResult(
                    claim_id=cid,
                    status=VerifyStatus.UNSUPPORTED,
                    error_types=[ErrorType.UNSUPPORTED],
                    reason="no fact citations",
                )
            )
            continue

        error_types: list[ErrorType] = []
        reasons: list[str] = []

        # --- CITATION ---
        invalid_ids = [fid for fid in fact_ids if fid not in facts_by_id]
        if invalid_ids:
            error_types.append(ErrorType.CITATION)
            reasons.append(f"unknown fact ids: {invalid_ids[:2]}")

        # Work with the subset of cited facts that exist
        cited_facts = [facts_by_id[fid] for fid in fact_ids if fid in facts_by_id]

        # --- RETRIEVAL_IRRELEVANT ---
        irrelevant = [
            f["fact_id"] for f in cited_facts if not _is_fact_relevant(f, home_id, away_id)
        ]
        if irrelevant:
            error_types.append(ErrorType.RETRIEVAL_IRRELEVANT)
            reasons.append(f"irrelevant facts: {[i.split(':')[1] for i in irrelevant[:2]]}")

        # --- NUMBER ---
        num_ok, num_reason = _check_numbers(text, cited_facts)
        if not num_ok:
            error_types.append(ErrorType.NUMBER)
            reasons.append(num_reason)

        # --- NAME ---
        name_ok, name_reason = _check_names(text, cited_facts, fixture, store)
        if not name_ok:
            error_types.append(ErrorType.NAME)
            reasons.append(name_reason)

        # --- CONTEXT ---
        ctx_reasons: list[str] = []
        if re.search(r"\ball[-\s]time\b", text, re.IGNORECASE):
            error_types.append(ErrorType.CONTEXT)
            ctx_reasons.append("all-time is forbidden; data starts 2013")
        if _is_sole_position_claim(text) and _cited_fact_has_tied(cited_facts):
            if ErrorType.CONTEXT not in error_types:
                error_types.append(ErrorType.CONTEXT)
            ctx_reasons.append("sole-position claim but cited fact shows tied")
        ctx_qual_ok, ctx_qual_reason = _check_context_qualifiers(text, cited_facts)
        if not ctx_qual_ok:
            if ErrorType.CONTEXT not in error_types:
                error_types.append(ErrorType.CONTEXT)
            ctx_reasons.append(ctx_qual_reason)
        reasons.extend(ctx_reasons)

        if error_types:
            results.append(
                ClaimResult(
                    claim_id=cid,
                    status=VerifyStatus.FAILED,
                    error_types=error_types,
                    reason="; ".join(reasons),
                )
            )
        else:
            results.append(
                ClaimResult(
                    claim_id=cid,
                    status=VerifyStatus.VERIFIED,
                )
            )

    return results
