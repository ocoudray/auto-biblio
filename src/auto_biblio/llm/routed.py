"""Routing of each model to the runner that serves its provider."""

from collections.abc import Mapping

from pydantic import BaseModel

from auto_biblio.llm import LLMResult, LLMTask, ModelRunner
from auto_biblio.repo_config.llm import ModelSpec


class RoutedRunner:
    """`ModelRunner` that picks a runner from the provider prefix of the model id."""

    def __init__(self, default: ModelRunner, by_provider: Mapping[str, ModelRunner]) -> None:
        """Build the router.

        Args:
            default: Serves every provider without a dedicated runner.
            by_provider: Dedicated runners, by provider.
        """
        self._default = default
        self._by_provider = dict(by_provider)

    def run[T: BaseModel](self, task: LLMTask[T], spec: ModelSpec) -> LLMResult[T]:
        """Run a task with the runner of the model's provider.

        Args:
            task: The task.
            spec: The model.

        Returns:
            The runner's result.
        """
        return self._by_provider.get(spec.provider, self._default).run(task, spec)
