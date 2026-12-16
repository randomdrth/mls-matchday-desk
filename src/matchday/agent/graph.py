"""LangGraph agent graph for Matchday notes generation.

Graph topology (loop=off, step 5):
    load_fixture -> plan -> retrieve -> draft -> verify -> human_review -> finalize

verify and human_review are passthrough stubs, wired fully in steps 6 and 9.

Usage::

    result = await run_notes(
        fixture_id="7VqGXPjeQv",
        model_role="large",
        loop=False,
        store=DataStore.from_parquet("data/"),
    )
    print(result["final_notes"])
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

from langgraph.graph import END, StateGraph

from matchday.agent.nodes import (
    draft,
    finalize,
    human_review,
    load_fixture,
    plan,
    retrieve,
    verify,
)
from matchday.agent.state import AgentState


def build_graph() -> StateGraph:
    """Build and compile the agent graph (no checkpointer)."""
    g = StateGraph(AgentState)
    g.add_node("load_fixture", load_fixture)
    g.add_node("plan", plan)
    g.add_node("retrieve", retrieve)
    g.add_node("draft", draft)
    g.add_node("verify", verify)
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
    g.add_edge("verify", "human_review")
    g.add_edge("human_review", "finalize")
    g.add_edge("finalize", END)

    return g.compile()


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


async def run_notes(
    fixture_id: str,
    model_role: str = "large",
    loop: bool = False,
    store=None,
    search_fn=None,
    runs_dir: Path | str = Path("runs"),
    experiment: str | None = None,
) -> dict[str, Any]:
    """Run the notes-generation graph for one fixture.

    Args:
        fixture_id: The game_id of the fixture.
        model_role: "small" or "large".
        loop: Enable verify-revise loop (step 9; keep False for now).
        store: DataStore instance. Required in production.
        search_fn: Optional async search function (for tests). If None, uses MCP.
        runs_dir: Directory to write the run log.

    Returns the final AgentState dict (includes "final_notes" and "run_id").
    """
    from matchday.agent.llm import get_chat_model
    from matchday.config import settings

    run_id = str(uuid.uuid4())

    # Set up the LLM
    llm = get_chat_model(model_role)

    # Build team name map for display
    team_names: dict[str, str] = {}
    if store is not None:
        for row in store.teams.iter_rows(named=True):
            team_names[row["team_id"]] = row["team_name"]

    # Set up search_fn (MCP or injected)
    cleanup = None
    if search_fn is None:
        print(f"[agent] spawning matchday-mcp for fixture {fixture_id}...", file=sys.stderr)
        search_fn, cleanup = await _make_mcp_search_fn(fixture_id)

    graph = build_graph()

    initial_state: AgentState = {
        "fixture_id": fixture_id,
        "model_role": model_role,
        "loop": loop,
        "fixture": None,
        "angles": [],
        "retrieved_facts": [],
        "label_map": {},
        "draft": None,
        "verification": None,
        "revise_count": 0,
        "run_id": run_id,
        "parse_failures": 0,
        "node_timings": {},
        "token_counts": [],
        "error": None,
        "final_notes": None,
    }

    config = {
        "configurable": {
            "store": store,
            "llm": llm,
            "search_fn": search_fn,
            "team_names": team_names,
            "runs_dir": Path(runs_dir),
            "think": settings.model_think,
            "num_ctx": settings.num_ctx,
            "experiment": experiment,
        }
    }

    try:
        result = await graph.ainvoke(initial_state, config=config)
    finally:
        if cleanup:
            await cleanup()

    return result
