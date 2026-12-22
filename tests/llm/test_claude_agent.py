"""The runner is tested against a stand-in for the `claude` command: a real child process."""

import json
import os
import sys
from pathlib import Path

import pytest
from pydantic import SecretStr
from scripted import CONFIG, Answer, make_task

from auto_biblio.domain.errors import (
    LLMOutputInvalidError,
    ProviderQuotaError,
    ProviderUnavailableError,
)
from auto_biblio.llm import LLMTask
from auto_biblio.llm.claude_agent import ClaudeAgentRunner

SPEC = CONFIG.models["free"].model_copy(update={"id": "claude-agent:claude-opus-5-6"})
SUCCESS: dict[str, object] = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "",
    "structured_output": {"value": 7},
    "usage": {
        "input_tokens": 3,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 100,
        "output_tokens": 5,
    },
}


def command(tmp_path: Path, body: str) -> str:
    """Write an executable that records its call, then runs `body`."""
    script = tmp_path / "claude"
    record = tmp_path / "call.json"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        "call = {'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'env': dict(os.environ),\n"
        "        'files': os.listdir('.')}\n"
        f"open({str(record)!r}, 'w').write(json.dumps(call))\n"
        f"{body}\n"
    )
    script.chmod(0o755)
    return str(script)


def answering(tmp_path: Path, code: int = 0, **changes: object) -> ClaudeAgentRunner:
    payload = json.dumps(SUCCESS | changes)
    executable = command(tmp_path, f"print({payload!r}); sys.exit({code})")
    return ClaudeAgentRunner(SecretStr("tok"), {"PATH": os.environ["PATH"]}, executable)


def test_structured_answer_and_usage(tmp_path: Path) -> None:
    result = answering(tmp_path).run(make_task("question"), SPEC)
    assert result.output == Answer(value=7)
    assert (result.usage.input_tokens, result.usage.output_tokens) == (123, 5)
    assert result.usage.model_id == "claude-agent:claude-opus-5-6"
    assert result.usage.cost_usd == 0


def test_call_is_isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTO_BIBLIO_SMTP_PASSWORD", "secret")
    answering(tmp_path).run(make_task("question"), SPEC)
    call = json.loads((tmp_path / "call.json").read_text())
    argv: list[str] = call["argv"]
    assert call["stdin"] == "question"  # not in the arguments: full texts are long
    assert argv[argv.index("--model") + 1] == "claude-opus-5-6"
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in argv
    assert json.loads(argv[argv.index("--json-schema") + 1])["required"] == ["value"]
    assert call["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"  # noqa: S105 - fake
    assert "AUTO_BIBLIO_SMTP_PASSWORD" not in call["env"]
    assert call["files"] == []


def test_usage_limit_is_a_lasting_quota_error(tmp_path: Path) -> None:
    runner = answering(
        tmp_path, 1, is_error=True, api_error_status=429, result="You've hit your limit"
    )
    with pytest.raises(ProviderQuotaError, match="hit your limit") as excinfo:
        runner.run(make_task(), SPEC)
    assert not excinfo.value.transient


@pytest.mark.parametrize(("status", "transient"), [(401, False), (529, True), (None, True)])
def test_provider_errors(tmp_path: Path, status: int | None, *, transient: bool) -> None:
    runner = answering(tmp_path, 1, is_error=True, api_error_status=status, result="Oops\nmore")
    with pytest.raises(ProviderUnavailableError, match=r"Oops$") as excinfo:
        runner.run(make_task(), SPEC)
    assert excinfo.value.transient is transient


@pytest.mark.parametrize("output", [None, {"value": "x"}])
def test_output_not_matching_the_type(tmp_path: Path, output: object) -> None:
    with pytest.raises(LLMOutputInvalidError):
        answering(tmp_path, structured_output=output).run(make_task(), SPEC)


def test_structured_retries_exhausted(tmp_path: Path) -> None:
    runner = answering(tmp_path, 1, is_error=True, subtype="error_max_structured_output_retries")
    with pytest.raises(LLMOutputInvalidError, match="expected structure"):
        runner.run(make_task(), SPEC)


def test_task_validation_applies(tmp_path: Path) -> None:
    def refuse(_answer: Answer, model_id: str) -> Answer:
        raise LLMOutputInvalidError(model_id, "too small")

    task = LLMTask(
        role="pick",
        prompt_version="v",
        system_prompt="s",
        user_prompt="u",
        output_type=Answer,
        validate=refuse,
    )
    with pytest.raises(LLMOutputInvalidError, match="too small"):
        answering(tmp_path).run(task, SPEC)


def test_unreadable_output(tmp_path: Path) -> None:
    executable = command(tmp_path, "print('bad flag', file=sys.stderr); sys.exit(2)")
    runner = ClaudeAgentRunner(None, {}, executable)
    with pytest.raises(ProviderUnavailableError, match="exited with 2: bad flag") as excinfo:
        runner.run(make_task(), SPEC)
    assert not excinfo.value.transient


def test_missing_command() -> None:
    runner = ClaudeAgentRunner(None, {}, "/nonexistent/claude")
    with pytest.raises(ProviderUnavailableError, match="cannot run Claude Code") as excinfo:
        runner.run(make_task(), SPEC)
    assert not excinfo.value.transient


def test_timeout(tmp_path: Path) -> None:
    runner = ClaudeAgentRunner(None, {}, command(tmp_path, "time.sleep(30)"))
    with pytest.raises(ProviderUnavailableError, match="no answer within 1 s") as excinfo:
        runner.run(make_task(), SPEC.model_copy(update={"timeout_s": 1.0}))
    assert excinfo.value.transient
