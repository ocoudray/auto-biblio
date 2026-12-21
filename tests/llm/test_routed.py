from scripted import CONFIG, ScriptedRunner, make_task

from auto_biblio.llm.routed import RoutedRunner


def test_each_provider_gets_its_runner() -> None:
    default = ScriptedRunner({"t:free": [1]})
    claude = ScriptedRunner({"claude-agent:opus": [2]})
    runner = RoutedRunner(default, {"claude-agent": claude})
    free = CONFIG.models["free"]
    opus = free.model_copy(update={"id": "claude-agent:opus"})
    assert runner.run(make_task(), free).output.value == 1
    assert runner.run(make_task(), opus).output.value == 2
