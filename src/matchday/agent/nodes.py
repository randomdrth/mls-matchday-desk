"""LangGraph node functions for the Matchday agent.

Design notes:
- Every node is an async function (the graph runs with asyncio).
- DataStore is passed via config["configurable"]["store"] so the agent layer
  does not import the data layer at module level.
- search_fn is passed via config["configurable"]["search_fn"]. In production
  this wraps the MCP stdio server; in tests it wraps the in-process helper.
  Signature: async (fixture_id: str, query: str, k: int) -> list[dict]
  (each dict is a Fact serialized via model_dump(mode="json")).
- LLM structured output uses with_structured_output(schema, include_raw=True)
  to capture usage metadata and detect parse failures.
- On a parse failure the node retries once with the validation error appended,
  then records a parse failure and falls back to a minimal value.
"""

from __future__ import annotations

import sys
import time
import zoneinfo
from datetime import datetime
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from matchday.agent.labels import strip_claim_labels, strip_labels
from matchday.agent.prompts import (
    DRAFT_SYSTEM,
    DRAFT_USER,
    PLAN_SYSTEM,
    PLAN_USER,
    REVISE_SYSTEM,
    REVISE_USER,
)
from matchday.agent.review import ReviewRequest, apply_review
from matchday.agent.state import AgentState, NotesDraft, PlanOutput, RevisionOutput
from matchday.tracking.runlog import (
    ClaimContent,
    ReviewRecord,
    RevisionAction,
    RoundCounts,
    write_feedback,
)

_NY = zoneinfo.ZoneInfo("America/New_York")


def _ts() -> str:
    return datetime.now(_NY).strftime("%H:%M:%S")


def _log(node: str, msg: str) -> None:
    print(f"[{_ts()}] [{node}] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _kickoff_ny(fixture: dict) -> str:
    """Format kickoff datetime in New York time for display."""
    from datetime import datetime

    dt_str = fixture.get("kickoff", "")
    try:
        dt = datetime.fromisoformat(dt_str)
        ny = dt.astimezone(_NY)
        return ny.strftime("%-m/%-d/%Y %-I:%M %p ET")
    except Exception:
        return dt_str


def _facts_block(facts: list[dict], label_map: dict[str, str]) -> str:
    """Format facts as a labeled block for the LLM prompt."""
    # Invert label_map to get fact_id -> label
    id_to_label = {v: k for k, v in label_map.items()}
    lines = []
    for f in facts:
        label = id_to_label.get(f["fact_id"], "?")
        qstr = ", ".join(f.get("qualifiers", []))
        lines.append(f"{label} [{f['fact_type']}; {qstr}]: {f['text']}")
    return "\n".join(lines)


def _usage_entry(node: str, raw_msg, extra: dict[str, Any]) -> list[dict[str, Any]]:
    """Token counts for one LLM call, from the raw AIMessage usage_metadata."""
    usage = getattr(raw_msg, "usage_metadata", None)
    if not usage:
        return []
    return [
        {
            "node": node,
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            **extra,
        }
    ]


def _add_timing(state: AgentState, node: str, elapsed: float) -> dict[str, float]:
    """Node timings with elapsed added, so nodes that run once per round accumulate."""
    timings = dict(state.get("node_timings") or {})
    timings[node] = round(timings.get(node, 0.0) + elapsed, 3)
    return timings


async def _invoke_structured(llm, schema, messages, state: AgentState, node: str, **usage_extra):
    """Call LLM with structured output; retry once on parse failure.

    Returns (parsed_object | None, state_update). parsed is None after two
    consecutive failures. The node must include state_update in its return value:
    LangGraph does not keep changes made to the state object inside a node.
    token_counts gets one entry per call, including a failed first attempt.
    """
    parse_failures = state.get("parse_failures", 0)
    structured = llm.with_structured_output(schema, include_raw=True)
    result = await structured.ainvoke(messages)
    raw = result.get("raw")
    parsed = result.get("parsed")
    err = result.get("parsing_error")
    usage = _usage_entry(node, raw, usage_extra)

    if err is not None or parsed is None:
        # Retry once with error appended
        retry_msg = HumanMessage(
            content=(
                f"Your previous response failed validation with this error:\n{err}\n"
                "Please return valid JSON matching the schema."
            )
        )
        result2 = await structured.ainvoke(messages + [retry_msg])
        usage += _usage_entry(node, result2.get("raw"), usage_extra)
        parsed = result2.get("parsed")
        if result2.get("parsing_error") is not None or parsed is None:
            parse_failures += 1
            parsed = None

    return parsed, {
        "token_counts": [*(state.get("token_counts") or []), *usage],
        "parse_failures": parse_failures,
    }


def _unique_claim_ids(claims: list[dict]) -> list[dict]:
    """Give every claim its own non-blank id. Ids that are already unique do not change.

    Models sometimes repeat an id or leave it blank. Verification, revision and
    rendering all look claims up by id.
    """
    taken = {c["claim_id"] for c in claims}
    seen: set[str] = set()
    out = []
    for i, claim in enumerate(claims, start=1):
        cid = claim["claim_id"]
        if not cid.strip() or cid in seen:
            base = cid if cid.strip() else f"C{i}"
            cid, n = base, 2
            while cid in taken:
                cid, n = f"{base}-{n}", n + 1
            taken.add(cid)
        seen.add(cid)
        out.append({**claim, "claim_id": cid})
    return out


def _remove_duplicates(
    claims: list[dict], verified_ids: frozenset[str] = frozenset()
) -> tuple[list[dict], dict[str, str]]:
    """Keep one claim per text, ignoring case, whitespace and a trailing period.

    The first occurrence is kept, unless a later one is in verified_ids: a claim that
    was already verified beats a reworded copy. Kept claims do not change or move.
    Returns the kept claims and {removed claim_id: kept claim_id}. Ids must be unique.
    """

    def key(claim: dict) -> str:
        return " ".join(claim["text"].split()).rstrip(" .").casefold()

    winner: dict[str, str] = {}
    for claim in sorted(claims, key=lambda c: c["claim_id"] not in verified_ids):
        winner.setdefault(key(claim), claim["claim_id"])
    kept = [c for c in claims if winner[key(c)] == c["claim_id"]]
    removed = {c["claim_id"]: winner[key(c)] for c in claims if winner[key(c)] != c["claim_id"]}
    return kept, removed


# ---------------------------------------------------------------------------
# Node: load_fixture
# ---------------------------------------------------------------------------


async def load_fixture(state: AgentState, config: RunnableConfig) -> dict:
    """Load fixture metadata from the DataStore.

    Expects config["configurable"]["store"] to be a DataStore instance.
    """
    _log("load_fixture", "start")
    t0 = time.monotonic()
    store = config["configurable"]["store"]
    from matchday.data.asof import get_fixture

    fixture = get_fixture(store, state["fixture_id"])
    elapsed = round(time.monotonic() - t0, 3)
    _log("load_fixture", f"done in {elapsed}s")
    result = {
        "fixture": fixture.model_dump(mode="json"),
        "node_timings": dict(state.get("node_timings") or {}),
    }
    result["node_timings"]["load_fixture"] = elapsed
    return result


# ---------------------------------------------------------------------------
# Node: plan
# ---------------------------------------------------------------------------


async def plan(state: AgentState, config: RunnableConfig) -> dict:
    """LLM: generate 3–5 research angles for the fixture."""
    _log("plan", "start (LLM call)")
    t0 = time.monotonic()
    llm = config["configurable"]["llm"]
    fixture = state["fixture"]
    team_names = config["configurable"].get("team_names", {})

    home_name = team_names.get(fixture["home_team_id"], fixture["home_team_id"])
    away_name = team_names.get(fixture["away_team_id"], fixture["away_team_id"])
    knockout_note = " (playoff)" if fixture.get("knockout_game") else ""

    messages = [
        SystemMessage(content=PLAN_SYSTEM),
        HumanMessage(
            content=PLAN_USER.format(
                home_team=home_name,
                away_team=away_name,
                kickoff=_kickoff_ny(fixture),
                season_name=fixture.get("season_name", ""),
                knockout_note=knockout_note,
            )
        ),
    ]

    parsed, llm_update = await _invoke_structured(llm, PlanOutput, messages, state, "plan")

    if parsed is None:
        # Fallback: minimal angles
        angles = [
            {"fact_type": "TEAM_FORM", "query": "recent form"},
            {"fact_type": "HEAD_TO_HEAD", "query": "head to head record"},
            {"fact_type": "SEASON_RANK", "query": "standings"},
        ]
    else:
        angles = [a.model_dump() for a in parsed.angles[:5]]

    elapsed = round(time.monotonic() - t0, 3)
    _log("plan", f"done in {elapsed}s -- {len(angles)} angles")
    timings = dict(state.get("node_timings") or {})
    timings["plan"] = elapsed
    return {"angles": angles, "node_timings": timings, **llm_update}


# ---------------------------------------------------------------------------
# Node: retrieve
# ---------------------------------------------------------------------------


async def retrieve(state: AgentState, config: RunnableConfig) -> dict:
    """Call search_fn per angle, dedupe, cap at 40, prepend F0 (fixture context).

    Label map: F0 = fixture context fact, F1..Fn = retrieved storyline facts.
    """
    _log("retrieve", "start")
    t0 = time.monotonic()
    search_fn = config["configurable"]["search_fn"]
    fixture_id = state["fixture_id"]
    angles = state.get("angles") or []

    seen_ids: set[str] = set()
    storyline_facts: list[dict] = []

    for angle in angles:
        query = angle.get("query", "")
        results = await search_fn(fixture_id, query, 10)
        for f in results:
            fid = f["fact_id"]
            if fid not in seen_ids and len(storyline_facts) < 40:
                seen_ids.add(fid)
                storyline_facts.append(f)

    # Guard: stop if no facts were retrieved
    if not storyline_facts:
        elapsed = round(time.monotonic() - t0, 3)
        _log("retrieve", f"done in {elapsed}s -- 0 facts; stopping")
        timings = dict(state.get("node_timings") or {})
        timings["retrieve"] = elapsed
        return {
            "retrieved_facts": [],
            "label_map": {},
            "node_timings": timings,
            "error": (
                f"No facts retrieved for fixture {fixture_id}. "
                "Cannot draft notes without data. "
                "Check that the fixture exists and facts have been built."
            ),
        }

    # Build F0 fixture context fact
    from matchday.data.asof import get_fixture as _get_fixture
    from matchday.verify.fixture_context import make_fixture_context_fact

    store = config["configurable"].get("store")
    team_names = config["configurable"].get("team_names", {})
    fixture_obj = _get_fixture(store, fixture_id)
    f0 = make_fixture_context_fact(fixture_obj, team_names)
    f0_dict = f0.model_dump(mode="json")

    # Prepend F0; assign labels F0, F1, F2, ...
    facts_ordered = [f0_dict] + storyline_facts
    label_map: dict[str, str] = {"F0": f0_dict["fact_id"]}
    for i, f in enumerate(storyline_facts, start=1):
        label_map[f"F{i}"] = f["fact_id"]

    elapsed = round(time.monotonic() - t0, 3)
    _log(
        "retrieve",
        f"done in {elapsed}s -- {len(facts_ordered)} facts "
        f"({len(storyline_facts)} storyline + F0), {len(label_map)} labels",
    )
    timings = dict(state.get("node_timings") or {})
    timings["retrieve"] = elapsed
    return {
        "retrieved_facts": facts_ordered,
        "label_map": label_map,
        "node_timings": timings,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Node: draft
# ---------------------------------------------------------------------------


async def draft(state: AgentState, config: RunnableConfig) -> dict:
    """LLM: draft NotesDraft with 8–15 claims citing fact labels.

    After drafting, map label refs (F1, F3...) back to full fact_ids.
    Unknown labels are kept as-is so the verifier can flag them later.
    Fact labels copied into claim text are stripped and counted, then
    duplicate claims are removed and counted.
    """
    _log("draft", "start (LLM call)")
    t0 = time.monotonic()
    llm = config["configurable"]["llm"]
    fixture = state["fixture"]
    team_names = config["configurable"].get("team_names", {})

    home_name = team_names.get(fixture["home_team_id"], fixture["home_team_id"])
    away_name = team_names.get(fixture["away_team_id"], fixture["away_team_id"])

    facts = state.get("retrieved_facts") or []
    label_map = state.get("label_map") or {}

    facts_block = _facts_block(facts, label_map)

    messages = [
        SystemMessage(content=DRAFT_SYSTEM),
        HumanMessage(
            content=DRAFT_USER.format(
                home_team=home_name,
                away_team=away_name,
                kickoff=_kickoff_ny(fixture),
                fixture_id=state["fixture_id"],
                facts_block=facts_block,
            )
        ),
    ]

    parsed, llm_update = await _invoke_structured(llm, NotesDraft, messages, state, "draft")

    if parsed is None:
        claims = []  # fallback: empty draft
    else:
        # Map label refs to full fact_ids; keep unknowns as-is
        claims = []
        for claim in parsed.claims:
            mapped_ids = [label_map.get(fid, fid) for fid in claim.fact_ids]
            claims.append(claim.model_copy(update={"fact_ids": mapped_ids}).model_dump())
    claims, n_labels = strip_claim_labels(claims)
    claims, duplicates = _remove_duplicates(_unique_claim_ids(claims))
    draft_dict = {"fixture_id": state["fixture_id"], "claims": claims}

    elapsed = round(time.monotonic() - t0, 3)
    _log(
        "draft",
        f"done in {elapsed}s -- {len(claims)} claims, {len(duplicates)} duplicates, "
        f"{n_labels} labels stripped",
    )
    timings = dict(state.get("node_timings") or {})
    timings["draft"] = elapsed
    return {
        "draft": draft_dict,
        "duplicates_removed": [len(duplicates)],
        "labels_stripped": [n_labels],
        "node_timings": timings,
        **llm_update,
    }


# ---------------------------------------------------------------------------
# Nodes: verify, revise, human_review
# ---------------------------------------------------------------------------


async def verify(state: AgentState, config: RunnableConfig) -> dict:
    """Verify each claim against its cited facts and the fixture.

    Runs once on the draft and once after each revise round. Adds one entry to
    round_counts and fills status_after on that round's revisions.
    """
    _log("verify", "start")
    t0 = time.monotonic()

    from matchday.verify.verifier import verify_claims

    draft_data = state.get("draft") or {"fixture_id": state["fixture_id"], "claims": []}
    claims = draft_data.get("claims", [])
    retrieved_facts = state.get("retrieved_facts") or []
    fixture = state.get("fixture") or {}
    store = config["configurable"].get("store")

    results = verify_claims(claims, retrieved_facts, fixture, store=store)

    elapsed = round(time.monotonic() - t0, 3)
    n_ok = sum(1 for r in results if r.status.value == "VERIFIED")
    n_fail = sum(1 for r in results if r.status.value == "FAILED")
    n_uns = sum(1 for r in results if r.status.value == "UNSUPPORTED")
    _log("verify", f"done in {elapsed}s -- verified={n_ok} failed={n_fail} unsupported={n_uns}")

    round_no = state.get("revise_count", 0)
    counts = RoundCounts(round=round_no, verified=n_ok, failed=n_fail, unsupported=n_uns)
    status = {r.claim_id: r.status.value for r in results}
    revisions = [
        {**r, "status_after": status.get(r["claim_id"])}
        if r["round"] == round_no and r["action"] not in ("drop", "ignored")
        else r
        for r in state.get("revisions") or []
    ]
    return {
        "verification": [r.model_dump(mode="json") for r in results],
        "round_counts": [*(state.get("round_counts") or []), counts.model_dump()],
        "revisions": revisions,
        "node_timings": _add_timing(state, "verify", elapsed),
    }


def _rejected_claims_block(
    claims: list[dict], results: dict[str, dict], label_map: dict[str, str]
) -> str:
    """Format rejected claims with their reasons, citing facts by label."""
    id_to_label = {v: k for k, v in label_map.items()}
    blocks = []
    for c in claims:
        cites = ", ".join(id_to_label.get(fid, fid) for fid in c["fact_ids"]) or "none"
        result = results[c["claim_id"]]
        errors = ", ".join(result["error_types"])
        blocks.append(
            f"claim_id: {c['claim_id']}\n"
            f"text: {c['text']}\n"
            f"fact_ids: {cites}\n"
            f"rejected because: {errors}: {result['reason']}"
        )
    return "\n\n".join(blocks)


async def revise(state: AgentState, config: RunnableConfig) -> dict:
    """LLM: fix or drop each claim that is not VERIFIED.

    The model sees only the rejected claims and the labeled facts. Verified claims
    are never sent, and code applies the result, so they cannot change. A rejected
    claim leaves the draft only when the model drops it or it duplicates another claim.
    Both are recorded, and a duplicate does not count as a drop.
    """
    round_no = state.get("revise_count", 0) + 1
    _log("revise", f"start round {round_no} (LLM call)")
    t0 = time.monotonic()
    llm = config["configurable"]["llm"]
    team_names = config["configurable"].get("team_names", {})
    fixture = state["fixture"]
    label_map = state.get("label_map") or {}

    results = {r["claim_id"]: r for r in state["verification"]}
    claims = state["draft"]["claims"]
    rejected = {c["claim_id"]: c for c in claims if results[c["claim_id"]]["status"] != "VERIFIED"}

    messages = [
        SystemMessage(content=REVISE_SYSTEM),
        HumanMessage(
            content=REVISE_USER.format(
                home_team=team_names.get(fixture["home_team_id"], fixture["home_team_id"]),
                away_team=team_names.get(fixture["away_team_id"], fixture["away_team_id"]),
                kickoff=_kickoff_ny(fixture),
                facts_block=_facts_block(state.get("retrieved_facts") or [], label_map),
                rejected_claims=_rejected_claims_block(list(rejected.values()), results, label_map),
            )
        ),
    ]
    parsed, llm_update = await _invoke_structured(
        llm, RevisionOutput, messages, state, "revise", round=round_no
    )

    # First entry per sent claim wins; anything else is recorded but not applied.
    # Labels are stripped from applied fixes only; the count covers those.
    decisions: dict[str, tuple[str, ClaimContent]] = {}
    actions: list[RevisionAction] = []
    n_labels = 0
    for rev in parsed.revisions if parsed else []:
        content = ClaimContent(
            text=rev.text, fact_ids=[label_map.get(fid, fid) for fid in rev.fact_ids]
        )
        if rev.claim_id in rejected and rev.claim_id not in decisions:
            if rev.action == "fix":
                text, n = strip_labels(content.text)
                n_labels += n
                content = content.model_copy(update={"text": text})
            decisions[rev.claim_id] = (rev.action, content)
        else:
            actions.append(
                RevisionAction(
                    round=round_no,
                    claim_id=rev.claim_id,
                    action="ignored",
                    before=None,
                    after=content if rev.action == "fix" else None,
                    status_before=results.get(rev.claim_id, {}).get("status"),
                    status_after=None,
                )
            )

    new_claims: list[dict] = []
    changed = False
    for claim in claims:
        cid = claim["claim_id"]
        if cid not in rejected:
            new_claims.append(claim)
            continue
        before = ClaimContent(text=claim["text"], fact_ids=claim["fact_ids"])
        no_decision = ("parse_failure" if parsed is None else "no_response", before)
        action, content = decisions.get(cid, no_decision)
        after = None if action == "drop" else content
        if after is not None:
            new_claims.append({**claim, **after.model_dump()})
        changed = changed or after != before
        actions.append(
            RevisionAction(
                round=round_no,
                claim_id=cid,
                action=action,
                before=before,
                after=after,
                status_before=results[cid]["status"],
                reason_before=results[cid]["reason"],
                status_after=None,  # filled by the next verify
            )
        )

    n_drop = len(claims) - len(new_claims)
    verified_ids = frozenset(c["claim_id"] for c in claims if c["claim_id"] not in rejected)
    new_claims, duplicates = _remove_duplicates(new_claims, verified_ids)
    for a in actions:
        if a.action != "ignored":
            a.duplicate_of = duplicates.get(a.claim_id)

    elapsed = round(time.monotonic() - t0, 3)
    _log(
        "revise",
        f"round {round_no} done in {elapsed}s -- sent={len(rejected)} dropped={n_drop} "
        f"duplicates={len(duplicates)} labels={n_labels} changed={changed}"
        + (" (parse failure)" if parsed is None else ""),
    )
    return {
        "draft": {**state["draft"], "claims": new_claims},
        "revise_count": round_no,
        "revise_changed": changed,
        "duplicates_removed": [*(state.get("duplicates_removed") or []), len(duplicates)],
        "labels_stripped": [*(state.get("labels_stripped") or []), n_labels],
        "revisions": [*(state.get("revisions") or []), *(a.model_dump() for a in actions)],
        "node_timings": _add_timing(state, "revise", elapsed),
        **llm_update,
    }


async def human_review(state: AgentState, config: RunnableConfig) -> dict:
    """Wait for a reviewer, then apply their edits, drops and decision.

    The interrupt is resumed with a serialized ReviewRequest. On resume LangGraph runs
    this node again from the top, so nothing before the interrupt may have side effects.
    Without a decision the graph returns here and waits again.
    """
    if not state.get("review_enabled"):
        return {"review": ReviewRecord(outcome="skipped").model_dump()}
    request = ReviewRequest.model_validate(interrupt({"run_id": state["run_id"]}))
    update, rows = apply_review(state, request, config["configurable"].get("store"))
    write_feedback(rows, config["configurable"]["runs_dir"])
    _log("human_review", f"{update['review']['outcome'] or 'awaiting review'}")
    return update


# ---------------------------------------------------------------------------
# Node: finalize
# ---------------------------------------------------------------------------


async def finalize(state: AgentState, config: RunnableConfig) -> dict:
    """Render Markdown notes and write the run log to runs/.

    A rejected run is logged but has no final notes.
    """
    _log("finalize", "start")
    t0 = time.monotonic()

    fixture = state.get("fixture") or {}
    team_names = config["configurable"].get("team_names", {})
    home_name = team_names.get(fixture.get("home_team_id", ""), fixture.get("home_team_id", ""))
    away_name = team_names.get(fixture.get("away_team_id", ""), fixture.get("away_team_id", ""))

    draft_data = state.get("draft") or {"fixture_id": state["fixture_id"], "claims": []}
    claims = draft_data.get("claims", [])

    # Build Markdown
    lines = [
        f"# {home_name} vs {away_name}",
        f"**{_kickoff_ny(fixture)}**",
        f"*Run: {state['run_id']} | Model: {state['model_role']}*",
        "",
    ]

    sections = ["headline", "form", "head_to_head", "players", "context"]
    section_labels = {
        "headline": "## Headline",
        "form": "## Form",
        "head_to_head": "## Head to Head",
        "players": "## Players",
        "context": "## Context",
    }

    # Build verification lookup
    verification = state.get("verification") or []
    verify_map: dict[str, dict] = {r["claim_id"]: r for r in verification}
    review = state.get("review") or {}
    overridden = set(review.get("overridden", []))

    for section in sections:
        section_claims = [c for c in claims if c.get("section") == section]
        if not section_claims:
            continue
        lines.append(section_labels[section])
        for c in section_claims:
            cites = ", ".join(c.get("fact_ids", []))
            cite_str = f" *[{cites}]*" if cites else ""
            vr = verify_map.get(c.get("claim_id", ""), {})
            status = vr.get("status", "")
            if status == "VERIFIED":
                badge = " [VERIFIED]"
            elif status == "FAILED":
                badge = f" [FAILED: {vr.get('reason', '')}]"
            elif status == "UNSUPPORTED":
                badge = " [UNSUPPORTED]"
            else:
                badge = ""
            if c["claim_id"] in overridden:
                badge += " [approved by reviewer]"
            lines.append(f"- {c['text']}{cite_str}{badge}")
        lines.append("")

    final_notes = None if review.get("outcome") == "rejected" else "\n".join(lines)

    elapsed = round(time.monotonic() - t0, 3)
    _log("finalize", f"done in {elapsed}s")
    timings = dict(state.get("node_timings") or {})
    timings["finalize"] = elapsed

    # Write run log
    from pathlib import Path

    from matchday.tracking.runlog import FixtureHeader, RunRecord, write_run

    runs_dir = config["configurable"].get("runs_dir", Path("runs"))

    # Build fixture_header so the record is self-contained (SPEC 18 rule 4)
    kickoff_et_str = _kickoff_ny(fixture)
    fh = FixtureHeader(
        home_team_id=fixture.get("home_team_id", ""),
        home_team_name=home_name,
        away_team_id=fixture.get("away_team_id", ""),
        away_team_name=away_name,
        kickoff_utc=fixture.get("kickoff", ""),
        kickoff_et=kickoff_et_str,
        season_name=fixture.get("season_name", ""),
        knockout_game=bool(fixture.get("knockout_game", False)),
    )

    meta = {"think": False, "num_ctx": 8192, **(state.get("run_meta") or {})}
    record = RunRecord(
        **meta,
        run_id=state["run_id"],
        fixture_id=state["fixture_id"],
        model=state["model_role"],
        loop=state.get("loop", False),
        node_timings=timings,
        token_counts=state.get("token_counts") or [],
        parse_failures=state.get("parse_failures", 0),
        claims=claims,
        verification=state.get("verification") or [],
        retrieved_facts=state.get("retrieved_facts") or [],
        fixture_header=fh,
        max_revise_rounds=state.get("max_revise_rounds"),
        rounds_used=state.get("revise_count", 0),
        round_counts=state.get("round_counts") or [],
        revisions=state.get("revisions") or [],
        duplicates_removed=state.get("duplicates_removed"),
        labels_stripped=state.get("labels_stripped"),
        review=state.get("review"),
    )
    write_run(record, runs_dir)

    return {"final_notes": final_notes, "node_timings": timings}
