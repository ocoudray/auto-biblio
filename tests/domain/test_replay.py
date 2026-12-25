from datetime import UTC, datetime

import pytest
from builders import NOW, make_features, make_item, make_run, make_verdict

from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.picks import PickedItem, PickRun
from auto_biblio.domain.replay import Replay, render_report, replay_date
from auto_biblio.domain.scout import ScoutRecord
from auto_biblio.domain.triage import LLMUsage, ScoredItem

IDEA, THEME, LOW, UNREAD, GONE = map(ItemId, ("a:idea", "a:theme", "a:low", "a:unread", "a:gone"))


def test_a_week_is_replayed_when_its_triage_ran() -> None:
    assert replay_date("2026-W41", make_run("2026-W41", (), NOW)) == NOW
    assert replay_date("2026-W41", None) == datetime(2026, 10, 11, 12, tzinfo=UTC)


def test_an_impossible_week_is_refused() -> None:
    with pytest.raises(ValueError, match="week"):
        replay_date("2026-W60", None)


def record(item_id: ItemId, impact: int) -> ScoutRecord:
    return ScoutRecord(
        item_id=item_id,
        impact=impact,
        kind="method",
        reason="New rule." if impact > 3 else None,
        model_id="t:haiku",
        prompt_version="scout_v1",
        judged_at=NOW,
    )


def usage(role: str, model: str, tokens: int) -> LLMUsage:
    return LLMUsage(
        role=role,
        model_id=model,
        input_tokens=tokens,
        output_tokens=10,
        cost_usd=0,
        cached=False,
    )


def candidate(item_id: ItemId, **extra: object) -> ScoredItem:
    base: dict[str, object] = {
        "item_id": item_id,
        "features": make_features(item_id),
        "prescore": 0.5,
    }
    return ScoredItem.model_validate(base | extra)


def replay(*, committee: bool = True) -> Replay:
    run = make_run(
        "2026-W41",
        (
            candidate(
                IDEA,
                via="scout",
                slot="landmark",
                verdict=make_verdict(impact=5, evidence="claim_only", reason="Changes training."),
            ),
            candidate(THEME, via="profile", slot="theme", verdict=make_verdict()),
            candidate(LOW, via="popular"),
        ),
    ).model_copy(update={"degradations": ("fallback triage: x",)})
    entry = PickedItem(item_id=IDEA, reason="Tout.", caveat="Rien de mesuré.")
    picks = PickRun(
        week="2026-W41",
        run_id="r",
        generated_at=NOW,
        landmarks=(entry,),
        picks=(PickedItem(item_id=THEME, reason="Utile.", caveat="Court."),),
        passed_over="Le reste est mineur.",
        usage=usage("pick", "t:opus", 5),
    )
    titles = {IDEA: "A | bold idea", THEME: "Theme", LOW: "Low", UNREAD: "Unread"}
    return Replay(
        as_of=NOW,
        run=run,
        picks=picks if committee else None,
        scout={r.item_id: r for r in (record(IDEA, 5), record(THEME, 2), record(LOW, 0))},
        items={i: make_item(item_id=i, title=title) for i, title in titles.items()},
        new_items=(IDEA, THEME, LOW, UNREAD),
        expected=(IDEA, UNREAD, GONE),
        usage=(usage("scout", "t:haiku", 100), usage("scout", "t:haiku", 200)),
        seconds={"scout": 75.0, "triage": 3.2},
        notes=("scout: slow",),
    )


def test_the_report_measures_the_scouting() -> None:
    report = render_report(replay())
    assert "2026-W41" in report
    assert "3 nouveautés lues sur 4 (75 %)" in report
    assert "| 0 | 1 |" in report
    assert "| 5 | 1 |" in report
    assert "Notes 4 et 5 : 33,3 % des nouveautés lues" in report
    assert "| scout | t:haiku | 2 | 300 | 20 |" in report
    assert "| scout | 1 min 15 s |" in report


def test_the_report_lists_the_candidates_and_the_committee() -> None:
    report = render_report(replay())
    assert "| scout | 5 | 5 | claim_only | landmark | [A \\| bold idea](" in report
    assert "| popular | 0 | - | - | - | [Low](" in report
    ideas, picks = report.index("### Idées marquantes"), report.index("### Pour tes thèmes")
    assert ideas < report.index("Rien de mesuré.") < picks < report.index("Court.")
    assert "Le reste est mineur." in report
    assert "fallback triage: x" in report
    assert "scout: slow" in report


def test_the_report_follows_the_expected_items() -> None:
    report = render_report(replay())
    assert "- a:idea : candidat (scout)" in report
    assert "- a:unread : absent (non lu par le repérage)" in report
    assert "- a:gone : absent (inconnu à cette date)" in report


def test_an_expected_item_left_out_shows_its_scouting() -> None:
    given = replay()
    run = given.run.model_copy(update={"items": given.run.items[:1]})
    report = render_report(given.model_copy(update={"run": run, "expected": (THEME,)}))
    assert "- a:theme : absent (repérage : 2)" in report


def test_a_replay_without_committee_nor_reading() -> None:
    given = replay(committee=False).model_copy(update={"scout": {}, "new_items": ()})
    report = render_report(given)
    assert "Le comité n'a pas répondu." in report
    assert "0 nouveautés lues sur 0" in report
