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

from matchday.agent.prompts import (
    DRAFT_SYSTEM,
    DRAFT_USER,
    PLAN_SYSTEM,
    PLAN_USER,
)
from matchday.agent.state import AgentState, NotesDraft, PlanOutput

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


def _record_usage(state: AgentState, node: str, raw_msg) -> None:
    """Append token counts from raw AIMessage usage_metadata."""
    usage = getattr(raw_msg, "usage_metadata", None)
    if usage:
        state["token_counts"].append(
            {
                "node": node,
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
            }
        )


async def _invoke_structured(llm, schema, messages, state: AgentState, node: str):
    """Call LLM with structured output; retry once on parse failure.

    Returns (parsed_object | None, raw_msg).
    Sets state["parse_failures"] += 1 on two consecutive failures.
    """
    structured = llm.with_structured_output(schema, include_raw=True)
    result = await structured.ainvoke(messages)
    raw = result.get("raw")
    parsed = result.get("parsed")
    err = result.get("parsing_error")

    if err is not None or parsed is None:
        # Retry once with error appended
        retry_msg = HumanMessage(
            content=(
                f"Your previous response failed validation with this error:\n{err}\n"
                "Please return valid JSON matching the schema."
            )
        )
        result2 = await structured.ainvoke(messages + [retry_msg])
        raw = result2.get("raw")
        parsed = result2.get("parsed")
        if result2.get("parsing_error") is not None or parsed is None:
            state["parse_failures"] = state.get("parse_failures", 0) + 1
            parsed = None

    if raw:
        _record_usage(state, node, raw)
    return parsed, raw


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

    parsed, raw = await _invoke_structured(llm, PlanOutput, messages, state, "plan")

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
    return {"angles": angles, "node_timings": timings}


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

    parsed, raw = await _invoke_structured(llm, NotesDraft, messages, state, "draft")

    if parsed is None:
        # Fallback minimal draft
        draft_dict: dict[str, Any] = {
            "fixture_id": state["fixture_id"],
            "claims": [],
        }
    else:
        # Map label refs to full fact_ids; keep unknowns as-is
        claims = []
        for claim in parsed.claims:
            mapped_ids = [label_map.get(fid, fid) for fid in claim.fact_ids]
            claims.append(claim.model_copy(update={"fact_ids": mapped_ids}).model_dump())
        draft_dict = {
            "fixture_id": state["fixture_id"],
            "claims": claims,
        }

    elapsed = round(time.monotonic() - t0, 3)
    _log("draft", f"done in {elapsed}s -- {len(draft_dict.get('claims', []))} claims")
    timings = dict(state.get("node_timings") or {})
    timings["draft"] = elapsed
    return {"draft": draft_dict, "node_timings": timings}


# ---------------------------------------------------------------------------
# Passthrough nodes (filled in step 6 / step 9)
# ---------------------------------------------------------------------------


async def verify(state: AgentState, config: RunnableConfig) -> dict:
    """Verify each claim against its cited facts and the fixture."""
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

    timings = dict(state.get("node_timings") or {})
    timings["verify"] = elapsed
    return {
        "verification": [r.model_dump() for r in results],
        "node_timings": timings,
    }


async def revise(state: AgentState, config: RunnableConfig) -> dict:
    """Passthrough: will be implemented in step 6."""
    _log("revise", "passthrough")
    return {"revise_count": state.get("revise_count", 0) + 1}


async def human_review(state: AgentState, config: RunnableConfig) -> dict:
    """Passthrough interrupt point: will be wired in step 9.

    For now, auto-approves when reached.
    """
    _log("human_review", "passthrough (auto-approve)")
    return {}


# ---------------------------------------------------------------------------
# Node: finalize
# ---------------------------------------------------------------------------


async def finalize(state: AgentState, config: RunnableConfig) -> dict:
    """Render Markdown notes and write the run log to runs/."""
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
            lines.append(f"- {c['text']}{cite_str}{badge}")
        lines.append("")

    final_notes = "\n".join(lines)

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

    record = RunRecord(
        run_id=state["run_id"],
        fixture_id=state["fixture_id"],
        model=state["model_role"],
        think=config["configurable"].get("think", False),
        num_ctx=config["configurable"].get("num_ctx", 8192),
        loop=state.get("loop", False),
        node_timings=timings,
        token_counts=state.get("token_counts") or [],
        parse_failures=state.get("parse_failures", 0),
        claims=claims,
        verification=state.get("verification") or [],
        retrieved_facts=state.get("retrieved_facts") or [],
        fixture_header=fh,
        experiment=config["configurable"].get("experiment"),
    )
    write_run(record, runs_dir)

    return {"final_notes": final_notes, "node_timings": timings}
