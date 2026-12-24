"""Selection of the triage: exclusions, revenants, candidate places and quotas."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from itertools import islice, zip_longest

from auto_biblio.domain.features import FAMILIES, FAMILY_OF, FeatureVector, SourceFamily, ThemeId
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.models import Item
from auto_biblio.domain.triage import CandidateVia, Evidence, ScoredItem, TriageVerdict
from auto_biblio.repo_config.triage import RevenantConfig, TriageConfig

SCOUT_MIN_IMPACT = 3
"""Lowest scouting impact worth one of the scouting places."""
_EVIDENCE_RANK: Mapping[Evidence, int] = {"solid": 0, "partial": 1, "claim_only": 2}


def is_excluded(item: Item, rules: Sequence[str]) -> bool:
    """Tell whether an exclusion rule matches an item's title or summary.

    Matching is case-insensitive and on whole words: `crypto` excludes "crypto markets"
    but not "cryptography".

    Args:
        item: The item.
        rules: Exclusion phrases.

    Returns:
        True if any rule matches.
    """
    text = f"{item.title}\n{item.summary or ''}"
    return any(
        re.search(rf"\b{re.escape(rule)}\b", text, flags=re.IGNORECASE) for rule in rules if rule
    )


def is_revenant(  # noqa: PLR0913 - every argument is a distinct input of the rule
    item: Item,
    *,
    item_popularity: float,
    window_start: datetime,
    now: datetime,
    cfg: RevenantConfig,
    last_shown: datetime | None,
) -> bool:
    """Tell whether an old item comes back into fashion.

    Args:
        item: The item.
        item_popularity: Its popularity over the window.
        window_start: Start of the window.
        now: Current time.
        cfg: The revenant rule.
        last_shown: When the item was last shown in a digest, if ever.

    Returns:
        True if the item is old enough, out of its cooldown, and either very popular over
        the window or newly seen by a family that had never seen it.
    """
    born = item.published_at or item.first_seen
    if now - born < timedelta(days=cfg.min_age_days):
        return False
    if last_shown is not None and now - last_shown < timedelta(weeks=cfg.cooldown_weeks):
        return False
    if item_popularity >= cfg.min_popularity:
        return True
    return bool(_new_families(item, window_start))


def _new_families(item: Item, window_start: datetime) -> set[SourceFamily]:
    before: set[SourceFamily] = {
        FAMILY_OF[s.source_type] for s in item.sightings if s.seen_at < window_start
    }
    recent: set[SourceFamily] = {
        FAMILY_OF[s.source_type] for s in item.sightings if s.seen_at >= window_start
    }
    return recent - before if before else set[SourceFamily]()


def _ranked(
    features: Sequence[FeatureVector], prescores: Mapping[ItemId, float]
) -> list[FeatureVector]:
    return sorted(features, key=lambda f: (-prescores[f.item_id], f.item_id))


def preselect(
    features: Sequence[FeatureVector],
    prescores: Mapping[ItemId, float],
    shown: frozenset[ItemId],
    cfg: TriageConfig,
    limit: int,
) -> tuple[ItemId, ...]:
    """Pick the candidates closest to the profile.

    Items must pass the relevance gate and must not have been shown before (unless they
    are revenants). Each family first gets up to `family_floor` slots from its own top,
    then the remaining slots go to the best prescores overall: percentiles equalize the
    scales of the families, not their volumes.

    Args:
        features: Features of every item of the window.
        prescores: Prescore of every item.
        shown: Items already shown in a previous digest.
        cfg: The triage configuration.
        limit: How many candidates to pick at most.

    Returns:
        The candidates, best prescore first.
    """
    eligible = [
        f
        for f in _ranked(features, prescores)
        if f.relevance >= cfg.relevance_gate and (f.item_id not in shown or f.revenant)
    ]
    chosen: set[ItemId] = set()
    for family in FAMILIES:
        in_family = [f.item_id for f in eligible if f.family == family]
        chosen.update(in_family[: min(cfg.family_floor, limit - len(chosen))])
    for f in eligible:
        if len(chosen) >= limit:
            break
        chosen.add(f.item_id)
    return tuple(f.item_id for f in eligible if f.item_id in chosen)


def allocate(  # noqa: PLR0913 - every argument is a distinct input of the rule
    features: Sequence[FeatureVector],
    prescores: Mapping[ItemId, float],
    impacts: Mapping[ItemId, int],
    *,
    shown: frozenset[ItemId],
    judged: frozenset[ItemId],
    cfg: TriageConfig,
) -> dict[ItemId, CandidateVia]:
    """Share the candidate places between scouting, popularity and profile, in that order.

    Popularity is the safety net of the scouting: it also takes items nobody scouted, and is
    the only way back for an item judged in a previous week. The profile takes its own places
    and all those left free.

    Args:
        features: Features of every item of the window.
        prescores: Prescore of every item.
        impacts: Impact given by the scouting, for the items it read.
        shown: Items already shown in a previous digest; only revenants come back.
        judged: Items a jury already rated in a previous week.
        cfg: The triage configuration.

    Returns:
        How each candidate got its place, in the order the places were given.
    """
    eligible = [f for f in features if f.item_id not in shown or f.revenant]
    places: dict[ItemId, CandidateVia] = {}
    scouted = sorted(
        (
            f
            for f in eligible
            if f.item_id not in judged and impacts.get(f.item_id, 0) >= SCOUT_MIN_IMPACT
        ),
        key=lambda f: (-impacts[f.item_id], -f.popularity, -prescores[f.item_id], f.item_id),
    )
    places.update({f.item_id: "scout" for f in scouted[: cfg.scout_slots]})
    popular = [
        f
        for f in eligible
        if f.item_id not in places
        and f.popularity > cfg.neutral_popularity
        and impacts.get(f.item_id, 1) >= 1
    ]
    places.update(dict.fromkeys(_rotate(popular, cfg.popular_slots), "popular"))
    rest = [f for f in eligible if f.item_id not in places and f.item_id not in judged]
    profile = preselect(rest, prescores, shown, cfg, cfg.candidates - len(places))
    places.update(dict.fromkeys(profile, "profile"))
    return places


def _rotate(features: Sequence[FeatureVector], limit: int) -> list[ItemId]:
    """Take the most popular item of each family in turn: discussions outnumber the rest."""
    ranked = sorted(features, key=lambda f: (-f.popularity, f.item_id))
    queues = [[f.item_id for f in ranked if f.family == family] for family in FAMILIES]
    turns = (item_id for turn in zip_longest(*queues) for item_id in turn if item_id is not None)
    return list(islice(turns, limit))


def display_theme(item: ScoredItem, weights: Mapping[ThemeId, float]) -> ThemeId | None:
    """Choose the theme an item is listed under in the digest.

    Args:
        item: The scored item.
        weights: Weight of each theme.

    Returns:
        The theme maximizing `weight x LLM relevance`, or `weight x percentile` for an item
        the LLM did not triage; None if no theme applies.
    """
    scores = (
        {t: weights.get(t, 0.0) * s for t, s in item.verdict.scores().items()}
        if item.verdict is not None
        else {t: weights.get(t, 0.0) * p for t, p in item.features.theme_percentile.items()}
    )
    if not scores:
        return None
    return max(sorted(scores), key=lambda t: scores[t])


def passes_llm_gate(item: ScoredItem, llm_gate: int) -> bool:
    """Tell whether the LLM found an item relevant enough (untriaged items pass).

    Args:
        item: The scored item.
        llm_gate: Items whose best LLM relevance is at most this are dropped.

    Returns:
        True if the item may be selected.
    """
    if item.verdict is None:
        return True
    return max(item.verdict.scores().values(), default=0) > llm_gate


def pick_landmarks(
    scored: Sequence[ScoredItem], cfg: TriageConfig, relevance_threshold: int
) -> tuple[ScoredItem, ...]:
    """Pick the ideas that could matter to the whole community.

    The bar is higher outside the themes. An item the jury did not rate never qualifies.

    Args:
        scored: Every candidate.
        cfg: The triage configuration.
        relevance_threshold: Lowest LLM relevance (0-5) of an item of a theme.

    Returns:
        At most `landmark_max` items: by impact, then evidence, then final score.
    """
    ranked: list[tuple[int, int, float, ItemId, ScoredItem]] = []
    for item in scored:
        verdict = item.verdict
        if verdict is None or verdict.impact is None:
            continue
        bar = (
            cfg.landmark_impact
            if _on_theme(verdict, relevance_threshold)
            else cfg.landmark_impact_off_theme
        )
        if verdict.impact >= bar:
            evidence = _EVIDENCE_RANK[verdict.evidence or "claim_only"]
            ranked.append(
                (-verdict.impact, evidence, -(item.final_score or 0.0), item.item_id, item)
            )
    ranked.sort(key=lambda entry: entry[:4])
    return tuple(entry[-1] for entry in ranked[: cfg.landmark_max])


def _on_theme(verdict: TriageVerdict, relevance_threshold: int) -> bool:
    return max(verdict.scores().values(), default=0) >= relevance_threshold


def final_selection(
    scored: Sequence[ScoredItem],
    weights: Mapping[ThemeId, float],
    cfg: TriageConfig,
    relevance_threshold: int,
) -> tuple[ScoredItem, ...]:
    """Select the items of the digest among scored candidates.

    Landmark ideas come first and use no quota. The other items must pass the LLM gate and
    are taken by final score within the per-theme and total quotas. Nothing pads a short
    selection.

    Args:
        scored: Every candidate, with its final score.
        weights: Weight of each theme.
        cfg: The triage configuration.
        relevance_threshold: Lowest LLM relevance (0-5) of an item of a theme.

    Returns:
        Every candidate, with `slot` set on the selected ones, and `theme` on those of a theme.
    """
    updates: dict[ItemId, ScoredItem] = {}
    for item in pick_landmarks(scored, cfg, relevance_threshold):
        on_theme = item.verdict is not None and _on_theme(item.verdict, relevance_threshold)
        theme = display_theme(item, weights) if on_theme else None
        updates[item.item_id] = item.model_copy(update={"slot": "landmark", "theme": theme})
    per_theme: Counter[ThemeId] = Counter()
    ranked = sorted(scored, key=lambda s: (-(s.final_score or 0.0), s.item_id))
    for item in ranked:
        theme = display_theme(item, weights)
        if (
            item.item_id in updates
            or theme is None
            or not passes_llm_gate(item, cfg.llm_gate)
            or per_theme.total() >= cfg.selected
            or per_theme[theme] >= cfg.per_theme_max
        ):
            continue
        per_theme[theme] += 1
        updates[item.item_id] = item.model_copy(update={"slot": "theme", "theme": theme})
    return tuple(updates.get(item.item_id, item) for item in scored)
