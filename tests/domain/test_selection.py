from datetime import datetime, timedelta

import pytest
from builders import NOW, make_item, make_verdict

from auto_biblio.domain.features import FeatureVector, SourceFamily, ThemeId
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.models import Item, Sighting
from auto_biblio.domain.selection import (
    allocate,
    display_theme,
    final_selection,
    is_excluded,
    is_revenant,
    preselect,
)
from auto_biblio.domain.triage import ScoredItem, TriageVerdict
from auto_biblio.repo_config.triage import RevenantConfig, TriageConfig

CFG = TriageConfig()
T1, T2 = ThemeId("t1"), ThemeId("t2")
WEIGHTS = {T1: 1.0, T2: 1.0}
WINDOW_START = NOW - timedelta(days=7)


def fv(  # noqa: PLR0913 - test builder
    item_id: str,
    *,
    family: SourceFamily = "paper",
    relevance: float = 0.9,
    popularity: float = 0.5,
    revenant: bool = False,
    pct: dict[ThemeId, float] | None = None,
) -> FeatureVector:
    return FeatureVector(
        item_id=ItemId(item_id),
        family=family,
        context_level="abstract",
        theme_similarity={},
        theme_percentile=pct if pct is not None else {T1: relevance},
        relevance=relevance,
        popularity=popularity,
        source_count=1,
        watched=False,
        revenant=revenant,
        age_days=1,
    )


def test_excluded_whole_word_only() -> None:
    assert is_excluded(make_item(title="Crypto markets and LLMs"), ["crypto"])
    assert not is_excluded(make_item(title="Cryptography for agents"), ["crypto"])
    assert is_excluded(make_item(title="x", summary="about crypto"), ["", "crypto"])
    assert not is_excluded(make_item(title="x", summary=None), [])


def old_item(*, extra_family: bool = False) -> Item:
    item = make_item(source_type="arxiv", seen_at=NOW - timedelta(days=60))
    if not extra_family:
        return item
    hn = Sighting(
        source="hn", source_type="hackernews", seen_at=NOW - timedelta(days=1), origin_url="x"
    )
    return item.model_copy(update={"sightings": (*item.sightings, hn)})


def revenant(item: Item, popularity: float, last_shown: datetime | None = None) -> bool:
    return is_revenant(
        item,
        item_popularity=popularity,
        window_start=WINDOW_START,
        now=NOW,
        cfg=RevenantConfig(),
        last_shown=last_shown,
    )


def test_revenant_by_popularity() -> None:
    assert revenant(old_item(), 0.95)
    assert not revenant(old_item(), 0.5)


def test_revenant_by_new_family() -> None:
    assert revenant(old_item(extra_family=True), 0.1)


def test_revenant_new_family_needs_old_sighting() -> None:
    item = make_item(source_type="hackernews", seen_at=NOW - timedelta(days=1))
    item = item.model_copy(update={"published_at": NOW - timedelta(days=90)})
    assert not revenant(item, 0.1)


def test_revenant_cooldown() -> None:
    assert not revenant(old_item(), 0.99, last_shown=NOW - timedelta(weeks=3))
    assert revenant(old_item(), 0.99, last_shown=NOW - timedelta(weeks=9))


def test_young_item_never_revenant() -> None:
    assert not revenant(make_item(seen_at=NOW - timedelta(days=5)), 1.0)


def prescores(features: list[FeatureVector]) -> dict[ItemId, float]:
    return {f.item_id: f.relevance for f in features}


def test_relevance_gate() -> None:
    features = [fv("a:1", relevance=0.9), fv("a:2", relevance=0.5)]
    assert preselect(features, prescores(features), frozenset(), CFG, 50) == ("a:1",)


def test_family_floor_reserves_slots() -> None:
    papers = [fv(f"p:{i:03}", relevance=0.95) for i in range(200)]
    repos = [fv(f"r:{i}", family="repo", relevance=0.76) for i in range(3)]
    features = papers + repos
    chosen = preselect(features, prescores(features), frozenset(), CFG, 50)
    assert len(chosen) == 50
    assert {"r:0", "r:1", "r:2"} <= set(chosen)
    assert chosen[0] == "p:000"


def test_already_shown_skipped_unless_revenant() -> None:
    features = [fv("a:1"), fv("a:2", revenant=True)]
    shown = frozenset({ItemId("a:1"), ItemId("a:2")})
    assert preselect(features, prescores(features), shown, CFG, 50) == ("a:2",)


SMALL = TriageConfig(candidates=6, scout_slots=2, popular_slots=2, family_floor=0)


def places(
    features: list[FeatureVector],
    impacts: dict[str, int] | None = None,
    *,
    shown: tuple[str, ...] = (),
    judged: tuple[str, ...] = (),
    cfg: TriageConfig = SMALL,
) -> dict[str, str]:
    found = allocate(
        features,
        prescores(features),
        {ItemId(i): n for i, n in (impacts or {}).items()},
        shown=frozenset(map(ItemId, shown)),
        judged=frozenset(map(ItemId, judged)),
        cfg=cfg,
    )
    return {str(item_id): via for item_id, via in found.items()}


def test_scout_places_go_to_the_best_impacts() -> None:
    features = [fv(f"a:{i}", relevance=0.0) for i in range(4)]
    found = places(features, {"a:0": 2, "a:1": 3, "a:2": 4, "a:3": 5})
    assert found == {"a:3": "scout", "a:2": "scout"}
    assert list(found) == ["a:3", "a:2"]


def test_equal_impacts_are_ranked_by_popularity_then_prescore() -> None:
    features = [
        fv("a:1", popularity=0.4, relevance=0.2),
        fv("a:2", popularity=0.4, relevance=0.3),
        fv("a:3", popularity=0.45, relevance=0.1),
    ]
    assert list(places(features, {"a:1": 3, "a:2": 3, "a:3": 3})) == ["a:3", "a:2"]


def test_an_impact_under_three_never_uses_a_scout_place() -> None:
    assert places([fv("a:1")], {"a:1": 2}) == {"a:1": "profile"}


def test_popular_places_rotate_over_the_families() -> None:
    features = [fv(f"d:{i}", family="discussion", relevance=0.0, popularity=0.99) for i in range(3)]
    features.append(fv("p:1", relevance=0.0, popularity=0.97))
    assert places(features) == {"p:1": "popular", "d:0": "popular"}


def test_popular_places_go_on_with_the_families_left() -> None:
    features = [
        fv(f"d:{i}", family="discussion", relevance=0.0, popularity=0.9 + i / 100) for i in range(3)
    ]
    assert list(places(features)) == ["d:2", "d:1"]


def test_popular_places_skip_items_judged_off_topic() -> None:
    features = [
        fv("d:1", relevance=0.0, popularity=0.99),
        fv("d:2", relevance=0.0, popularity=0.98),
        fv("d:3", relevance=0.0, popularity=0.97),
        fv("d:4", relevance=0.0, popularity=SMALL.neutral_popularity),
        fv("d:5", relevance=0.0, popularity=0.2),
    ]
    cfg = SMALL.model_copy(update={"popular_slots": 4})
    assert places(features, {"d:1": 0, "d:2": 1}, cfg=cfg) == {"d:2": "popular", "d:3": "popular"}


def test_free_places_go_to_the_profile() -> None:
    features = [fv(f"a:{i}", relevance=0.8 + i / 100) for i in range(10)]
    found = places(features)
    assert list(found) == ["a:9", "a:8", "a:7", "a:6", "a:5", "a:4"]
    assert set(found.values()) == {"profile"}


def test_the_family_floor_never_exceeds_the_places_left() -> None:
    features = [fv(f"a:{i}", popularity=0.9) for i in range(10)]
    cfg = SMALL.model_copy(update={"popular_slots": 4, "family_floor": 5})
    assert len(places(features, {"a:0": 5, "a:1": 5}, cfg=cfg)) == cfg.candidates


def test_judged_items_only_come_back_through_popularity() -> None:
    features = [fv("a:1"), fv("a:2", popularity=0.99)]
    assert places(features, {"a:1": 5, "a:2": 5}, judged=("a:1", "a:2")) == {"a:2": "popular"}


def test_shown_items_need_to_be_revenants() -> None:
    features = [
        fv("a:1", popularity=0.99),
        fv("a:2", revenant=True),
        fv("a:3", popularity=0.99, revenant=True),
    ]
    found = places(features, {"a:1": 5, "a:2": 5}, shown=("a:1", "a:2", "a:3"))
    assert found == {"a:2": "scout", "a:3": "popular"}


def verdict(scores: dict[ThemeId, int], **overrides: object) -> TriageVerdict:
    return make_verdict("i", scores, **overrides)


def scored(
    item_id: str,
    final: float,
    scores: dict[ThemeId, int] | None = None,
    **overrides: object,
) -> ScoredItem:
    return ScoredItem(
        item_id=ItemId(item_id),
        features=fv(item_id),
        prescore=0.5,
        verdict=verdict(scores, **overrides) if scores is not None else None,
        final_score=final,
    )


def selected_ids(items: tuple[ScoredItem, ...]) -> list[str]:
    return [s.item_id for s in items if s.slot is not None]


def test_llm_gate_drops_offtopic() -> None:
    result = final_selection(
        [scored("a:1", 0.9, {T1: 1}), scored("a:2", 0.5, {T1: 3})], WEIGHTS, CFG, 3
    )
    assert selected_ids(result) == ["a:2"]
    assert len(result) == 2


def test_per_theme_quota() -> None:
    items = [scored(f"a:{i}", 1 - i / 10, {T1: 5}) for i in range(6)]
    items.append(scored("b:1", 0.1, {T2: 5}))
    result = final_selection(items, WEIGHTS, CFG, 3)
    assert selected_ids(result) == ["a:0", "a:1", "a:2", "a:3", "b:1"]
    assert result[-1].theme == T2


def test_total_quota() -> None:
    cfg = TriageConfig(selected=4, per_theme_max=4)
    items = [scored(f"a:{i}", 1 - i / 10, {T1: 5}) for i in range(3)]
    items += [scored(f"b:{i}", 0.5 - i / 10, {T2: 5}) for i in range(3)]
    assert len(selected_ids(final_selection(items, WEIGHTS, cfg, 3))) == 4


def test_short_digest_not_padded() -> None:
    assert selected_ids(final_selection([scored("a:1", 0.9, {T1: 4})], WEIGHTS, CFG, 3)) == ["a:1"]


def test_unverified_item_uses_features_theme() -> None:
    item = scored("a:1", 0.4)
    assert final_selection([item], WEIGHTS, CFG, 3)[0].theme == T1


def test_display_theme_none_without_theme() -> None:
    item = scored("a:1", 0.4).model_copy(update={"features": fv("a:1", pct={})})
    assert display_theme(item, WEIGHTS) is None
    assert final_selection([item], WEIGHTS, CFG, 3)[0].slot is None


def test_display_theme_uses_weights() -> None:
    item = scored("a:1", 0.4, {T1: 4, T2: 3})
    assert display_theme(item, {T1: 0.5, T2: 1.0}) == T2


def slots(items: list[ScoredItem], cfg: TriageConfig = CFG) -> dict[str, str | None]:
    return {str(s.item_id): s.slot for s in final_selection(items, WEIGHTS, cfg, 3)}


@pytest.mark.parametrize(
    ("relevance", "impact", "slot"),
    [(3, 4, "landmark"), (3, 3, "theme"), (2, 5, "landmark"), (2, 4, "theme"), (0, 4, None)],
)
def test_landmark_bar_depends_on_the_themes(relevance: int, impact: int, slot: str | None) -> None:
    assert slots([scored("a:1", 0.5, {T1: relevance}, impact=impact)]) == {"a:1": slot}


def test_an_off_theme_landmark_has_no_theme() -> None:
    items = [scored("a:1", 0.5, {T1: 2}, impact=5), scored("a:2", 0.5, {T1: 3}, impact=5)]
    assert [s.theme for s in final_selection(items, WEIGHTS, CFG, 3)] == [None, T1]


def test_landmarks_do_not_use_the_theme_quotas() -> None:
    items = [scored(f"a:{i}", 0.5, {T1: 5}) for i in range(CFG.per_theme_max)]
    found = slots([scored("l:1", 0.9, {T1: 5}, impact=5), *items])
    assert found == {"l:1": "landmark", **{f"a:{i}": "theme" for i in range(CFG.per_theme_max)}}


def test_landmarks_are_capped() -> None:
    items = [scored(f"five:{i}", 0.1, {T1: 5}, impact=5, evidence="claim_only") for i in range(5)]
    items += [
        scored("solid", 0.2, {T1: 5}, impact=4, evidence="solid"),
        scored("partial:1", 0.4, {T1: 5}, impact=4, evidence="partial"),
        scored("partial:2", 0.3, {T1: 5}, impact=4, evidence="partial"),
        scored("claim:1", 0.9, {T1: 5}, impact=4, evidence="claim_only"),
        scored("claim:2", 0.8, {T1: 0}, impact=4, evidence="claim_only"),
    ]
    found = slots(items)
    landmarks = {item_id for item_id, slot in found.items() if slot == "landmark"}
    assert landmarks == {*(f"five:{i}" for i in range(5)), "solid", "partial:1", "partial:2"}
    assert found["claim:1"] == "theme"
    assert found["claim:2"] is None


def test_an_unjudged_item_is_never_a_landmark() -> None:
    assert slots([scored("a:1", 0.9)]) == {"a:1": "theme"}
