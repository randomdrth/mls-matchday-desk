"""Step 11a tests: citation labels stripped from claim text, STREAK season scope,
PLAYER_SCORING team_lead flag, and the values-key registry."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from matchday.agent.labels import strip_claim_labels, strip_labels
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.engine import build_facts
from matchday.facts.generators import player_scoring, streak
from matchday.facts.models import FactType
from matchday.facts.registry import VALUES_REGISTRY
from matchday.verify.fixture_context import make_fixture_context_fact
from tests.test_revise_loop import (  # noqa: F401  (run is a pytest fixture)
    BAD_NUMBER,
    GOOD_1,
    ScriptedLLM,
    fix,
    revisions,
    run,
)
from tests.test_step3 import (
    DATA_DIR,
    EVALS_DIR,
    FIXTURE_SETS,
    T,
    _build_consistency_facts,
    _fixture,
    _games,
    _make_store,
    _player_xg,
)

# ---------------------------------------------------------------------------
# Citation labels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected", "count"),
    [
        # E4 shapes: a trailing label after the sentence
        (
            "Brian White has scored 8 goals for Vancouver Whitecaps FC this season "
            "with 3 in his last 5 appearances. F2",
            "Brian White has scored 8 goals for Vancouver Whitecaps FC this season "
            "with 3 in his last 5 appearances.",
            1,
        ),
        ("Alpha FC has won 3 of its last 5. F8", "Alpha FC has won 3 of its last 5.", 1),
        ("Alpha FC has won 3 of its last 5 F1.", "Alpha FC has won 3 of its last 5.", 1),
        ("Alpha FC has won 3 (F1).", "Alpha FC has won 3.", 1),
        ("Alpha FC has won 3 [F1, F3].", "Alpha FC has won 3.", 2),
        ("Alpha FC (F0) host Beta United.", "Alpha FC host Beta United.", 1),
        ("Alpha FC has won 3 F1 and F4 this year.", "Alpha FC has won 3 this year.", 2),
        ("Alpha FC has won 3. F1/F2", "Alpha FC has won 3.", 2),
    ],
)
def test_strip_labels_removes_labels(text, expected, count):
    assert strip_labels(text) == (expected, count)


@pytest.mark.parametrize(
    "text",
    [
        "Alpha FC has won 3 of its last 5.",
        "The F1F stand, OF1 gate and 3F1 bus are open.",  # inside words and numbers
        "Alpha FC has an xG difference of F1.5 per game.",  # decimal part
        "Alpha FC wore F12a kits; 2.F1 is not a label.",
        "Alpha FC won 2-1 in front of 21,000 fans.",
    ],
)
def test_strip_labels_leaves_other_text_untouched(text):
    assert strip_labels(text) == (text, 0)


def test_strip_claim_labels_counts_over_claims():
    claims = [
        {"claim_id": "c1", "text": "Alpha FC has won 3. F1", "fact_ids": ["x"]},
        {"claim_id": "c2", "text": "Beta United has lost 2.", "fact_ids": ["y"]},
    ]
    out, n = strip_claim_labels(claims)
    assert n == 1
    assert [c["text"] for c in out] == ["Alpha FC has won 3.", "Beta United has lost 2."]
    assert out[1] is claims[1]


@pytest.mark.parametrize("loop", [True, False])
def test_draft_labels_are_stripped_and_counted(run, loop):  # noqa: F811
    labeled = GOOD_1.model_copy(update={"text": GOOD_1.text + " F1"})
    _, record = run(ScriptedLLM([labeled]), loop=loop)
    assert [c["text"] for c in record["claims"]] == [GOOD_1.text]
    assert record["labels_stripped"] == [1]


def test_revise_labels_are_stripped_and_counted(run):  # noqa: F811
    llm = ScriptedLLM([GOOD_1, BAD_NUMBER], revisions(fix("b1", "Alpha FC has 3 wins. F1", "F1")))
    _, record = run(llm)
    assert record["labels_stripped"] == [0, 1]
    (action,) = record["revisions"]
    assert action["after"]["text"] == "Alpha FC has 3 wins."
    # The stripped text is a duplicate of GOOD_1, so it is removed and counted.
    assert record["duplicates_removed"] == [0, 1]


# ---------------------------------------------------------------------------
# STREAK season scope
# ---------------------------------------------------------------------------


def _streak_for(games, subtype="winning", **fx_kwargs):
    facts = streak.generate(_make_store(games), _fixture(kickoff=T[6], **fx_kwargs))
    (fact,) = [f for f in facts if f.subjects[0].id == "tA" and f.values["subtype"] == subtype]
    return fact


def test_streak_in_current_regular_season_states_scope():
    fact = _streak_for(
        _games(*[(f"g{i}", T[i], "tA", "tB", 2, 0, "2026", False) for i in range(4)])
    )
    assert fact.text == "Alpha FC is on a 4-game winning streak, all in the 2026 regular season."
    assert fact.values["season_scoped"] == "yes"
    assert fact.display["season_year"] == "2026"
    assert "2026 season" in fact.qualifiers and "regular season" in fact.qualifiers


def test_winless_scope_text():
    fact = _streak_for(
        _games(*[(f"g{i}", T[i], "tA", "tB", 0, 1, "2026", False) for i in range(6)]),
        subtype="winless",
    )
    assert fact.text == "Alpha FC has gone 6 matches without a win, all in the 2026 regular season."


@pytest.mark.parametrize(
    "first_game",
    [
        ("g0", T[0], "tA", "tB", 2, 0, "2025", False),  # crosses into the previous season
        ("g0", T[0], "tA", "tB", 2, 0, "2026", True),  # includes a playoff game
    ],
)
def test_streak_not_in_one_regular_season_states_no_scope(first_game):
    games = _games(
        first_game, *[(f"g{i}", T[i], "tA", "tB", 2, 0, "2026", False) for i in range(1, 4)]
    )
    fact = _streak_for(games)
    assert fact.text == "Alpha FC is on a 4-game winning streak."
    assert fact.values["season_scoped"] == "no"
    assert "season_year" not in fact.display
    assert fact.qualifiers == ["winning streak"]


def test_streak_fact_id_does_not_depend_on_scope():
    scoped = _streak_for(
        _games(*[(f"g{i}", T[i], "tA", "tB", 2, 0, "2026", False) for i in range(4)])
    )
    crossing = _streak_for(
        _games(
            ("g0", T[0], "tA", "tB", 2, 0, "2025", False),
            *[(f"g{i}", T[i], "tA", "tB", 2, 0, "2026", False) for i in range(1, 4)],
        )
    )
    assert scoped.fact_id == crossing.fact_id


# ---------------------------------------------------------------------------
# PLAYER_SCORING team_lead
# ---------------------------------------------------------------------------


def _scorers(*goals_by_player, kickoff=T[6], extra_rows=()):
    """goals_by_player: (player_id, goals per game over games g0..g3)."""
    rows = [
        (pid, f"g{i}", "tA", T[i], per_game, "2026")
        for pid, per_game in goals_by_player
        for i in range(4)
    ]
    store = _make_store(_games(), player_xg=_player_xg(*rows, *extra_rows))
    facts = player_scoring.generate(store, _fixture(kickoff=kickoff))
    return {f.subjects[0].id: f for f in facts}


def test_sole_team_leader():
    facts = _scorers(("p1", 2), ("p2", 1))
    assert facts["p1"].values["team_lead"] == "sole"
    assert facts["p1"].text == (
        "Carlos Vela leads Alpha FC with 8 goals this season (8 in his last 4 appearances)."
    )
    assert "team leader" in facts["p1"].qualifiers
    assert facts["p2"].values["team_lead"] == "none"
    assert facts["p2"].text.startswith("David Ruiz has scored 4 goals for Alpha FC this season")


def test_tied_team_leaders_stated_as_tie():
    facts = _scorers(("p1", 1), ("p2", 1))
    for pid, name in [("p1", "Carlos Vela"), ("p2", "David Ruiz")]:
        assert facts[pid].values["team_lead"] == "tied"
        assert facts[pid].text == (
            f"{name} is tied for the Alpha FC lead with 4 goals this season "
            "(4 in his last 4 appearances)."
        )
        assert "tied for team lead" in facts[pid].qualifiers
        assert "leads" not in facts[pid].text


def test_team_lead_ignores_goals_after_kickoff():
    """A teammate passes p1 after kickoff. As of kickoff p1 is still the sole leader."""
    late = [("p2", f"late{i}", "tA", T[8 + i], 3, "2026") for i in range(3)]
    facts = _scorers(("p1", 2), ("p2", 1), kickoff=T[6], extra_rows=late)
    assert facts["p1"].values["team_lead"] == "sole"
    assert facts["p2"].values["season_goals"] == 4
    for f in facts.values():
        assert not any(g.startswith("late") for g in f.source.game_ids)


def test_player_scoring_source_covers_team_comparison_games():
    """p2 played a game p1 did not. The comparison used it, so the source lists it."""
    extra = [("p2", "g9", "tA", T[5], 1, "2026")]
    facts = _scorers(("p1", 2), ("p2", 1), extra_rows=extra)
    assert "g9" in facts["p1"].source.game_ids


# ---------------------------------------------------------------------------
# Values-key registry
# ---------------------------------------------------------------------------


def _assert_registry_keys(facts):
    bad = [
        f"{f.fact_type}: {sorted(f.values)} != {sorted(VALUES_REGISTRY[f.fact_type])}"
        for f in facts
        if set(f.values) != set(VALUES_REGISTRY[f.fact_type])
    ]
    assert not bad, "\n".join(bad)


def test_registry_covers_every_fact_type():
    assert set(VALUES_REGISTRY) == set(FactType)


def test_registry_matches_synthetic_facts():
    facts = _build_consistency_facts()
    fx = _fixture(kickoff=T[6])
    facts.append(make_fixture_context_fact(fx, {"tA": "Alpha FC", "tB": "Beta United"}))
    _assert_registry_keys(facts)


@pytest.mark.skipif(not DATA_DIR.exists(), reason="data/ not found; run scripts/build_cache.py")
def test_registry_matches_real_facts_for_all_eval_fixtures():
    store = DataStore.from_parquet(DATA_DIR)
    seen: set[FactType] = set()
    for name, key in FIXTURE_SETS:
        for fx in json.loads((EVALS_DIR / name).read_text())[key]:
            kickoff = datetime.fromisoformat(fx["kickoff"])
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=timezone.utc)
            fixture = Fixture(
                game_id=fx["game_id"],
                home_team_id=fx["home_team_id"],
                away_team_id=fx["away_team_id"],
                kickoff=kickoff,
                season_name=fx["season_name"],
                knockout_game=fx["knockout_game"],
            )
            facts = build_facts(store, fixture)
            _assert_registry_keys(facts)
            seen |= {f.fact_type for f in facts}
    assert FactType.STREAK in seen and FactType.PLAYER_SCORING in seen
