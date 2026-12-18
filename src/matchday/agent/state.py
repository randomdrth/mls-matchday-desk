"""Agent state and output schemas for the Matchday agent graph."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, model_validator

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


class RevisedClaim(BaseModel):
    """The revise node's decision for one failed or unsupported claim."""

    claim_id: str
    action: Literal["fix", "drop"]
    text: str  # ignored when action is "drop"
    fact_ids: list[str]  # fact labels (F1, F2...)

    @model_validator(mode="after")
    def _fix_needs_text(self) -> RevisedClaim:
        if self.action == "fix" and not self.text.strip():
            raise ValueError("action 'fix' requires non-empty text")
        return self


class RevisionOutput(BaseModel):
    """Structured output from the revise node: one entry per claim it was sent."""

    revisions: list[RevisedClaim]


# ---------------------------------------------------------------------------
# LangGraph state
# ---------------------------------------------------------------------------


class AgentState(TypedDict):
    # Inputs (set before first node)
    fixture_id: str
    model_role: str  # "small" or "large"
    loop: bool
    max_revise_rounds: int

    # Filled by load_fixture
    fixture: dict[str, Any] | None  # Fixture.model_dump(mode="json")

    # Filled by plan
    angles: list[dict[str, Any]]  # AnglePlan serialized

    # Filled by retrieve
    retrieved_facts: list[dict[str, Any]]  # Fact serialized
    label_map: dict[str, str]  # "F1" -> fact_id

    # Filled by draft
    draft: dict[str, Any] | None  # NotesDraft serialized

    # Filled by verify / revise
    verification: list[dict[str, Any]] | None
    revise_count: int  # revise rounds used
    revise_changed: bool  # False when the last revise round changed no claim
    round_counts: list[dict[str, Any]]  # RoundCounts serialized, one per verify call
    revisions: list[dict[str, Any]]  # RevisionAction serialized
    duplicates_removed: list[int]  # one count for the draft, then one per revise round
    labels_stripped: list[int]  # fact labels removed from claim text, same shape

    # Run metadata (set at graph entry)
    run_id: str
    parse_failures: int
    node_timings: dict[str, float]
    token_counts: list[dict[str, Any]]  # [{node, input_tokens, output_tokens}], one per LLM call

    run_meta: dict[str, Any]  # run_provenance() plus think, num_ctx and experiment

    # Human review
    review_enabled: bool  # False skips the interrupt
    review: dict[str, Any] | None  # ReviewRecord serialized

    # Set by retrieve if no facts found; causes graph to terminate before draft
    error: str | None

    # Filled by finalize
    final_notes: str | None
