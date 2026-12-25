import json
from pathlib import Path

import pytest
from builders import NOW, make_features, make_item, make_run, make_verdict
from fakes import PipelineRunner
from pydantic import BaseModel

from auto_biblio.domain.budget import BudgetLedger
from auto_biblio.domain.errors import (
    BudgetExhaustedError,
    ChainExhaustedError,
    ConfigError,
    TriageRunMissingError,
)
from auto_biblio.domain.feedback import FeedbackEvent
from auto_biblio.domain.triage import LLMUsage, ScoredItem
from auto_biblio.llm import LLMResult, LLMTask, StructuredLLM
from auto_biblio.llm.budgeted import BudgetedRunner
from auto_biblio.llm.chain import FallbackHook, ModelChain
from auto_biblio.repo_config.llm import LLMConfig, ModelSpec
from auto_biblio.repo_config.loader import RepoConfig
from auto_biblio.repo_config.profile import Profile
from auto_biblio.repo_config.sources import SourcesConfig
from auto_biblio.stages.pick import PickStage
from auto_biblio.store.feedback import FeedbackStore
from auto_biblio.store.items import ItemStore
from auto_biblio.store.picks import PickStore
from auto_biblio.store.triage import TriageStore

WEEK = "2026-W41"
PROFILE = Profile.model_validate(
    {"themes": [{"id": "agentic", "label": "Agents", "description": "Agent harnesses."}]}
)
MODEL = {"id": "t:m", "input_usd_per_mtok": 0, "output_usd_per_mtok": 0, "batch_size": 5}


class Recorder(PipelineRunner):
    """Keeps the prompts it receives."""

    def __init__(self, failing: dict[str, set[str]] | None = None) -> None:
        super().__init__(failing)
        self.prompts: list[tuple[str, str]] = []

    def run[T: BaseModel](self, task: LLMTask[T], spec: ModelSpec) -> LLMResult[T]:
        self.prompts.append((task.system_prompt, task.user_prompt))
        return super().run(task, spec)


def scored(item_id: str, final: float, slot: str | None = "theme", impact: int = 2) -> ScoredItem:
    return ScoredItem.model_validate(
        {
            "item_id": item_id,
            "features": make_features(item_id),
            "prescore": 0.5,
            "verdict": make_verdict(impact=impact),
            "final_score": final,
            "slot": slot,
            "theme": "agentic",
        }
    )


def seed(tmp_path: Path, *extra: ScoredItem) -> None:
    items = ItemStore.open(tmp_path)
    texts = {"1": "x" * 5000, "2": None, "3": "dropped by the triage", "4": "bold"}
    for name, summary in texts.items():
        items.upsert(make_item(item_id=f"arxiv:2410.0000{name}", title=name, summary=summary))
    items.flush()
    TriageStore(tmp_path).write(
        make_run(
            WEEK,
            (
                scored("arxiv:2410.00001", 0.5),
                scored("arxiv:2410.00002", 0.9),
                scored("arxiv:2410.00003", 0.8, slot=None),
                *extra,
            ),
        )
    )


def build(
    tmp_path: Path,
    runner: PipelineRunner,
    *,
    chain: tuple[str, ...] = ("m",),
    role: str = "pick",
    tokens: int = 1_000_000,
) -> PickStage:
    llm = LLMConfig.model_validate(
        {
            "models": {"m": MODEL, "n": MODEL | {"id": "t:n"}},
            "chains": {role: list(chain)},
            "weekly_budget": {"usd": 0, "tokens": tokens},
        }
    )

    def factory(ledger: BudgetLedger, hook: FallbackHook) -> StructuredLLM:
        return ModelChain(BudgetedRunner(runner, ledger), llm, hook)

    return PickStage(
        RepoConfig(profile=PROFILE, sources=SourcesConfig(sources=()), llm=llm),
        ItemStore.open(tmp_path),
        TriageStore(tmp_path),
        FeedbackStore.open(tmp_path),
        PickStore(tmp_path),
        llm_factory=factory,
        clock=lambda: NOW,
    )


def test_picks_are_journaled(tmp_path: Path) -> None:
    seed(tmp_path)
    run = build(tmp_path, PipelineRunner()).run()
    assert PickStore(tmp_path).read(WEEK) == run
    assert run.item_ids() == ("arxiv:2410.00002",)  # the fake picks the first of the shortlist
    assert run.picks[0].reason == "Lire 2."
    assert run.passed_over == "Rien de neuf ailleurs."
    assert isinstance(run.usage, LLMUsage)


def test_the_model_sees_the_selection_and_the_reactions(tmp_path: Path) -> None:
    seed(tmp_path)
    feedback = FeedbackStore.open(tmp_path)
    feedback.add(
        FeedbackEvent.model_validate(
            {
                "item_id": "arxiv:2410.00003",
                "polarity": -1,
                "channel": "explicit",
                "at": NOW,
                "digest_week": None,
                "origin": "issue#1",
                "comment": "Trop théorique.",
            }
        )
    )
    feedback.flush()
    runner = Recorder()
    build(tmp_path, runner).run(WEEK)
    ((system, user),) = runner.prompts
    assert "at most 3 items" in system
    assert "Agents: Agent harnesses." in system
    payload = json.loads(user)
    assert [c["title"] for c in payload["shortlist"]] == ["2", "1"]
    assert payload["shortlist"][0]["text"] is None
    assert len(payload["shortlist"][1]["text"]) == 3000
    assert payload["past_reactions"] == [
        {"title": "3", "opinion": "not for me", "comment": "Trop théorique."}
    ]


def test_landmarks_are_a_separate_list(tmp_path: Path) -> None:
    seed(tmp_path, scored("arxiv:2410.00004", 0.1, slot="landmark", impact=5))
    runner = Recorder()
    run = build(tmp_path, runner).run(WEEK)
    assert [p.item_id for p in run.landmarks] == ["arxiv:2410.00004"]
    assert [p.item_id for p in run.picks] == ["arxiv:2410.00002"]
    shortlist = json.loads(runner.prompts[0][1])["shortlist"]
    assert [(c["title"], c["landmark"], c["impact"]) for c in shortlist] == [
        ("2", False, 2),
        ("1", False, 2),
        ("4", True, 5),
    ]
    assert shortlist[2]["evidence"] == "partial"


def test_fallback_is_reported(tmp_path: Path) -> None:
    seed(tmp_path)
    run = build(tmp_path, PipelineRunner({"t:m": {"pick"}}), chain=("m", "n")).run(WEEK)
    assert run.usage.model_id == "t:n"
    assert run.degradations == ("fallback pick: t:m (ProviderUnavailableError)",)


def test_failures_write_nothing(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="pick"):
        build(tmp_path, PipelineRunner(), role="triage")
    with pytest.raises(TriageRunMissingError):
        build(tmp_path, PipelineRunner()).run(WEEK)
    seed(tmp_path)
    with pytest.raises(ChainExhaustedError):
        build(tmp_path, PipelineRunner({"t:m": {"pick"}})).run(WEEK)
    with pytest.raises(BudgetExhaustedError):
        build(tmp_path, PipelineRunner(), tokens=1).run(WEEK)
    assert PickStore(tmp_path).read(WEEK) is None
