"""Weekly picks: the reading committee, between the triage and the analysis."""

import logging
from collections.abc import Sequence

from auto_biblio.domain.budget import BudgetLedger
from auto_biblio.domain.errors import TriageRunMissingError
from auto_biblio.domain.models import Clock, Item
from auto_biblio.domain.picks import Pick, PickedItem, PickRun, past_reactions
from auto_biblio.domain.triage import ScoredItem, TriageRun
from auto_biblio.llm.prompts.pick_v2 import PickInput, pick_task
from auto_biblio.repo_config.loader import RepoConfig
from auto_biblio.stages.triage import LLMFactory, iso_week
from auto_biblio.store.feedback import FeedbackStore
from auto_biblio.store.items import ItemStore
from auto_biblio.store.picks import PickStore
from auto_biblio.store.triage import TriageStore

logger = logging.getLogger(__name__)

TEXT_MAX_CHARS = 3000
"""Longest abstract given to the model."""


class PickStage:
    """Chooses the few items to read among the week's selection."""

    def __init__(  # noqa: PLR0913 - dependencies are injected explicitly
        self,
        config: RepoConfig,
        items: ItemStore,
        triage: TriageStore,
        feedback: FeedbackStore,
        picks: PickStore,
        *,
        llm_factory: LLMFactory,
        clock: Clock,
    ) -> None:
        """Build the stage.

        Args:
            config: The data repository configuration.
            items: Collected items.
            triage: Weekly triage journals.
            feedback: Feedback events, shown to the model.
            picks: Weekly pick journals (written).
            llm_factory: Builds the LLM of the run from its budget ledger and fallback hook.
            clock: Current time provider.

        Raises:
            ConfigError: If `llm.yaml` is missing or lacks a `pick` chain.
        """
        self._config = config
        self._llm_config = config.require_llm()
        self._llm_config.require("pick")
        self._items = items
        self._triage = triage
        self._feedback = feedback
        self._picks = picks
        self._llm_factory = llm_factory
        self._clock = clock

    def run(self, week: str | None = None) -> PickRun:
        """Choose the picks of a week and write the journal.

        Args:
            week: ISO week (default: the current one). Re-running a week replaces its journal.

        Returns:
            The journal.

        Raises:
            TriageRunMissingError: If the week was not triaged.
            ChainExhaustedError: If no model answered; the digest then shows the whole selection.
            BudgetExhaustedError: If the weekly budget cannot cover the call.
        """
        now = self._clock()
        week = week or iso_week(now)
        triage_run = self._triage.read(week)
        if triage_run is None:
            raise TriageRunMissingError(week)
        degradations: list[str] = []

        def on_fallback(role: str, model_id: str, reason: str) -> None:
            degradations.append(f"fallback {role}: {model_id} ({reason})")

        ledger = BudgetLedger(self._llm_config.weekly_budget, *triage_run.usage_totals())
        llm = self._llm_factory(ledger, on_fallback)
        candidates = self._candidates(triage_run)
        titles = {item.id: item.title for item in self._items.all()}
        result = llm.run(
            pick_task(
                [_to_input(ref, scored, item) for ref, (scored, item) in candidates.items()],
                past_reactions(self._feedback.all(), titles),
                self._config.profile.themes,
                max_picks=self._config.analysis.max_picks,
                max_landmarks=self._config.analysis.max_landmarks,
            )
        )

        def picked(entries: Sequence[Pick]) -> tuple[PickedItem, ...]:
            return tuple(
                PickedItem(item_id=candidates[p.ref][1].id, reason=p.reason, caveat=p.caveat)
                for p in entries
            )

        run = PickRun(
            week=week,
            run_id=f"{now:%Y%m%dT%H%M%SZ}-pick",
            generated_at=now,
            landmarks=picked(result.output.landmarks),
            picks=picked(result.output.picks),
            passed_over=result.output.passed_over,
            usage=result.usage,
            degradations=tuple(degradations),
        )
        self._picks.write(run)
        logger.info("picks %s: %d of %d items", week, len(run.item_ids()), len(candidates))
        return run

    def _candidates(self, run: TriageRun) -> dict[str, tuple[ScoredItem, Item]]:
        found = [(s, item) for s in run.selected() if (item := self._items.get(s.item_id))]
        return {f"p{index:02d}": pair for index, pair in enumerate(found, start=1)}


def _to_input(ref: str, scored: ScoredItem, item: Item) -> PickInput:
    return PickInput(
        ref=ref,
        title=item.title,
        kind=item.kind,
        sources=tuple(sorted({s.source for s in item.sightings})),
        text=item.summary[:TEXT_MAX_CHARS] if item.summary else None,
        first_opinion=scored.verdict.reason if scored.verdict else None,
        landmark=scored.slot == "landmark",
        impact=scored.verdict.impact if scored.verdict else None,
        evidence=scored.verdict.evidence if scored.verdict else None,
    )
