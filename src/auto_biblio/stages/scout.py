"""Daily scouting: a fast model reads every new item and rates its possible impact."""

import logging
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta

from auto_biblio.domain.budget import BudgetLedger
from auto_biblio.domain.errors import BudgetExhaustedError, ChainExhaustedError
from auto_biblio.domain.models import Clock, Item
from auto_biblio.domain.run_report import RunReport, SourceReport, SourceStatus
from auto_biblio.domain.scout import ScoutRecord, pending
from auto_biblio.llm import StructuredLLM
from auto_biblio.llm.prompts.scout_v1 import scout_task
from auto_biblio.repo_config.loader import RepoConfig
from auto_biblio.stages.triage import LLMFactory
from auto_biblio.store.items import ItemStore
from auto_biblio.store.runs import RunStore
from auto_biblio.store.scout import ScoutStore

logger = logging.getLogger(__name__)

GIVE_UP_AFTER = 2
"""Failures in a row after which a model is skipped: waiting for it at each batch would use up
the time of the run while the next model of the chain works."""


class ScoutStage:
    """Reads the items of the window that were never read, oldest first."""

    def __init__(  # noqa: PLR0913 - dependencies are injected explicitly
        self,
        config: RepoConfig,
        items: ItemStore,
        scout: ScoutStore,
        runs: RunStore,
        *,
        llm_factory: LLMFactory,
        clock: Clock,
        time_limit: timedelta,
    ) -> None:
        """Build the stage.

        Args:
            config: The data repository configuration.
            items: Collected items.
            scout: Scouting journal (read and written). It is the memory of what was read, so
                the LLM of the factory needs no cache.
            runs: Where the run report goes.
            llm_factory: Builds the LLM of the run from its budget ledger and fallback hook.
            clock: Current time provider.
            time_limit: No batch starts after this time, so that the run ends by itself, with
                a report, before the workflow cuts it.

        Raises:
            ConfigError: If `llm.yaml` is missing or lacks a `scout` chain.
        """
        self._config = config
        self._llm_config = config.require_llm()
        self._llm_config.require("scout")
        self._items = items
        self._scout = scout
        self._runs = runs
        self._llm_factory = llm_factory
        self._clock = clock
        self._time_limit = time_limit

    def run(self) -> RunReport:
        """Read the pending items batch by batch and write the run report.

        Each batch is saved as soon as it is read: a run cut short loses nothing, and the next
        one takes over where it stopped.

        Returns:
            The report: `received` items to read, `new` items read.
        """
        started = self._clock()
        since = started - timedelta(days=self._config.triage.window_days)
        todo = pending(
            self._items.all(), self._scout.all(), since, self._config.profile.global_exclude
        )
        fallbacks: Counter[str] = Counter()

        def on_fallback(_role: str, model_id: str, reason: str) -> None:
            fallbacks[f"{model_id} ({reason})"] += 1

        llm = self._llm_factory(BudgetLedger(self._llm_config.scout_budget), on_fallback)
        read, errors = self._read_all(llm, todo, started + self._time_limit)
        notes = [*errors, *(f"fallback x{times}: {name}" for name, times in fallbacks.items())]
        report = RunReport(
            run_id=f"{started:%Y%m%dT%H%M%SZ}-scout",
            command="scout",
            started_at=started,
            finished_at=self._clock(),
            sources=(
                SourceReport(
                    source="scout",
                    status=_status(len(todo), read),
                    received=len(todo),
                    new=read,
                    error="; ".join(notes) or None,
                ),
            ),
        )
        self._runs.write_report(report)
        logger.info("scout: %d of %d items read", read, len(todo))
        return report

    def _read_all(
        self, llm: StructuredLLM, todo: Sequence[Item], deadline: datetime
    ) -> tuple[int, list[str]]:
        read = 0
        errors: list[str] = []
        size = self._llm_config.chain("scout")[0].batch_size
        for start in range(0, len(todo), size):
            if self._clock() >= deadline:
                logger.warning("scouting stopped: time limit reached")
                errors.append(f"time limit reached, {len(todo) - start} left for the next run")
                break
            batch = todo[start : start + size]
            try:
                records = self._read(llm, batch)
            except BudgetExhaustedError as exc:
                logger.warning("scouting stopped: %s", exc)
                errors.append(str(exc))
                break
            except ChainExhaustedError as exc:
                logger.warning("batch left for the next run: %s", exc)
                errors.append(str(exc))
                continue
            self._scout.add(records)
            self._scout.flush()
            read += len(records)
        return read, errors

    def _read(self, llm: StructuredLLM, batch: Sequence[Item]) -> list[ScoutRecord]:
        task, ids = scout_task(batch)
        result = llm.run(task)
        now = self._clock()
        return [
            ScoutRecord(
                item_id=ids[verdict.ref],
                impact=verdict.impact,
                kind=verdict.kind,
                reason=verdict.reason,
                model_id=result.usage.model_id,
                prompt_version=task.prompt_version,
                judged_at=now,
            )
            for verdict in result.output.verdicts
        ]


def _status(to_read: int, read: int) -> SourceStatus:
    if read == to_read:
        return "ok"
    return "partial" if read else "failed"
