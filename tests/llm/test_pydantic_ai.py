import socket
import time

import httpx
import pytest
from pydantic import BaseModel
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.providers.google import GoogleProvider

from auto_biblio.domain.errors import (
    LLMOutputInvalidError,
    ProviderQuotaError,
    ProviderUnavailableError,
)
from auto_biblio.llm import LLMTask
from auto_biblio.llm.pydantic_ai import PydanticAIRunner
from auto_biblio.repo_config.llm import ModelSpec

SPEC = ModelSpec(id="test:m", input_usd_per_mtok=1, output_usd_per_mtok=2, batch_size=5)


class Answer(BaseModel):
    value: int


def task(validate_max: int | None = None) -> LLMTask[Answer]:
    def check(answer: Answer, model_id: str) -> Answer:
        if validate_max is not None and answer.value > validate_max:
            raise LLMOutputInvalidError(model_id, "too big")
        return answer

    return LLMTask(
        role="triage",
        prompt_version="v1",
        system_prompt="sys",
        user_prompt="user",
        output_type=Answer,
        validate=check,
    )


def runner(model: Model) -> PydanticAIRunner:
    return PydanticAIRunner(lambda _spec: model)


def raising(exc: Exception) -> FunctionModel:
    def respond(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise exc

    return FunctionModel(respond)


def test_runner_returns_validated_output() -> None:
    result = runner(TestModel(custom_output_args={"value": 3})).run(task(), SPEC)
    assert result.output == Answer(value=3)
    assert result.usage.model_id == "test:m"
    assert result.usage.input_tokens > 0
    assert result.usage.cost_usd == pytest.approx(
        SPEC.cost_usd(result.usage.input_tokens, result.usage.output_tokens)
    )
    assert not result.usage.cached


def test_runner_maps_429_to_quota() -> None:
    with pytest.raises(ProviderQuotaError):
        runner(raising(ModelHTTPError(429, "m"))).run(task(), SPEC)


@pytest.mark.parametrize(
    "exc",
    [ModelHTTPError(503, "m"), ModelAPIError("m", "connection reset"), httpx.ConnectError("down")],
)
def test_runner_maps_unavailable(exc: Exception) -> None:
    with pytest.raises(ProviderUnavailableError):
        runner(raising(exc)).run(task(), SPEC)


def test_runner_maps_unparseable_output() -> None:
    with pytest.raises(LLMOutputInvalidError):
        runner(TestModel(custom_output_args={"value": "not a number"})).run(task(), SPEC)


def test_runner_applies_task_validation() -> None:
    with pytest.raises(LLMOutputInvalidError, match="too big"):
        runner(TestModel(custom_output_args={"value": 9})).run(task(validate_max=5), SPEC)


def google_body(code: int, message: str, details: list[object]) -> dict[str, object]:
    return {"error": {"code": code, "message": message, "status": "X", "details": details}}


def test_runner_keeps_the_provider_message_short() -> None:
    long = "This model is currently experiencing high demand.\n" + "x" * 1000
    body = google_body(503, long, [])
    with pytest.raises(ProviderUnavailableError) as excinfo:
        runner(raising(ModelHTTPError(503, "m", body))).run(task(), SPEC)
    message = str(excinfo.value)
    assert message.startswith("test:m: HTTP 503: This model is currently experiencing high demand")
    assert len(message) < 250
    assert excinfo.value.transient


def test_runner_reads_the_retry_delay() -> None:
    details: list[object] = [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "18.7s"}
    ]
    body = google_body(429, "Quota exceeded", details)
    with pytest.raises(ProviderQuotaError) as excinfo:
        runner(raising(ModelHTTPError(429, "m", body))).run(task(), SPEC)
    assert excinfo.value.retry_after == "18"
    assert excinfo.value.transient


def test_runner_flags_a_daily_quota_as_lasting() -> None:
    violation = {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
    details: list[object] = [{"violations": [violation]}]
    body = google_body(429, "Quota exceeded", details)
    with pytest.raises(ProviderQuotaError) as excinfo:
        runner(raising(ModelHTTPError(429, "m", body))).run(task(), SPEC)
    assert not excinfo.value.transient


def test_runner_tolerates_an_unknown_error_body() -> None:
    with pytest.raises(ProviderUnavailableError, match="HTTP 500: "):
        runner(raising(ModelHTTPError(500, "m", "<html>oops</html>"))).run(task(), SPEC)


def test_runner_flags_a_client_error_as_lasting() -> None:
    body = google_body(404, "models/gemini-9-flash is not found", [])
    with pytest.raises(ProviderUnavailableError, match="HTTP 404") as excinfo:
        runner(raising(ModelHTTPError(404, "m", body))).run(task(), SPEC)
    assert not excinfo.value.transient


def test_runner_limits_the_duration_of_a_call() -> None:
    seen: list[object] = []
    reason = "timed out"

    def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append((info.model_settings or {}).get("timeout"))
        raise ModelAPIError(model_name="m", message=reason)

    spec = SPEC.model_copy(update={"timeout_s": 12.5})
    with pytest.raises(ProviderUnavailableError) as excinfo:
        runner(FunctionModel(respond)).run(task(), spec)
    assert seen == [12.5]
    assert excinfo.value.transient


def test_runner_gives_up_on_a_provider_that_never_answers() -> None:
    """The real Google client, against a server that accepts the call and stays silent."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        model = GoogleModel("m", provider=GoogleProvider(api_key="test", base_url=url))
        spec = SPEC.model_copy(update={"timeout_s": 0.2})
        started = time.monotonic()
        with pytest.raises(ProviderUnavailableError):
            runner(model).run(task(), spec)
    assert time.monotonic() - started < 10
