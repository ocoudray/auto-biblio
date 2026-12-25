"""Replay of a past week with the real steps, on a copy of the state."""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from auto_biblio.domain.errors import BudgetExhaustedError, ChainExhaustedError
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.picks import PickRun
from auto_biblio.domain.replay import Replay, render_report, replay_date
from auto_biblio.domain.selection import is_excluded
from auto_biblio.domain.triage import TriageRun
from auto_biblio.embeddings import Embedder
from auto_biblio.llm.recorded import RecordingRunner
from auto_biblio.repo_config.llm import Budget
from auto_biblio.repo_config.loader import RepoConfig
from auto_biblio.stages.pick import PickStage
from auto_biblio.stages.scout import ScoutStage
from auto_biblio.stages.triage import ContextSource, LLMFactory, TriageStage
from auto_biblio.store._files import atomic_write_text
from auto_biblio.store.feedback import FeedbackStore
from auto_biblio.store.items import ItemStore
from auto_biblio.store.picks import PickStore
from auto_biblio.store.runs import RunStore
from auto_biblio.store.scout import ScoutStore
from auto_biblio.store.signals import SignalStore
from auto_biblio.store.snapshot import snapshot_state
from auto_biblio.store.triage import TriageStore

logger = logging.getLogger(__name__)

REPORT = "report.md"


@dataclass(frozen=True)
class ReplayTools:
    """The external boundaries of a replay."""

    scout_llm: LLMFactory
    weekly_llm: LLMFactory
    recorder: RecordingRunner
    """The runner behind both factories, for the consumption shown in the report."""
    embedder: Embedder
    context: ContextSource


class ReplayStage:
    """Runs the scouting, the triage and the committee as if a past week were now."""

    def __init__(self, config: RepoConfig, source: Path, out: Path, tools: ReplayTools) -> None:
        """Build the stage.

        Args:
            config: The configuration under test, with its usable LLM chains.
            source: The original `state/` directory, never written.
            out: The directory of the replay (see `prepare_replay_dir`).
            tools: Models, embedder and context fetcher.
        """
        self._config = config
        self._source = source
        self._out = out
        self._tools = tools
        self._seconds: dict[str, float] = {}

    def run(self, week: str, expected: Sequence[ItemId] = ()) -> Path:
        """Replay a week and write the report.

        Args:
            week: ISO week.
            expected: Items whose fate the report spells out.

        Returns:
            The report.

        Raises:
            ValueError: If the year has no such week.
        """
        as_of = replay_date(week, TriageStore(self._source).read(week))
        state = self._out / "state"
        snapshot_state(self._source, state, as_of)
        notes: list[str] = []
        self._timed("scout", lambda: self._scout(state, as_of, notes))
        run = self._timed("triage", lambda: self._triage(state, as_of, week))
        picks = self._timed("pick", lambda: self._pick(state, as_of, week, notes))
        items = {item.id: item for item in ItemStore.open(state).all()}
        since = as_of - timedelta(days=self._config.triage.window_days)
        rules = self._config.profile.global_exclude
        replay = Replay(
            as_of=as_of,
            run=run,
            picks=picks,
            scout=dict(ScoutStore.open(state).all()),
            items=items,
            new_items=tuple(
                item.id
                for item in items.values()
                if item.first_seen >= since and not is_excluded(item, rules)
            ),
            expected=tuple(expected),
            usage=self._tools.recorder.usage,
            seconds=self._seconds,
            notes=tuple(notes),
        )
        report = self._out / REPORT
        atomic_write_text(report, render_report(replay))
        return report

    def _timed[T](self, step: str, call: Callable[[], T]) -> T:
        started = time.perf_counter()
        result = call()
        self._seconds[step] = time.perf_counter() - started
        logger.info("replay: %s done in %.0f s", step, self._seconds[step])
        return result

    def _scout(self, state: Path, as_of: datetime, notes: list[str]) -> None:
        # The whole week is read at once: a daily run only has to cover one day.
        llm = self._config.require_llm()
        days = self._config.triage.window_days
        daily = llm.scout_budget
        budget = Budget(usd=daily.usd * days, tokens=daily.tokens * days)
        report = ScoutStage(
            self._config.model_copy(
                update={"llm": llm.model_copy(update={"scout_budget": budget})}
            ),
            ItemStore.open(state),
            ScoutStore.open(state),
            RunStore(state),
            llm_factory=self._tools.scout_llm,
            clock=lambda: as_of,
            time_limit=timedelta(days=1),  # never reached: the clock of a replay does not move
        ).run()
        notes.extend(f"scout: {s.error}" for s in report.sources if s.error)

    def _triage(self, state: Path, as_of: datetime, week: str) -> TriageRun:
        return TriageStage(
            self._config,
            ItemStore.open(state),
            SignalStore.open(state),
            FeedbackStore.open(state),
            TriageStore(state),
            ScoutStore.open(state),
            embedder=self._tools.embedder,
            llm_factory=self._tools.weekly_llm,
            context=self._tools.context,
            clock=lambda: as_of,
        ).run(week)

    def _pick(self, state: Path, as_of: datetime, week: str, notes: list[str]) -> PickRun | None:
        stage = PickStage(
            self._config,
            ItemStore.open(state),
            TriageStore(state),
            FeedbackStore.open(state),
            PickStore(state),
            llm_factory=self._tools.weekly_llm,
            clock=lambda: as_of,
        )
        try:
            return stage.run(week)
        except (ChainExhaustedError, BudgetExhaustedError) as exc:
            logger.warning("no committee: %s", exc)
            notes.append(str(exc))
            return None
