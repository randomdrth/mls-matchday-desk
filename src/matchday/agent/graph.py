"""LangGraph agent graph for Matchday notes generation.

Graph topology:
    load_fixture -> plan -> retrieve -> draft -> verify -> human_review -> finalize
                                                 ^    |
                                                 |    v   (see route_after_verify)
                                                 revise

human_review interrupts and the graph state is saved to runs/checkpoints.sqlite, so
review_run can resume it from another process. An edit or drop without a decision
returns to human_review. With review=False nothing waits and no checkpoint is written.

Usage::

    result = await run_notes(
        fixture_id="7VqGXPjeQv",
        model_role="large",
        review=True,
        loop=False,
        store=DataStore.from_parquet("data/"),
    )
    request = ReviewRequest(decision="approve")
    result = await review_run(result["run_id"], request, store)
    print(result["final_notes"])
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command

from matchday.agent.nodes import (
    draft,
    finalize,
    human_review,
    load_fixture,
    plan,
    retrieve,
    revise,
    verify,
)
from matchday.agent.review import ReviewRequest, RunNotReviewableError, check_claim_ids
from matchday.agent.state import AgentState
from matchday.tracking.runlog import find_run, run_provenance

CHECKPOINT_FILE = "checkpoints.sqlite"


def route_after_verify(state: AgentState) -> str:
    """Pick the node after verify: "revise" or "human_review".

    Revise when the loop is on, a claim is not VERIFIED and rounds remain. Stop early
    when the last round changed nothing: the next one would send the same prompt with
    the same seed. Claims that still fail stay in the draft for the reviewer.
    """
    rounds = state.get("revise_count", 0)
    if not state.get("loop") or rounds >= state.get("max_revise_rounds", 0):
        return "human_review"
    if rounds and not state.get("revise_changed"):
        return "human_review"
    rejected = any(r["status"] != "VERIFIED" for r in state.get("verification") or [])
    return "revise" if rejected else "human_review"


def route_after_review(state: AgentState) -> str:
    """Finalize once the review has an outcome. Otherwise wait for the reviewer again."""
    return "finalize" if state["review"]["outcome"] else "human_review"


def build_graph(checkpointer=None):
    """Build and compile the agent graph. Human review needs a checkpointer."""
    g = StateGraph(AgentState)
    g.add_node("load_fixture", load_fixture)
    g.add_node("plan", plan)
    g.add_node("retrieve", retrieve)
    g.add_node("draft", draft)
    g.add_node("verify", verify)
    g.add_node("revise", revise)
    g.add_node("human_review", human_review)
    g.add_node("finalize", finalize)

    g.set_entry_point("load_fixture")
    g.add_edge("load_fixture", "plan")
    g.add_edge("plan", "retrieve")
    g.add_conditional_edges(
        "retrieve",
        lambda s: END if s.get("error") else "draft",
    )
    g.add_edge("draft", "verify")
    g.add_conditional_edges("verify", route_after_verify, ["revise", "human_review"])
    g.add_edge("revise", "verify")
    g.add_conditional_edges("human_review", route_after_review, ["human_review", "finalize"])
    g.add_edge("finalize", END)

    return g.compile(checkpointer=checkpointer)


async def _make_mcp_search_fn(fixture_id: str):
    """Return a search_fn backed by the matchday-mcp stdio server.

    The returned function holds a persistent session for the duration of the run.
    Returns (search_fn, cleanup_fn).  Call cleanup_fn() when done.
    """
    import json

    # Resolve the uv binary path
    import shutil

    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langchain_mcp_adapters.tools import load_mcp_tools

    uv_path = shutil.which("uv") or "uv"

    client = MultiServerMCPClient(
        {
            "matchday": {
                "command": uv_path,
                "args": ["run", "matchday-mcp"],
                "transport": "stdio",
            }
        }
    )

    # Keep one session open for the entire run
    _session_ctx = client.session("matchday")
    session = await _session_ctx.__aenter__()
    tools = await load_mcp_tools(session)
    search_tool = next((t for t in tools if t.name == "search_storylines"), None)
    if search_tool is None:
        raise RuntimeError("search_storylines tool not found in matchday-mcp")

    async def search_fn(fx_id: str, query: str, k: int) -> list[dict]:
        raw = await search_tool.ainvoke({"fixture_id": fx_id, "query": query, "k": k})
        # langchain-mcp-adapters returns: str, dict, or list[TextContentBlock]
        if isinstance(raw, str):
            text = raw
        elif isinstance(raw, dict):
            return raw.get("facts", [])
        elif isinstance(raw, list):
            # List of TextContentBlock (or similar) objects from the adapter
            parts = []
            for block in raw:
                if hasattr(block, "text"):
                    parts.append(block.text)
                elif isinstance(block, dict) and "text" in block:
                    parts.append(block["text"])
            text = "".join(parts)
        else:
            print(f"[search_fn] unexpected type: {type(raw)!r}", file=sys.stderr)
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            print(f"[search_fn] JSON decode error on: {text[:200]!r}", file=sys.stderr)
            return []
        return data.get("facts", [])

    async def cleanup():
        await _session_ctx.__aexit__(None, None, None)

    return search_fn, cleanup


def _team_names(store) -> dict[str, str]:
    if store is None:
        return {}
    return {row["team_id"]: row["team_name"] for row in store.teams.iter_rows(named=True)}


async def run_notes(
    fixture_id: str,
    *,
    review: bool,
    model_role: str = "large",
    loop: bool | None = None,
    store=None,
    search_fn=None,
    runs_dir: Path | str = Path("runs"),
    experiment: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Run the notes-generation graph for one fixture, up to human review.

    Args:
        fixture_id: The game_id of the fixture.
        review: True stops at human review and saves a checkpoint for review_run. False
            finalizes at once with outcome "skipped". Evals must pass False. There is no
            default, so every caller has to choose.
        model_role: "small" or "large".
        loop: Verify-revise loop on or off. None uses LOOP_ENABLED from config.
        store: DataStore instance. Required in production.
        search_fn: Optional async search function (for tests). If None, uses MCP.
        runs_dir: Directory to write the run log.
        experiment: Tag saved in the run record.
        seed: Model seed. None uses DEFAULT_SEED.

    Returns the AgentState dict. "final_notes" is None while the run awaits review.
    """
    from matchday.agent.llm import DEFAULT_SEED, get_chat_model, model_tag
    from matchday.config import settings

    run_id = str(uuid.uuid4())

    # Set up the LLM
    seed = DEFAULT_SEED if seed is None else seed
    llm = get_chat_model(model_role, seed=seed)

    # Set up search_fn (MCP or injected)
    cleanup = None
    if search_fn is None:
        print(f"[agent] spawning matchday-mcp for fixture {fixture_id}...", file=sys.stderr)
        search_fn, cleanup = await _make_mcp_search_fn(fixture_id)

    initial_state: AgentState = {
        "fixture_id": fixture_id,
        "model_role": model_role,
        "loop": settings.loop_enabled if loop is None else loop,
        "max_revise_rounds": settings.max_revise_rounds,
        "fixture": None,
        "angles": [],
        "retrieved_facts": [],
        "label_map": {},
        "draft": None,
        "verification": None,
        "revise_count": 0,
        "revise_changed": False,
        "round_counts": [],
        "revisions": [],
        "duplicates_removed": [],
        "labels_stripped": [],
        "run_id": run_id,
        "parse_failures": 0,
        "node_timings": {},
        "token_counts": [],
        "run_meta": {
            **run_provenance(),
            "think": settings.model_think,
            "num_ctx": settings.num_ctx,
            "experiment": experiment,
            "seed": seed,
            "model_tag": model_tag(model_role),
        },
        "review_enabled": review,
        "review": None,
        "error": None,
        "final_notes": None,
    }

    config = {
        "configurable": {
            "thread_id": run_id,
            "store": store,
            "llm": llm,
            "search_fn": search_fn,
            "team_names": _team_names(store),
            "runs_dir": Path(runs_dir),
        }
    }

    try:
        if not review:
            return await build_graph().ainvoke(initial_state, config=config)
        Path(runs_dir).mkdir(parents=True, exist_ok=True)
        async with _open_checkpoints(runs_dir) as saver:
            return await build_graph(saver).ainvoke(initial_state, config=config)
    finally:
        if cleanup:
            await cleanup()


def _open_checkpoints(runs_dir: Path | str):
    return AsyncSqliteSaver.from_conn_string(str(Path(runs_dir) / CHECKPOINT_FILE))


async def _pending_state(graph, run_id: str) -> dict[str, Any]:
    """Saved state of a run that is waiting at human_review, or RunNotReviewableError."""
    snapshot = await graph.aget_state({"configurable": {"thread_id": run_id}})
    if not snapshot.values:
        raise RunNotReviewableError(f"run {run_id} not found")
    if snapshot.next != ("human_review",):
        reason = snapshot.values.get("error") or f"stopped at {', '.join(snapshot.next) or 'end'}"
        raise RunNotReviewableError(f"run {run_id} is not awaiting review: {reason}")
    return snapshot.values


def _check_not_finalized(run_id: str, runs_dir: Path | str) -> None:
    record = find_run(run_id, runs_dir)
    if record is not None:
        outcome = (record.get("review") or {}).get("outcome", "no review")
        raise RunNotReviewableError(f"run {run_id} is already finalized ({outcome})")
    if not (Path(runs_dir) / CHECKPOINT_FILE).exists():
        raise RunNotReviewableError(f"run {run_id} not found")


async def load_pending(run_id: str, runs_dir: Path | str = Path("runs")) -> dict[str, Any]:
    """Return the state of a run that is awaiting review. Changes nothing."""
    _check_not_finalized(run_id, runs_dir)
    async with _open_checkpoints(runs_dir) as saver:
        return await _pending_state(build_graph(saver), run_id)


async def review_run(
    run_id: str, request: ReviewRequest, store, runs_dir: Path | str = Path("runs")
) -> dict[str, Any]:
    """Resume a run from its checkpoint with a review. Needs no LLM or MCP server.

    store supplies the team and player names used to verify edited claims.
    Raises RunNotReviewableError or InvalidReviewError before changing anything.
    """
    _check_not_finalized(run_id, runs_dir)
    config = {
        "configurable": {
            "thread_id": run_id,
            "store": store,
            "team_names": _team_names(store),
            "runs_dir": Path(runs_dir),
        }
    }
    async with _open_checkpoints(runs_dir) as saver:
        graph = build_graph(saver)
        check_claim_ids(request, await _pending_state(graph, run_id))
        return await graph.ainvoke(Command(resume=request.model_dump()), config=config)
