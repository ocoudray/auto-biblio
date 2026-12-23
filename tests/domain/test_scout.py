from datetime import timedelta

import pytest
from builders import NOW, make_item

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.scout import ScoutBatch, ScoutVerdict, coverage, pending, validate_scout


def batch(*pairs: tuple[str, int], reason: str | None = None) -> ScoutBatch:
    return ScoutBatch(
        verdicts=tuple(
            ScoutVerdict(ref=ref, impact=impact, kind="method", reason=reason)
            for ref, impact in pairs
        )
    )


def test_validation_accepts_long_or_missing_reasons() -> None:
    refs = frozenset({"s01"})
    wordy = batch(("s01", 4), reason="word " * 60)
    silent = batch(("s01", 4))
    assert validate_scout(wordy, refs, "m") == wordy
    assert validate_scout(silent, refs, "m") == silent


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (batch(), "missing ['s01']"),
        (batch(("s01", 1), ("s01", 2)), "repeated ['s01']"),
        (batch(("s01", 1), ("s09", 1)), "extra ['s09']"),
        (batch(("s01", 6)), "s01: impact must be between 0 and 5"),
    ],
)
def test_validation_rejects_wrong_refs_and_scores(answer: ScoutBatch, problem: str) -> None:
    with pytest.raises(LLMOutputInvalidError) as excinfo:
        validate_scout(answer, frozenset({"s01"}), "m")
    assert problem in str(excinfo.value)


def test_an_unknown_kind_does_not_reject_the_batch() -> None:
    answer = '{"verdicts": [{"ref": "s01", "impact": 4, "kind": "dataset"}]}'
    assert ScoutBatch.model_validate_json(answer).verdicts[0].kind == "other"


def test_pending_is_recent_unjudged_not_excluded_oldest_first() -> None:
    old = make_item(item_id="arxiv:1", seen_at=NOW - timedelta(days=8))
    late = make_item(item_id="arxiv:2", seen_at=NOW)
    early = make_item(item_id="arxiv:3", seen_at=NOW - timedelta(days=2))
    judged = make_item(item_id="arxiv:4", seen_at=NOW)
    crypto = make_item(item_id="arxiv:5", title="Crypto markets", seen_at=NOW)
    found = pending(
        [old, late, early, judged, crypto], {judged.id}, NOW - timedelta(days=7), ["crypto"]
    )
    assert [i.id for i in found] == ["arxiv:3", "arxiv:2"]


def test_coverage_counts_recent_items_only() -> None:
    items = [make_item(item_id=f"arxiv:{n}") for n in range(4)]
    old = make_item(item_id="arxiv:9", seen_at=NOW - timedelta(days=30))
    assert coverage([*items, old], {items[0].id}, NOW - timedelta(days=7)) == 0.25


def test_coverage_is_full_when_nothing_is_new() -> None:
    assert coverage([], frozenset[ItemId](), NOW) == 1.0
