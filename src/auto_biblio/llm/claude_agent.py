"""`ModelRunner` backed by Claude Code (`claude -p`), which runs on a Claude subscription.

The Claude API needs a paid key; the Agent SDK also accepts the long-lived token of a Pro or
Max plan (`claude setup-token`). Its command-line form is used here, so that the package does
not depend on the SDK: only the weekly workflow installs Claude Code.
"""

import json
import subprocess
import tempfile
from collections.abc import Mapping
from http import HTTPStatus

from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from auto_biblio.domain.errors import (
    LLMOutputInvalidError,
    ProviderQuotaError,
    ProviderUnavailableError,
)
from auto_biblio.domain.triage import LLMUsage
from auto_biblio.llm import LLMResult, LLMTask
from auto_biblio.repo_config.llm import ModelSpec

PROVIDER = "claude-agent"
"""Prefix of the model ids served by this runner, e.g. `claude-agent:claude-opus-5-6`."""

MESSAGE_MAX = 160
"""Provider messages are cut to this length: they end up in journals and the digest."""

_ISOLATION = (
    # The prompts carry text from the web. Without tools, settings, MCP servers or skills, an
    # instruction hidden in an article has nothing to act with.
    "--tools",
    "",
    "--strict-mcp-config",
    "--setting-sources",
    "",
    "--disable-slash-commands",
    "--no-session-persistence",
)


class _Usage(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_input(self) -> int:
        return self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens


class _Answer(BaseModel):
    """What `claude -p --output-format json` prints."""

    model_config = ConfigDict(frozen=True)

    is_error: bool
    subtype: str
    result: str | None = None
    structured_output: object | None = None
    api_error_status: int | None = None
    usage: _Usage = _Usage()


class ClaudeAgentRunner:
    """Runs one structured call with Claude Code and maps its errors onto ours."""

    def __init__(
        self, token: SecretStr | None, environment: Mapping[str, str], executable: str = "claude"
    ) -> None:
        """Build the runner.

        Args:
            token: Long-lived subscription token (`claude setup-token`).
            environment: The only variables given to the process besides the token (`PATH`,
                `HOME`): the other secrets of the job stay out of it.
            executable: The Claude Code command.
        """
        self._token = token
        self._environment = dict(environment)
        self._executable = executable

    def run[T: BaseModel](self, task: LLMTask[T], spec: ModelSpec) -> LLMResult[T]:
        """Run a task with a Claude model.

        Args:
            task: The task.
            spec: The model.

        Returns:
            The validated output and its usage.

        Raises:
            ProviderQuotaError: When a usage limit of the subscription is reached.
            ProviderUnavailableError: On any other failure of Claude Code or of the API.
            LLMOutputInvalidError: If the output does not parse or fails the task validation.
        """
        answer = self._call(task, spec)
        if answer.is_error:
            raise _failure(answer, spec.id)
        try:
            # Through JSON, like every other boundary: a JSON array is a valid tuple there.
            parsed = task.output_type.model_validate_json(json.dumps(answer.structured_output))
        except ValidationError as exc:
            raise LLMOutputInvalidError(spec.id, str(exc)) from exc
        tokens = answer.usage
        return LLMResult(
            output=task.validate(parsed, spec.id),
            usage=LLMUsage(
                role=task.role,
                model_id=spec.id,
                input_tokens=tokens.total_input,
                output_tokens=tokens.output_tokens,
                cost_usd=spec.cost_usd(tokens.total_input, tokens.output_tokens),
                cached=False,
            ),
        )

    def _call[T: BaseModel](self, task: LLMTask[T], spec: ModelSpec) -> _Answer:
        command = [
            self._executable,
            "-p",
            "--model",
            spec.id.split(":", 1)[1],
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(task.output_type.model_json_schema()),
            "--system-prompt",
            task.system_prompt,
            *_ISOLATION,
        ]
        token = self._token.get_secret_value() if self._token is not None else ""
        # An empty directory: Claude Code reads nothing of the data repository.
        with tempfile.TemporaryDirectory(prefix="auto-biblio-") as cwd:
            try:
                done = subprocess.run(  # noqa: S603 - fixed command, no shell; web text goes through stdin
                    command,
                    input=task.user_prompt,
                    capture_output=True,
                    encoding="utf-8",
                    env=self._environment | {"CLAUDE_CODE_OAUTH_TOKEN": token},
                    cwd=cwd,
                    timeout=spec.timeout_s,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                message = f"no answer within {spec.timeout_s:g} s"
                raise ProviderUnavailableError(spec.id, message) from exc
            except OSError as exc:
                message = f"cannot run Claude Code: {exc}"
                raise ProviderUnavailableError(spec.id, message, transient=False) from exc
        try:
            return _Answer.model_validate_json(done.stdout)
        except ValidationError as exc:
            detail = _first_line(done.stderr or done.stdout)
            message = f"Claude Code exited with {done.returncode}: {detail}"
            raise ProviderUnavailableError(spec.id, message, transient=False) from exc


def _failure(
    answer: _Answer, model_id: str
) -> ProviderQuotaError | ProviderUnavailableError | LLMOutputInvalidError:
    message = _first_line(answer.result or answer.subtype)
    status = answer.api_error_status
    if answer.subtype == "error_max_structured_output_retries":
        return LLMOutputInvalidError(model_id, "no output matching the expected structure")
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        # Claude Code already retried; a limit of the plan resets in hours, not in this run.
        return ProviderQuotaError(model_id, message, transient=False)
    client_error = status is not None and status < HTTPStatus.INTERNAL_SERVER_ERROR
    prefix = f"HTTP {status}: " if status is not None else ""
    return ProviderUnavailableError(model_id, prefix + message, transient=not client_error)


def _first_line(text: str) -> str:
    return text.strip().split("\n", 1)[0][:MESSAGE_MAX]
