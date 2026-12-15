from matchday.facts.generators import (
    head_to_head,
    home_away,
    last_meeting,
    player_scoring,
    season_rank,
    streak,
    team_form,
    xg_delta,
)

ALL_GENERATORS = [
    team_form.generate,
    streak.generate,
    home_away.generate,
    head_to_head.generate,
    last_meeting.generate,
    season_rank.generate,
    xg_delta.generate,
    player_scoring.generate,
]
