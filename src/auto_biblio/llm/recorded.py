"""Record what every answered call consumed, whatever the step that made it."""

from pydantic import BaseModel

from auto_biblio.domain.triage import LLMUsage
from auto_biblio.llm import LLMResult, LLMTask, ModelRunner
from auto_biblio.repo_config.llm import ModelSpec


class RecordingRunner:
    """`ModelRunner` that keeps the usage of each answer of the wrapped runner."""

    def __init__(self, runner: ModelRunner) -> None:
        """Wrap a runner.

        Args:
            runner: Makes the calls.
        """
        self._runner = runner
        self._usage: list[LLMUsage] = []

    @property
    def usage(self) -> tuple[LLMUsage, ...]:
        """What the answered calls consumed, in order; refused calls are not counted."""
        return tuple(self._usage)

    def run[T: BaseModel](self, task: LLMTask[T], spec: ModelSpec) -> LLMResult[T]:
        """Run a task and record its usage.

        Args:
            task: The task.
            spec: The model.

        Returns:
            The runner's result.
        """
        result = self._runner.run(task, spec)
        self._usage.append(result.usage)
        return result
