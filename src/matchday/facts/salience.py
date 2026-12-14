"""
Salience formulas for each fact type. All return a float in [0, 1].

STREAK:
    min(length / 10, 1.0)
    A 10-game streak = 1.0; a 3-game streak = 0.3.

TEAM_FORM:
    abs(points_rate - 0.5) * 2
    points_rate = earned_points / (5 * 3)  -- max 15 from 5 wins
    Hot (all wins) or cold (all losses) form scores 1.0; average scores 0.

HOME_AWAY_RECORD:
    abs(points_rate - 0.5) * 2 * min(games / 5, 1.0)
    Same as TEAM_FORM but scaled down when fewer than 5 qualifying games.

HEAD_TO_HEAD:
    abs(dominant_win_rate - 0.5) * 2 * min(games / 5, 1.0)
    dominant_win_rate = max(a_wins, b_wins) / total_games
    One-sided history scores high; balanced history scores low.

SEASON_RANK:
    abs(rank - middle_rank) / half_range
    middle_rank = (n_teams + 1) / 2
    half_range  = (n_teams - 1) / 2
    1st or last scores 1.0; midtable scores 0.

XG_DELTA:
    min(abs(delta) / 15, 1.0)
    delta = goals - xG for the season.

PLAYER_SCORING:
    min(goals / 20, 1.0)
    20-goal season = 1.0.

These formulas are computed inside each generator and documented here for reference.
"""
# No runtime code needed: all formulas are computed inline in the generators.
