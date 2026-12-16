"""Step 0 smoke tests: package imports and config shape."""

from matchday.config import Settings
from matchday.tracking.runlog import FixtureHeader, RunRecord, render_notes_header


def test_settings_class_exists() -> None:
    s = Settings()
    assert s.model_small == "qwen3.5:4b"
    assert s.model_large == "qwen3.5:9b"
    assert s.embed_model == "nomic-embed-text"
    assert s.model_think is False
    assert s.num_ctx == 8192
    assert s.league_code == "mls"
    assert s.league_display_name == "MLS"


def test_run_record_header_renders_without_store() -> None:
    """RunRecord with fixture_header renders notes header without loading data/."""
    fh = FixtureHeader(
        home_team_id="tSJE",
        home_team_name="San Jose Earthquakes",
        away_team_id="tLAG",
        away_team_name="LA Galaxy",
        kickoff_utc="2026-05-16T23:30:00+00:00",
        kickoff_et="5/16/2026 7:30 PM ET",
        season_name="2026",
        knockout_game=False,
    )
    record = RunRecord(
        fixture_id="test-game-01",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={},
        token_counts=[],
        parse_failures=0,
        claims=[],
        fixture_header=fh,
    )
    header = render_notes_header(record)
    assert header == "San Jose Earthquakes vs LA Galaxy | 5/16/2026 7:30 PM ET"
    # No DataStore, no data/ access needed


def test_run_record_header_none_returns_empty() -> None:
    record = RunRecord(
        fixture_id="test-game-02",
        model="small",
        think=False,
        num_ctx=8192,
        loop=False,
        node_timings={},
        token_counts=[],
        parse_failures=0,
        claims=[],
        fixture_header=None,
    )
    assert render_notes_header(record) == ""


def test_subpackages_importable() -> None:
    import matchday.agent
    import matchday.api
    import matchday.data
    import matchday.facts
    import matchday.index
    import matchday.mcp_server
    import matchday.tracking
    import matchday.verify

    assert matchday.agent is not None
    assert matchday.api is not None
    assert matchday.data is not None
    assert matchday.facts is not None
    assert matchday.index is not None
    assert matchday.mcp_server is not None
    assert matchday.tracking is not None
    assert matchday.verify is not None
