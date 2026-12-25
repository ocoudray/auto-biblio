from datetime import timedelta
from pathlib import Path

import pytest
from builders import NOW, make_item
from fakes import PipelineRunner
from pydantic import BaseModel

from auto_biblio.domain.errors import ConfigError, ProviderUnavailableError
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.models import Clock
from auto_biblio.llm import LLMResult, LLMTask
from auto_biblio.repo_config.llm import LLMConfig, ModelSpec
from auto_biblio.repo_config.loader import RepoConfig
from auto_biblio.repo_config.profile import Profile
from auto_biblio.repo_config.sources import SourcesConfig
from auto_biblio.stages.scout import GIVE_UP_AFTER, ScoutStage
from auto_biblio.store.items import ItemStore
from auto_biblio.store.runs import RunStore
from auto_biblio.store.scout import ScoutStore
from auto_biblio.wiring import llm_factory

PROFILE = Profile.model_validate(
    {
        "themes": [{"id": "agentic", "label": "Agents", "description": "Agent harnesses."}],
        "global_exclude": ["crypto"],
    }
)
MODEL = {"id": "t:m", "input_usd_per_mtok": 0, "output_usd_per_mtok": 0, "batch_size": 2}


class FailingCalls(PipelineRunner):
    """Raises the given error on the given calls (counted from 1)."""

    def __init__(self, errors: dict[int, BaseException]) -> None:
        super().__init__()
        self.errors = errors

    def run[T: BaseModel](self, task: LLMTask[T], spec: ModelSpec) -> LLMResult[T]:
        error = self.errors.get(len(self.calls) + 1)
        if error is not None:
            self.calls.append(task.role)
            raise error
        return super().run(task, spec)


def seed(tmp_path: Path, *titles: str) -> None:
    items = ItemStore.open(tmp_path)
    for index, title in enumerate(titles, start=1):
        seen = NOW - timedelta(hours=len(titles) - index)
        items.upsert(make_item(item_id=f"arxiv:2410.0000{index}", title=title, seen_at=seen))
    items.flush()


def build(  # noqa: PLR0913 - each argument sets one input of the stage
    tmp_path: Path,
    runner: PipelineRunner,
    *,
    chain: tuple[str, ...] = ("m",),
    role: str = "scout",
    tokens: int = 1_000_000,
    clock: Clock = lambda: NOW,
) -> ScoutStage:
    llm = LLMConfig.model_validate(
        {
            "models": {"m": MODEL, "n": MODEL | {"id": "t:n"}},
            "chains": {role: list(chain)},
            "weekly_budget": {"usd": 0, "tokens": 1},
            "scout_budget": {"usd": 0, "tokens": tokens},
        }
    )
    return ScoutStage(
        RepoConfig(profile=PROFILE, sources=SourcesConfig(sources=()), llm=llm),
        ItemStore.open(tmp_path),
        ScoutStore.open(tmp_path),
        RunStore(tmp_path),
        llm_factory=llm_factory(runner, llm, tmp_path, cached=False, give_up_after=GIVE_UP_AFTER),
        clock=clock,
        time_limit=timedelta(minutes=14),
    )


def read_ids(tmp_path: Path) -> set[str]:
    return set(ScoutStore.open(tmp_path).all())


def test_every_recent_item_gets_a_record(tmp_path: Path) -> None:
    seed(tmp_path, "A breakthrough", "Plain", "Pure hype", "Crypto news")
    runner = PipelineRunner()
    report = build(tmp_path, runner).run()
    assert runner.calls == ["scout", "scout"]
    records = ScoutStore.open(tmp_path).all()
    assert {i: r.impact for i, r in records.items()} == {
        "arxiv:2410.00001": 5,
        "arxiv:2410.00002": 2,
        "arxiv:2410.00003": 0,
    }
    first = records[ItemId("arxiv:2410.00001")]
    assert (first.model_id, first.prompt_version, first.judged_at) == ("t:m", "scout_v1", NOW)
    assert first.reason == "About a breakthrough."
    assert report.command == "scout"
    (source,) = report.sources
    assert (source.source, source.status, source.received, source.new) == ("scout", "ok", 3, 3)
    assert source.error is None
    assert RunStore(tmp_path).recent_reports(NOW) == (report,)


def test_a_second_run_reads_nothing(tmp_path: Path) -> None:
    seed(tmp_path, "One", "Two")
    build(tmp_path, PipelineRunner()).run()
    runner = PipelineRunner()
    (source,) = build(tmp_path, runner).run().sources
    assert runner.calls == []
    assert (source.status, source.received) == ("ok", 0)


def test_finished_batches_survive_an_interruption(tmp_path: Path) -> None:
    seed(tmp_path, "One", "Two", "Three")
    with pytest.raises(KeyboardInterrupt):
        build(tmp_path, FailingCalls({2: KeyboardInterrupt()})).run()
    assert read_ids(tmp_path) == {"arxiv:2410.00001", "arxiv:2410.00002"}
    runner = PipelineRunner()
    (source,) = build(tmp_path, runner).run().sources
    assert (len(runner.calls), source.received) == (1, 1)


def test_a_refused_batch_is_left_for_the_next_run(tmp_path: Path) -> None:
    seed(tmp_path, "One", "Two", "Three")
    down = ProviderUnavailableError("t:m", "down", transient=True)
    (source,) = build(tmp_path, FailingCalls({1: down})).run().sources
    assert read_ids(tmp_path) == {"arxiv:2410.00003"}
    assert (source.status, source.received, source.new) == ("partial", 3, 1)
    assert source.error is not None
    assert "down" in source.error


def test_the_budget_stops_the_run(tmp_path: Path) -> None:
    seed(tmp_path, "One", "Two", "Three")
    runner = PipelineRunner()
    (source,) = build(tmp_path, runner, tokens=100).run().sources
    assert runner.calls == []
    assert read_ids(tmp_path) == set()
    assert source.status == "failed"
    assert source.error is not None
    assert "budget" in source.error


def test_the_time_limit_stops_the_run_and_leaves_a_report(tmp_path: Path) -> None:
    seed(tmp_path, "One", "Two", "Three", "Four", "Five")
    runner = PipelineRunner()
    # Each batch takes ten minutes: the third would start after the limit.
    clock: Clock = lambda: NOW + timedelta(minutes=10 * len(runner.calls))  # noqa: E731
    (source,) = build(tmp_path, runner, clock=clock).run().sources
    assert len(runner.calls) == 2
    assert (source.status, source.received, source.new) == ("partial", 5, 4)
    assert source.error == "time limit reached, 1 left for the next run"


def test_a_slow_model_is_given_up_for_the_run(tmp_path: Path) -> None:
    seed(tmp_path, *(f"Item {n}" for n in range(1, 8)))
    runner = PipelineRunner({"t:m": {"scout"}})
    (source,) = build(tmp_path, runner, chain=("m", "n")).run().sources
    assert source.new == 7
    assert len(runner.calls) == 4 + 2  # four batches, and only two attempts of the failing model


def test_a_fallback_is_reported_without_failing_the_run(tmp_path: Path) -> None:
    seed(tmp_path, "One", "Two", "Three")
    runner = PipelineRunner({"t:m": {"scout"}})
    (source,) = build(tmp_path, runner, chain=("m", "n")).run().sources
    assert (source.status, source.new) == ("ok", 3)
    assert source.error is not None
    assert "t:m" in source.error
    assert all(r.model_id == "t:n" for r in ScoutStore.open(tmp_path).all().values())


def test_uncached_factory_writes_no_llm_cache(tmp_path: Path) -> None:
    seed(tmp_path, "One")
    build(tmp_path, PipelineRunner()).run()
    assert not (tmp_path / "llm_cache").exists()


def test_scout_chain_required(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="scout"):
        build(tmp_path, PipelineRunner(), role="triage")
