import math
from datetime import timedelta

import pytest
from builders import NOW, make_signal, make_verdict

from auto_biblio.domain.features import FeatureVector, ThemeId
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.scoring import (
    ThemeAnchors,
    fixed_final_score,
    llm_relevance,
    popularity,
    prescore,
    relevance,
    theme_similarities,
    velocity,
)
from auto_biblio.repo_config.triage import ScoringWeights

T1, T2 = ThemeId("t1"), ThemeId("t2")
WEEK_AGO = NOW - timedelta(days=7)


def features(**overrides: object) -> FeatureVector:
    base: dict[str, object] = {
        "item_id": ItemId("arxiv:1"),
        "family": "paper",
        "context_level": "abstract",
        "theme_similarity": {},
        "theme_percentile": {},
        "relevance": 0.8,
        "popularity": 0.5,
        "source_count": 2,
        "watched": True,
        "revenant": False,
        "age_days": 1.0,
    }
    return FeatureVector.model_validate(base | overrides)


def test_similarity_takes_best_anchor() -> None:
    anchors = [
        ThemeAnchors(theme=T1, weight=1.0, vectors=((1.0, 0.0), (0.0, 1.0))),
        ThemeAnchors(theme=T2, weight=1.0, vectors=((-1.0, 0.0),)),
    ]
    sims = theme_similarities((0.0, 1.0), anchors)
    assert sims == {T1: pytest.approx(1.0), T2: pytest.approx(0.0)}


def test_relevance_applies_theme_weight() -> None:
    assert relevance({T1: 0.9, T2: 0.8}, {T1: 0.5, T2: 1.0}) == pytest.approx(0.8)
    assert relevance({}, {}) == 0.0


def test_velocity_new_item_single_observation() -> None:
    history = [make_signal(value=800, observed_at=NOW)]
    born = NOW - timedelta(days=2)
    result = velocity(history, WEEK_AGO, NOW, first_seen=born, published_at=born)
    assert result == pytest.approx(math.log1p(800 / 2))


def test_velocity_new_item_keeps_the_votes_of_its_first_observation() -> None:
    history = [
        make_signal(kind="hf_upvotes", value=170, observed_at=NOW - timedelta(days=4)),
        make_signal(kind="hf_upvotes", value=280, observed_at=NOW),
    ]
    born = NOW - timedelta(days=4)
    result = velocity(history, WEEK_AGO, NOW, first_seen=born, published_at=None)
    assert result == pytest.approx(math.log1p(280 / 4))


def test_velocity_spreads_the_stars_of_an_old_repository_found_this_week() -> None:
    history = [make_signal(value=50_000, observed_at=NOW)]
    result = velocity(
        history,
        WEEK_AGO,
        NOW,
        first_seen=NOW - timedelta(days=2),
        published_at=NOW - timedelta(days=1000),
    )
    assert result == pytest.approx(math.log1p(50))


def test_velocity_prefers_the_observed_growth_of_an_old_repository_taking_off() -> None:
    history = [
        make_signal(value=1000, observed_at=NOW - timedelta(days=2)),
        make_signal(value=3000, observed_at=NOW),
    ]
    result = velocity(
        history,
        WEEK_AGO,
        NOW,
        first_seen=NOW - timedelta(days=2),
        published_at=NOW - timedelta(days=1000),
    )
    assert result == pytest.approx(math.log1p(2000 / 2))


def test_velocity_counts_only_the_observed_stars_of_a_repository_of_unknown_age() -> None:
    first_seen = NOW - timedelta(days=2)
    history = [
        make_signal(value=51_600, observed_at=first_seen),
        make_signal(value=51_620, observed_at=NOW),
    ]
    grown = velocity(history, WEEK_AGO, NOW, first_seen=first_seen, published_at=None)
    assert grown == pytest.approx(math.log1p(20 / 2))
    alone = velocity(history[:1], WEEK_AGO, NOW, first_seen=first_seen, published_at=None)
    assert alone is None


def test_velocity_ranks_more_votes_per_day_first_whatever_the_age() -> None:
    def speed(value: int, days: int) -> float | None:
        born = NOW - timedelta(days=days)
        history = [make_signal(value=value, observed_at=NOW)]
        return velocity(history, WEEK_AGO, NOW, first_seen=born, published_at=born)

    older, newer = speed(280, 4), speed(50, 1)
    assert older is not None
    assert newer is not None
    assert older > newer


def test_velocity_delta_over_window() -> None:
    history = [
        make_signal(value=100, observed_at=NOW - timedelta(days=10)),
        make_signal(value=150, observed_at=NOW - timedelta(days=3)),
        make_signal(value=200, observed_at=NOW),
    ]
    old = NOW - timedelta(days=40)
    result = velocity(history, WEEK_AGO, NOW, first_seen=old, published_at=old)
    assert result == pytest.approx(math.log1p(100 / 7))


def test_velocity_old_item_two_observations_in_window() -> None:
    history = [
        make_signal(value=10, observed_at=NOW - timedelta(days=4)),
        make_signal(value=30, observed_at=NOW),
    ]
    old = NOW - timedelta(days=40)
    result = velocity(history, WEEK_AGO, NOW, first_seen=old, published_at=old)
    assert result == pytest.approx(math.log1p(20 / 4))


def test_velocity_negative_delta_clamped() -> None:
    history = [
        make_signal(value=50, observed_at=NOW - timedelta(days=8)),
        make_signal(value=40, observed_at=NOW),
    ]
    old = NOW - timedelta(days=60)
    assert velocity(history, WEEK_AGO, NOW, first_seen=old, published_at=old) == 0.0


def test_velocity_none_without_observation() -> None:
    history = [make_signal(observed_at=NOW - timedelta(days=30))]
    old = NOW - timedelta(days=30)
    assert velocity(history, WEEK_AGO, NOW, first_seen=old, published_at=old) is None


def test_no_signal_is_neutral() -> None:
    assert popularity({}, {}, neutral=0.5) == 0.5
    assert popularity({"gh_stars": None}, {"gh_stars": [1.0]}, neutral=0.5) == 0.5


def test_popularity_takes_max_kind() -> None:
    result = popularity(
        {"gh_stars": 1.0, "hn_points": 5.0},
        {"gh_stars": [1.0, 2.0, 3.0, 4.0], "hn_points": [1.0, 2.0, 3.0, 4.0]},
        neutral=0.5,
    )
    assert result == 1.0


def test_prescore_formula() -> None:
    weights = ScoringWeights()
    # 0.60 x 0.8 + 0.25 x 0.5 + 0.10 x 0.5 + 0.15 x 1
    assert prescore(features(), weights) == pytest.approx(0.48 + 0.125 + 0.05 + 0.15)


def test_llm_relevance_scales_to_unit() -> None:
    verdict = make_verdict(scores={T1: 5, T2: 4})
    assert llm_relevance(verdict, {T1: 0.5, T2: 1.0}) == pytest.approx(0.8)
    empty = verdict.model_copy(update={"relevance": {}})
    assert llm_relevance(empty, {T1: 1.0}) == 0.0


def test_fixed_final_score() -> None:
    assert fixed_final_score(0.5, 1.0, 0.6) == pytest.approx(0.8)
