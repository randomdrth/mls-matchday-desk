"""Agent state and output schemas for the Matchday agent graph."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel

# ---------------------------------------------------------------------------
# LLM output schemas
# ---------------------------------------------------------------------------


class AnglePlan(BaseModel):
    """One research angle from the plan node."""

    fact_type: str
    query: str


class PlanOutput(BaseModel):
    """Structured output from the plan node: 3 to 5 angles."""

    angles: list[AnglePlan]


class Claim(BaseModel):
    """One factual claim in the notes draft."""

    claim_id: str
    section: Literal["headline", "form", "head_to_head", "players", "context"]
    text: str  # one sentence, <= 280 chars
    fact_ids: list[str]  # fact labels (F1, F2...) or full fact_ids after mapping


class NotesDraft(BaseModel):
    """Structured output from the draft node: 8 to 15 claims."""

    fixture_id: str
    claims: list[Claim]


# ---------------------------------------------------------------------------
# LangGraph state
# ---------------------------------------------------------------------------


class AgentState(TypedDict):
    # Inputs (set before first node)
    fixture_id: str
    model_role: str  # "small" or "large"
    loop: bool

    # Filled by load_fixture
    fixture: dict[str, Any] | None  # Fixture.model_dump(mode="json")

    # Filled by plan
    angles: list[dict[str, Any]]  # AnglePlan serialized

    # Filled by retrieve
    retrieved_facts: list[dict[str, Any]]  # Fact serialized
    label_map: dict[str, str]  # "F1" -> fact_id

    # Filled by draft
    draft: dict[str, Any] | None  # NotesDraft serialized

    # Passthrough for verify / revise (filled in step 6)
    verification: list[dict[str, Any]] | None
    revise_count: int

    # Run metadata (set at graph entry)
    run_id: str
    parse_failures: int
    node_timings: dict[str, float]
    token_counts: list[dict[str, Any]]  # [{node, input_tokens, output_tokens}]

    # Set by retrieve if no facts found; causes graph to terminate before draft
    error: str | None

    # Filled by finalize
    final_notes: str | None
