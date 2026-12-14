# MLS Matchday Desk MCP Server

The server uses `mcp<2` (FastMCP), stdio transport. It exposes 8 tools over
the local Parquet data cache. No network calls are made at runtime.

## Tools

| Tool | Purpose |
|---|---|
| `resolve_entity` | Resolve a name to ranked team or player candidates |
| `list_fixtures` | List fixtures in a date range, optionally filtered by team |
| `get_team_form` | Last n results with W/D/L/GF/GA summary |
| `get_head_to_head` | Meetings and record between two teams |
| `get_team_season_stats` | Season-to-date points, goals, xG and league rank |
| `get_player_stats` | Season goals and appearance totals |
| `search_storylines` | Ranked storyline facts for a fixture (salience index) |
| `get_fact` | Retrieve one fact by its stable fact_id |

All stat tools require `as_of` as an ISO 8601 string with a timezone offset
(e.g. `2026-04-23T02:30:00+00:00` for the San Jose vs Austin FC kickoff on
Apr 22 at 10:30 PM ET). Naive datetimes are rejected with `code: "NAIVE_AS_OF"`.
All errors return a typed `ToolError` with `code` and `message`; no stack
traces are returned.

## Claude Desktop configuration

Add this to your `claude_desktop_config.json` (usually at
`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS):

```json
{
  "mcpServers": {
    "matchday": {
      "command": "/Users/dhruth/.local/bin/uv",
      "args": [
        "--directory",
        "/Users/dhruth/projects/mls-matchday-desk",
        "run",
        "matchday-mcp"
      ]
    }
  }
}
```

The `command` must be the absolute path to `uv` — get it with `which uv`.
The `--directory` path must also be absolute (the repo root).
On this machine both are filled in above.

The server loads the Parquet cache at startup (from `data/`, relative to the
repo root). Run `uv run python scripts/build_cache.py` once first to populate
it.

## Running directly

```bash
uv run matchday-mcp
```

The server speaks the MCP stdio protocol. Use Claude Desktop or any MCP
client to connect. Logs go to stderr; stdout is reserved for the protocol.
