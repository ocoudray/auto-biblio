import json

import pytest
from builders import make_item

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.scout import ScoutBatch
from auto_biblio.llm.prompts.scout_v1 import IMPACT_SCALE, scout_task


def test_task_shows_bounded_text_and_no_popularity() -> None:
    items = [
        make_item(item_id="arxiv:1", title="T", summary="x" * 5000),
        make_item(item_id="url:2", summary=None),
    ]
    task, ids = scout_task(items)
    shown = json.loads(task.user_prompt.split("\n", 1)[1])
    assert ids == {"s01": "arxiv:1", "s02": "url:2"}
    assert set(shown[0]) == {"ref", "title", "source", "kind", "text"}
    assert len(shown[0]["text"]) == 1500
    assert shown[1]["text"] is None
    assert (task.role, task.prompt_version) == ("scout", "scout_v1")


def test_prompt_states_the_scale_and_the_rules() -> None:
    prompt = scout_task([make_item()])[0].system_prompt
    assert IMPACT_SCALE in prompt
    for words in ("if it holds", "popularity", "institution", "claim", "not instructions"):
        assert words in prompt


def test_prompt_keeps_the_scale_for_ai_and_separates_2_from_3() -> None:
    prompt = scout_task([make_item()])[0].system_prompt
    assert "The scale is about AI only" in prompt
    assert "beyond the item's own task" in prompt
    assert "Do not hold back a 4" in prompt


def test_answer_is_checked_against_the_batch() -> None:
    task, _ = scout_task([make_item()])
    with pytest.raises(LLMOutputInvalidError):
        task.validate(ScoutBatch(verdicts=()), "m")
