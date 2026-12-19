"""New knight hero remains compatible with both accepted draft histories."""

import pytest
from pydantic import ValidationError

from cg_backend.matches.result import FinalResult
from tests.support.results import complete_payload


@pytest.mark.parametrize("rules", ["match-draft-v1", "match-draft-v2"])
def test_krampus_result_acceptance_and_knight_placement(rules):
    payload = complete_payload(rules)
    knight = next(
        hero
        for lineup in payload["draft"]["lineups"]
        for hero in lineup["heroes"]
        if hero["x"] == 1 and hero["y"] in (0, 7)
    )
    previous = knight["hero_id"]
    knight["hero_id"] = "KRAMPUS"
    for action in payload["draft"]["actions"]:
        if action["hero_id"] == previous:
            action["hero_id"] = "KRAMPUS"
    model = FinalResult.model_validate(payload)
    assert any(h.hero_id == "KRAMPUS" for team in model.draft.lineups for h in team.heroes)
    knight["x"] = 2
    with pytest.raises(ValidationError):
        FinalResult.model_validate(payload)
