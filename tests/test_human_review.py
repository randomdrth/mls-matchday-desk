"""Human review tests: interrupt, resume and record. Stub LLM, synthetic data, no network."""

from __future__ import annotations

import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from matchday import cli
from matchday.agent import graph, llm
from matchday.agent.state import Claim
from matchday.tracking.runlog import FeedbackRow, RunRecord
from tests.test_revise_loop import BAD_NUMBER, GOOD_1, GOOD_2, ScriptedLLM
from tests.test_step5 import FAKE_FACT_1, FAKE_FACT_2, _make_store, _stub_search

REPO = Path(__file__).parent.parent
CLAIMS = [GOOD_1, BAD_NUMBER, GOOD_2]  # ids g1 (VERIFIED), b1 (FAILED), g2 (VERIFIED)


def write_store(data_dir: Path) -> None:
    store = _make_store()
    data_dir.mkdir()
    for frame, name in [
        (store.games, "games"),
        (store.teams, "teams"),
        (store.players, "players"),
        (store.team_xg, "team_xgoals_by_game"),
        (store.player_xg, "player_xgoals_by_game"),
    ]:
        frame.write_parquet(data_dir / f"{name}.parquet")


def stub_agent(claims: list[Claim] = CLAIMS, search=_stub_search) -> None:
    """Replace the LLM and the MCP server in this process."""

    async def make_search(fixture_id):
        async def cleanup():
            pass

        return search, cleanup

    llm.get_chat_model = lambda role, seed: ScriptedLLM(claims)
    graph._make_mcp_search_fn = make_search


class Desk:
    """Runs CLI commands in this process against a temporary runs directory."""

    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir

    def cli(self, *args: str, code: int = 0, input: str | None = None) -> str:
        result = CliRunner().invoke(cli.app, list(args), input=input)
        assert result.exit_code == code, result.output
        return result.output

    def draft(self) -> str:
        """Run notes up to the interrupt and return the run id."""
        out = self.cli("notes", "fx_test", "--no-loop")
        return re.search(r"^run_id=(\S+) awaiting review$", out, re.M).group(1)

    def rows(self) -> list[dict]:
        return self._read("feedback.jsonl")

    def records(self) -> list[dict]:
        return self._read("runs.jsonl")

    def _read(self, name: str) -> list[dict]:
        path = self.runs_dir / name
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def desk(tmp_path, monkeypatch):
    write_store(tmp_path / "data")
    monkeypatch.setattr(cli.settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(cli.settings, "runs_dir", tmp_path / "runs")
    # setattr registers the originals, so monkeypatch restores what stub_agent replaces
    monkeypatch.setattr(llm, "get_chat_model", None)
    monkeypatch.setattr(graph, "_make_mcp_search_fn", None)
    stub_agent()
    return Desk(tmp_path / "runs")


def _actions(rows: list[dict]) -> list[tuple[str, str]]:
    return [(r["action"], r["claim_id"]) for r in rows]


# ---------------------------------------------------------------------------
# Separate processes
# ---------------------------------------------------------------------------


def test_interrupt_then_resume_in_another_process(tmp_path):
    """notes exits at the interrupt. The installed CLI resumes it with no LLM or MCP stub."""
    write_store(tmp_path / "data")
    env = {
        **os.environ,
        "DATA_DIR": str(tmp_path / "data"),
        "RUNS_DIR": str(tmp_path / "runs"),
        "OLLAMA_BASE_URL": "http://127.0.0.1:9",
        "PYTHONPATH": str(REPO),
    }

    def run(*cmd: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            cmd, env=env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL
        )

    code = (
        "from tests.test_human_review import stub_agent; from matchday.cli import app; "
        "stub_agent(); app(['notes', 'fx_test', '--no-loop'])"
    )
    drafted = run(sys.executable, "-c", code)
    assert drafted.returncode == 0, drafted.stderr
    assert "[b1] FAILED (form) Alpha FC has 9 wins." in drafted.stdout
    assert "[g1] VERIFIED" in drafted.stdout
    run_id = re.search(r"run_id=(\S+) awaiting review", drafted.stdout).group(1)
    assert (tmp_path / "runs" / "checkpoints.sqlite").exists()
    assert not (tmp_path / "runs" / "runs.jsonl").exists()

    matchday = str(Path(sys.executable).parent / "matchday")
    edited = run(matchday, "review", run_id, "--edit", "b1", "Alpha FC has 3 wins.")
    assert edited.returncode == 0, edited.stderr
    assert "[b1] VERIFIED (form) Alpha FC has 3 wins." in edited.stdout
    assert f"run_id={run_id} awaiting review" in edited.stdout
    assert not (tmp_path / "runs" / "runs.jsonl").exists()

    approved = run(matchday, "review", run_id, "--approve")
    assert approved.returncode == 0, approved.stderr
    (line,) = (tmp_path / "runs" / "runs.jsonl").read_text().splitlines()
    record = json.loads(line)
    assert record["run_id"] == run_id
    assert record["review"]["outcome"] == "approved"
    assert record["review"]["edited"] == ["b1"]

    again = run(matchday, "review", run_id, "--approve")
    assert again.returncode == 1
    assert "already finalized (approved)" in again.stderr


# ---------------------------------------------------------------------------
# Approve, reject, edit
# ---------------------------------------------------------------------------


def test_approve_records_override(desk):
    run_id = desk.draft()
    assert desk.records() == [] and desk.rows() == []
    out = desk.cli("review", run_id, "--approve")

    assert "[override] b1" in out
    (record,) = desk.records()
    assert record["review"]["outcome"] == "approved"
    assert record["review"]["overridden"] == ["b1"]
    assert record["review"]["reviewed_at"]
    rows = desk.rows()
    assert _actions(rows) == [("approve", "g1"), ("approve", "b1"), ("approve", "g2")]
    assert [r["override"] for r in rows] == [False, True, False]
    assert (rows[1]["status_before"], rows[1]["status_after"]) == ("FAILED", "FAILED")
    notes = (desk.runs_dir / f"{run_id}.md").read_text()
    assert notes.count("[approved by reviewer]") == 1


def test_reject_logs_run_without_notes(desk):
    run_id = desk.draft()
    desk.cli("review", run_id, "--reject")

    (record,) = desk.records()
    assert record["review"]["outcome"] == "rejected"
    assert record["review"]["overridden"] == []
    assert len(record["claims"]) == 3
    assert _actions(desk.rows()) == [("reject", "g1"), ("reject", "b1"), ("reject", "g2")]
    assert {r["text_after"] for r in desk.rows()} == {None}
    assert not (desk.runs_dir / f"{run_id}.md").exists()


def test_edit_is_reverified_and_waits(desk):
    run_id = desk.draft()
    out = desk.cli("review", run_id, "--edit", "b1", "Alpha FC has 3 wins.")

    assert "[b1] VERIFIED" in out and "awaiting review" in out
    assert desk.records() == []
    (row,) = desk.rows()
    assert row.pop("timestamp")
    assert row == {
        "run_id": run_id,
        "fixture_id": "fx_test",
        "claim_id": "b1",
        "section": "form",
        "action": "edit",
        "text_before": "Alpha FC has 9 wins.",
        "text_after": "Alpha FC has 3 wins.",
        "status_before": "FAILED",
        "status_after": "VERIFIED",
        "override": False,
        "cited_facts": [
            {"fact_id": FAKE_FACT_1["fact_id"], "fact_type": "TEAM_FORM", "salience": 0.8}
        ],
        "reviewer": "unspecified",
    }

    desk.cli("review", run_id, "--approve")
    (record,) = desk.records()
    assert record["review"]["overridden"] == []
    assert {v["status"] for v in record["verification"]} == {"VERIFIED"}
    # Human edits do not count as loop rounds
    assert record["rounds_used"] == 0 and len(record["round_counts"]) == 1


def test_repeated_edits_and_failing_edit_can_be_approved(desk):
    run_id = desk.draft()
    edits = ["--edit", "g1", "Alpha FC has 8 wins.", "--edit", "b1", "Alpha FC has 3 wins."]
    desk.cli("review", run_id, *edits, "--approve")

    (record,) = desk.records()
    assert record["review"]["edited"] == ["g1", "b1"]
    assert record["review"]["overridden"] == ["g1"]
    rows = desk.rows()
    assert _actions(rows)[:2] == [("edit", "g1"), ("edit", "b1")]
    assert (rows[0]["status_before"], rows[0]["status_after"]) == ("VERIFIED", "FAILED")
    assert [r["claim_id"] for r in rows if r["override"]] == ["g1"]


# ---------------------------------------------------------------------------
# Drop
# ---------------------------------------------------------------------------


def test_drop_alone_waits_for_review(desk):
    run_id = desk.draft()
    out = desk.cli("review", run_id, "--drop", "g2")

    assert "[g2]" not in out and "awaiting review" in out
    assert desk.records() == []
    (row,) = desk.rows()
    assert (row["action"], row["claim_id"]) == ("drop", "g2")
    assert (row["text_before"], row["text_after"]) == (GOOD_2.text, None)
    assert (row["status_before"], row["status_after"]) == ("VERIFIED", None)
    assert row["cited_facts"] == [
        {"fact_id": FAKE_FACT_2["fact_id"], "fact_type": "HEAD_TO_HEAD", "salience": 0.6}
    ]

    # Already dropped: invalid for both drop and edit
    for flags in (["--drop", "g2"], ["--edit", "g2", "Back again."]):
        assert "already dropped" in desk.cli("review", run_id, *flags, code=2)
    assert len(desk.rows()) == 1

    # The drop made earlier is still in the final record
    desk.cli("review", run_id, "--approve")
    assert [d["claim_id"] for d in desk.records()[0]["review"]["dropped"]] == ["g2"]


def test_drop_with_approve(desk):
    run_id = desk.draft()
    desk.cli("review", run_id, "--drop", "b1", "--drop", "g2", "--approve")

    (record,) = desk.records()
    assert [c["claim_id"] for c in record["claims"]] == ["g1"]
    assert [v["claim_id"] for v in record["verification"]] == ["g1"]
    assert record["review"]["overridden"] == []
    assert record["review"]["dropped"] == [
        {
            "claim_id": "b1",
            "section": "form",
            "text": BAD_NUMBER.text,
            "fact_ids": [FAKE_FACT_1["fact_id"]],
            "status": "FAILED",
        },
        {
            "claim_id": "g2",
            "section": "head_to_head",
            "text": GOOD_2.text,
            "fact_ids": [FAKE_FACT_2["fact_id"]],
            "status": "VERIFIED",
        },
    ]
    assert _actions(desk.rows()) == [("drop", "b1"), ("drop", "g2"), ("approve", "g1")]
    notes = (desk.runs_dir / f"{run_id}.md").read_text()
    assert GOOD_1.text in notes
    assert BAD_NUMBER.text not in notes and GOOD_2.text not in notes


def test_drop_with_edit(desk):
    run_id = desk.draft()
    flags = ["--drop", "g2", "--edit", "b1", "Alpha FC has 3 wins."]
    out = desk.cli("review", run_id, *flags)

    assert "[b1] VERIFIED" in out and "[g2]" not in out and "awaiting review" in out
    assert _actions(desk.rows()) == [("edit", "b1"), ("drop", "g2")]
    desk.cli("review", run_id, "--approve")
    review = desk.records()[0]["review"]
    assert review["edited"] == ["b1"]
    assert [d["claim_id"] for d in review["dropped"]] == ["g2"]


# ---------------------------------------------------------------------------
# --no-review
# ---------------------------------------------------------------------------


def test_no_review_finalizes_without_checkpoint(desk):
    out = desk.cli("notes", "fx_test", "--no-loop", "--no-review")

    assert "finalized (skipped)" in out
    (record,) = desk.records()
    assert record["review"] == {
        "outcome": "skipped",
        "edited": [],
        "dropped": [],
        "overridden": [],
        "reviewed_at": None,
    }
    assert (desk.runs_dir / f"{record['run_id']}.md").exists()
    assert desk.rows() == []
    assert not (desk.runs_dir / "checkpoints.sqlite").exists()
    assert "already finalized" in desk.cli("review", record["run_id"], "--approve", code=1)


def test_every_caller_must_choose_review():
    param = inspect.signature(graph.run_notes).parameters["review"]
    assert param.default is inspect.Parameter.empty
    assert "review=False" in (REPO / "evals" / "run_mutation.py").read_text()


# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "flags",
    [
        [],
        ["--approve", "--reject"],
        ["--reject", "--edit", "b1", "New text."],
        ["--reject", "--drop", "b1"],
        ["--interactive", "--approve"],
        ["--interactive", "--drop", "b1"],
        ["--edit", "zz", "New text."],
        ["--edit", "b1", " "],
        ["--approve", "--reviewer", " "],
        ["--interactive", "--reviewer", ""],
        ["--edit", "b1", "One.", "--edit", "b1", "Two."],
        ["--edit", "b1"],
        ["--drop", "zz"],
        ["--drop", "b1", "--drop", "b1"],
        ["--drop", "b1", "--edit", "b1", "New text."],
        ["--approve", "--drop", "g1", "--drop", "zz"],
    ],
)
def test_invalid_flags_exit_2_and_change_nothing(desk, flags):
    run_id = desk.draft()
    desk.cli("review", run_id, *flags, code=2)
    assert desk.rows() == [] and desk.records() == []
    desk.cli("review", run_id, "--approve")
    assert len(desk.records()[0]["claims"]) == 3


def test_unknown_run_exits_1(desk):
    assert "not found" in desk.cli("review", "nope", "--approve", code=1)
    assert not (desk.runs_dir / "checkpoints.sqlite").exists()
    desk.draft()
    assert "not found" in desk.cli("review", "nope", "--approve", code=1)
    assert "not found" in desk.cli("review", "nope", "--interactive", code=1)


def test_finalized_run_exits_1(desk):
    run_id = desk.draft()
    desk.cli("review", run_id, "--reject")
    n = len(desk.rows())
    out = desk.cli("review", run_id, "--approve", code=1)
    assert "already finalized (rejected)" in out
    assert len(desk.rows()) == n and len(desk.records()) == 1


def test_run_that_stopped_before_review_exits_1(desk, monkeypatch):
    async def no_facts(fixture_id, query, k):
        return []

    stub_agent(search=no_facts)
    monkeypatch.setattr(graph.uuid, "uuid4", lambda: "empty-run")
    desk.cli("notes", "fx_test", "--no-loop", code=1)
    out = desk.cli("review", "empty-run", "--approve", code=1)
    assert "not awaiting review: No facts retrieved" in out


# ---------------------------------------------------------------------------
# Interactive mode and records
# ---------------------------------------------------------------------------


def test_interactive(desk):
    run_id = desk.draft()
    # keep g1, edit b1, drop g2, approve
    out = desk.cli("review", run_id, "--interactive", input="k\ne\nAlpha FC has 3 wins.\nx\nd\na\n")
    assert FAKE_FACT_1["text"] in out
    (record,) = desk.records()
    assert record["review"]["outcome"] == "approved"
    assert [c["text"] for c in record["claims"]] == [GOOD_1.text, "Alpha FC has 3 wins."]
    assert [d["claim_id"] for d in record["review"]["dropped"]] == ["g2"]


def test_reviewer_is_saved_on_every_row(desk):
    desk.cli("review", desk.draft(), "--drop", "g2", "--approve", "--reviewer", "smoke_test")
    assert [r["reviewer"] for r in desk.rows()] == ["smoke_test"] * 3

    flags = ["--interactive", "--reviewer", "ana"]
    desk.cli("review", desk.draft(), *flags, input="k\nd\nk\na\n")
    assert [r["reviewer"] for r in desk.rows()[3:]] == ["ana"] * 3

    old = {k: v for k, v in desk.rows()[0].items() if k != "reviewer"}
    assert FeedbackRow.model_validate(old).reviewer == "unspecified"


def test_interactive_later_or_no_input_leaves_run_pending(desk):
    run_id = desk.draft()
    desk.cli("review", run_id, "--interactive", input="k\nk\nk\nl\n")
    desk.cli("review", run_id, "--interactive", input="", code=1)
    assert desk.rows() == [] and desk.records() == []


def test_record_keeps_code_version_from_draft_time(desk, monkeypatch):
    from matchday.tracking import runlog

    monkeypatch.setattr(runlog, "_git_sha", lambda: "draft01")
    run_id = desk.draft()
    monkeypatch.setattr(runlog, "_git_sha", lambda: "later02")
    desk.cli("review", run_id, "--approve")
    (record,) = desk.records()
    assert record["git_sha"] == "draft01"
    assert record["created_at"] < record["review"]["reviewed_at"]


def test_rows_and_records_match_schema_and_old_records_load(desk):
    run_id = desk.draft()
    desk.cli("review", run_id, "--drop", "b1", "--approve")
    assert all(FeedbackRow.model_validate(r) for r in desk.rows())
    old = {k: v for k, v in desk.records()[0].items() if k not in ("review", "duplicates_removed")}
    assert RunRecord.model_validate(old).review is None
    assert RunRecord.model_validate(old).duplicates_removed is None
