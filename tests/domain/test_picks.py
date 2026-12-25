from datetime import timedelta

import pytest
from builders import NOW

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.feedback import FeedbackEvent
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.picks import (
    FEEDBACK_SHOWN,
    PickAnswer,
    PickRun,
    past_reactions,
    validate_picks,
)
from auto_biblio.domain.triage import LLMUsage


def entries(refs: tuple[str, ...]) -> list[dict[str, str]]:
    return [{"ref": ref, "reason": "r", "caveat": "c"} for ref in refs]


def answer(picks: tuple[str, ...] = (), landmarks: tuple[str, ...] = ()) -> PickAnswer:
    return PickAnswer.model_validate(
        {"landmarks": entries(landmarks), "picks": entries(picks), "passed_over": "p"}
    )


def check(given: PickAnswer) -> PickAnswer:
    return validate_picks(
        given,
        {"p01", "p02", "p03", "p04"},
        {"p01", "p03", "p04"},
        max_picks=2,
        max_landmarks=2,
        model_id="m",
    )


@pytest.mark.parametrize(
    ("picks", "landmarks"),
    [((), ()), (("p01",), ()), (("p02", "p01"), ("p03",)), ((), ("p03", "p01"))],
)
def test_valid_answers(picks: tuple[str, ...], landmarks: tuple[str, ...]) -> None:
    assert check(answer(picks, landmarks)) == answer(picks, landmarks)


@pytest.mark.parametrize(
    ("picks", "landmarks", "message"),
    [
        (("p01", "p02", "p03"), (), "at most 2 picks, got 3"),
        ((), ("p01", "p03", "p04"), "at most 2 landmarks, got 3"),
        (("p01", "p01"), (), "p01 is picked twice"),
        ((), ("p01", "p01"), "p01 is picked twice"),
        (("p01",), ("p01",), "p01 is in both lists"),
        ((), ("p02",), "p02 is not a landmark"),
        (("p09",), ("p08",), r"unknown refs \['p08', 'p09'\]"),
    ],
)
def test_invalid_answers(picks: tuple[str, ...], landmarks: tuple[str, ...], message: str) -> None:
    with pytest.raises(LLMOutputInvalidError, match=message):
        check(answer(picks, landmarks))


def journal(**overrides: object) -> PickRun:
    usage = LLMUsage(
        role="pick", model_id="m", input_tokens=1, output_tokens=1, cost_usd=0, cached=False
    )
    base: dict[str, object] = {
        "week": "2026-W41",
        "run_id": "r",
        "generated_at": NOW,
        "picks": [{"item_id": "a:1", "reason": "r", "caveat": "c"}],
        "passed_over": "p",
        "usage": usage,
    }
    return PickRun.model_validate(base | overrides)


def test_an_older_journal_has_no_landmark() -> None:
    assert journal().landmarks == ()


def test_landmarks_come_before_the_picks() -> None:
    run = journal(landmarks=[{"item_id": "a:2", "reason": "r", "caveat": "c"}])
    assert run.item_ids() == ("a:2", "a:1")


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
