from datetime import timedelta

import pytest
from builders import NOW

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.feedback import FeedbackEvent
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.picks import FEEDBACK_SHOWN, PickAnswer, past_reactions, validate_picks


def answer(*refs: str) -> PickAnswer:
    picks = [{"ref": ref, "reason": "r", "caveat": "c"} for ref in refs]
    return PickAnswer.model_validate({"picks": picks, "passed_over": "p"})


@pytest.mark.parametrize("refs", [(), ("p01",), ("p02", "p01")])
def test_valid_answers(refs: tuple[str, ...]) -> None:
    assert validate_picks(answer(*refs), {"p01", "p02"}, 2, "m") == answer(*refs)


@pytest.mark.parametrize(
    ("refs", "message"),
    [
        (("p01", "p02", "p03"), "at most 2 picks, got 3"),
        (("p01", "p01"), "picked twice"),
        (("p09",), r"unknown refs \['p09'\]"),
    ],
)
def test_invalid_answers(refs: tuple[str, ...], message: str) -> None:
    with pytest.raises(LLMOutputInvalidError, match=message):
        validate_picks(answer(*refs), {"p01", "p02", "p03"}, 2, "m")


def event(number: int, item_id: str, polarity: int, comment: str | None = None) -> FeedbackEvent:
    return FeedbackEvent.model_validate(
        {
            "item_id": item_id,
            "polarity": polarity,
            "channel": "explicit",
            "at": NOW + timedelta(days=number),
            "digest_week": None,
            "origin": f"issue#{number}",
            "comment": comment,
        }
    )


def test_past_reactions_keep_the_latest_of_each_known_item() -> None:
    events = [
        event(1, "a:1", 1),
        event(2, "a:2", 0, "Déjà lu."),
        event(3, "a:gone", 1),
        event(4, "a:1", -1, "Trop théorique."),
    ]
    reactions = past_reactions(events, {ItemId("a:1"): "One", ItemId("a:2"): "Two"})
    assert [(r.title, r.opinion, r.comment) for r in reactions] == [
        ("One", "not for me", "Trop théorique."),
        ("Two", "already known", "Déjà lu."),
    ]


def test_past_reactions_are_capped() -> None:
    count = FEEDBACK_SHOWN + 5
    events = [event(i, f"a:{i}", 1) for i in range(count)]
    reactions = past_reactions(events, {ItemId(f"a:{i}"): str(i) for i in range(count)})
    assert len(reactions) == FEEDBACK_SHOWN
    assert reactions[0].title == str(count - 1)
