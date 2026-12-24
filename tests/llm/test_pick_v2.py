import json

import pytest

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.picks import PickAnswer
from auto_biblio.llm import LLMTask
from auto_biblio.llm.prompts.pick_v2 import PickInput, pick_task
from auto_biblio.repo_config.profile import Theme

THEMES = (Theme(id="agentic", label="Agents", description="Agent   harnesses."),)


def candidate(ref: str, *, landmark: bool) -> PickInput:
    return PickInput(
        ref=ref,
        title="T",
        kind="paper",
        sources=("arxiv",),
        text="Abstract.",
        first_opinion="New.",
        landmark=landmark,
        impact=5,
        evidence="claim_only",
    )


def task() -> LLMTask[PickAnswer]:
    shortlist = [candidate("p01", landmark=True), candidate("p02", landmark=False)]
    return pick_task(shortlist, [], THEMES, max_picks=2, max_landmarks=1)


def test_the_prompt_asks_for_two_lists() -> None:
    prompt = task().system_prompt
    assert "at most 1 idea(s)" in prompt
    assert "at most 2 items" in prompt
    assert "if it holds" in prompt
    assert "what is missing to believe it" in prompt
    assert "same work" in prompt
    assert "Agents: Agent harnesses." in prompt
    assert task().prompt_version == "pick_v2"


def test_the_committee_sees_impact_and_evidence() -> None:
    first = json.loads(task().user_prompt)["shortlist"][0]
    assert (first["landmark"], first["impact"], first["evidence"]) == (True, 5, "claim_only")


def test_only_landmarks_enter_the_landmark_list() -> None:
    entry = {"ref": "p02", "reason": "r", "caveat": "c"}
    given = PickAnswer.model_validate({"landmarks": [entry], "picks": [], "passed_over": "p"})
    with pytest.raises(LLMOutputInvalidError, match="p02 is not a landmark"):
        task().validate(given, "m")
