from scripted import CONFIG, ScriptedRunner, make_task

from auto_biblio.llm.recorded import RecordingRunner


def test_every_answer_is_counted() -> None:
    free = CONFIG.models["free"]
    runner = RecordingRunner(ScriptedRunner({"t:free": [1, 2]}))
    results = [runner.run(make_task(), free) for _ in range(2)]
    assert [r.output.value for r in results] == [1, 2]
    assert runner.usage == tuple(r.usage for r in results)
