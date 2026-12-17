"""Human review: validate a review request and apply it to a draft. Code only, no LLM."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, model_validator

from matchday.tracking.runlog import CitedFact, DroppedClaim, FeedbackRow, ReviewRecord
from matchday.verify.verifier import verify_claims


class InvalidReviewError(ValueError):
    """The request names claims that cannot be reviewed."""


class RunNotReviewableError(Exception):
    """The run is unknown, already finalized, or stopped before review."""


class ClaimEdit(BaseModel):
    """New text for one claim. Its citations do not change."""

    claim_id: str
    text: str


class ReviewRequest(BaseModel):
    """One review call. Without a decision, the run stays awaiting review."""

    decision: Literal["approve", "reject"] | None = None
    edits: list[ClaimEdit] = []
    drops: list[str] = []
    reviewer: str = "unspecified"

    @model_validator(mode="after")
    def _check(self) -> ReviewRequest:
        if self.decision is None and not self.edits and not self.drops:
            raise ValueError("nothing to do: approve, reject, edit or drop")
        if self.decision == "reject" and (self.edits or self.drops):
            raise ValueError("reject cannot be combined with edit or drop")
        ids = [e.claim_id for e in self.edits] + self.drops
        repeated = sorted({i for i in ids if ids.count(i) > 1})
        if repeated:
            raise ValueError(f"claim named more than once: {', '.join(repeated)}")
        for e in self.edits:
            if not e.text.strip():
                raise ValueError(f"edit for claim {e.claim_id} has no text")
        if not self.reviewer.strip():
            raise ValueError("reviewer is blank")
        return self


def check_claim_ids(request: ReviewRequest, state: dict[str, Any]) -> None:
    """Raise InvalidReviewError if an edit or drop names a claim not in the draft."""
    current = {c["claim_id"] for c in state["draft"]["claims"]}
    dropped = {c["claim_id"] for c in (state.get("review") or {}).get("dropped", [])}
    for cid in [e.claim_id for e in request.edits] + request.drops:
        if cid in dropped:
            raise InvalidReviewError(f"claim {cid} was already dropped")
        if cid not in current:
            raise InvalidReviewError(f"claim {cid} is not in the draft")


def apply_review(
    state: dict[str, Any], request: ReviewRequest, store: Any
) -> tuple[dict[str, Any], list[FeedbackRow]]:
    """Apply edits, then drops, then the decision.

    Edited claims are verified again. Other claims keep their result. Returns the
    state update and one feedback row per action. Approve and reject add one row for
    each claim still in the draft.
    """
    check_claim_ids(request, state)
    now = datetime.now(timezone.utc).isoformat()
    facts = state.get("retrieved_facts") or []
    facts_by_id = {f["fact_id"]: f for f in facts}
    claims = {c["claim_id"]: c for c in state["draft"]["claims"]}
    results = {r["claim_id"]: r for r in state["verification"]}
    review = ReviewRecord.model_validate(state.get("review") or {})
    rows: list[FeedbackRow] = []

    def log(
        action: str,
        claim: dict[str, Any],
        status: str,
        text_after: str | None,
        status_after: str | None,
        override: bool = False,
    ) -> None:
        rows.append(
            FeedbackRow(
                run_id=state["run_id"],
                fixture_id=state["fixture_id"],
                claim_id=claim["claim_id"],
                section=claim["section"],
                action=action,
                text_before=claim["text"],
                text_after=text_after,
                status_before=status,
                status_after=status_after,
                override=override,
                cited_facts=[
                    CitedFact(
                        fact_id=fid,
                        fact_type=facts_by_id.get(fid, {}).get("fact_type"),
                        salience=facts_by_id.get(fid, {}).get("salience"),
                    )
                    for fid in claim["fact_ids"]
                ],
                timestamp=now,
                reviewer=request.reviewer,
            )
        )

    for edit in request.edits:
        cid = edit.claim_id
        before, status_before = claims[cid], results[cid]["status"]
        claims[cid] = {**before, "text": edit.text}
        (result,) = verify_claims([claims[cid]], facts, state["fixture"], store=store)
        results[cid] = result.model_dump(mode="json")
        log("edit", before, status_before, edit.text, results[cid]["status"])
        if cid not in review.edited:
            review.edited.append(cid)

    for cid in request.drops:
        claim, result = claims.pop(cid), results.pop(cid)
        log("drop", claim, result["status"], None, None)
        review.dropped.append(DroppedClaim(**claim, status=result["status"]))

    if request.decision:
        approved = request.decision == "approve"
        review.outcome = "approved" if approved else "rejected"
        review.reviewed_at = now
        for cid, claim in claims.items():
            status = results[cid]["status"]
            override = approved and status != "VERIFIED"
            if override:
                review.overridden.append(cid)
            after = (claim["text"], status) if approved else (None, None)
            log(request.decision, claim, status, *after, override=override)

    update = {
        "draft": {**state["draft"], "claims": list(claims.values())},
        "verification": [results[cid] for cid in claims],
        "review": review.model_dump(),
    }
    return update, rows
