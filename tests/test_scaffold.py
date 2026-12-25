from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml

from auto_biblio.repo_config.analysis import AnalysisConfig
from auto_biblio.repo_config.loader import load_repo_config
from auto_biblio.repo_config.triage import TriageConfig
from auto_biblio.scaffold import ScaffoldExistsError, scaffold_data_repo

EXPECTED = [
    ".claude/skills/wiki-plan/SKILL.md",
    ".claude/skills/wiki-rediger/SKILL.md",
    ".claude/skills/wiki-reprendre/SKILL.md",
    ".github/workflows/daily.yml",
    ".github/workflows/weekly.yml",
    ".github/workflows/wiki-check.yml",
    ".gitignore",
    "config/analysis.yaml",
    "config/llm.yaml",
    "config/profile.yaml",
    "config/sources.yaml",
    "config/triage.yaml",
    "kb/.gitkeep",
    "state/.gitkeep",
    "wiki/GUIDE.md",
]


def test_scaffold_creates_files(tmp_path: Path) -> None:
    created = scaffold_data_repo(tmp_path, "1.2.3")
    assert sorted(p.relative_to(tmp_path).as_posix() for p in created) == EXPECTED
    assert all(p.is_file() for p in created)


def test_scaffolded_config_is_valid(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    config = load_repo_config(tmp_path)
    assert [t.id for t in config.profile.themes] == [
        "agentic",
        "rag-scale",
        "tabular-fm",
        "llm-arch",
        "ai-dev-practices",
        "vlm-vs-ocr",
        "doc-dataification",
    ]
    types = {s.type for s in config.sources.sources}
    assert types == {"arxiv", "hf_papers", "github_search", "github_releases", "hackernews", "rss"}
    assert "pydantic/pydantic-ai" in config.profile.watched_repos()


def test_workflow_pins_version(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    workflow = (tmp_path / ".github" / "workflows" / "daily.yml").read_text()
    assert "auto-biblio@v1.2.3" in workflow
    assert 'cron: "0 5 * * *"' in workflow
    assert "${{ secrets.GITHUB_TOKEN }}" in workflow


def test_refuses_to_overwrite(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "profile.yaml").write_text("mine")
    with pytest.raises(ScaffoldExistsError) as excinfo:
        scaffold_data_repo(tmp_path, "1.2.3")
    assert excinfo.value.paths == (tmp_path / "config" / "profile.yaml",)
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == ["profile.yaml"]
    assert (tmp_path / "config" / "profile.yaml").read_text() == "mine"


def test_templates_ship_with_package() -> None:
    template = files("auto_biblio.scaffold_templates").joinpath("sources.yaml")
    assert "arxiv" in template.read_text(encoding="utf-8")


def test_workflow_commits_state_even_when_collect_fails(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    workflow = (tmp_path / ".github" / "workflows" / "daily.yml").read_text()
    commit_step = workflow[workflow.index("- name: Commit state") :]
    assert "if: ${{ !cancelled() }}" in commit_step


def test_gitignore_excludes_interrupted_writes(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    assert "*.tmp" in (tmp_path / ".gitignore").read_text().splitlines()


def test_scaffolded_triage_config(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    config = load_repo_config(tmp_path)
    assert config.triage == TriageConfig()  # the template spells out the defaults
    assert config.analysis == AnalysisConfig()
    llm = config.require_llm()
    assert [s.id for s in llm.chain("triage")] == [
        "claude-agent:claude-opus-5-6",
        "google:gemini-3.5-flash-lite",
        "google:gemini-3.1-flash-lite",
        "google:gemma-4-31b-it",
    ]
    llm.require("triage", "pick", "short_note", "deep_analysis", "synthesis")
    assert llm.chain("triage")[0].batch_size == 20  # 80 candidates in 4 calls
    assert llm.weekly_budget.tokens == 900_000
    assert "discovery" not in (tmp_path / "config/triage.yaml").read_text()
    for role in ("pick", "deep_analysis"):
        first, second, *_ = llm.chain(role)
        assert first.id == "claude-agent:claude-opus-5-6"
        assert second.id == "google:gemini-3.8-flash"  # the free fallback of the subscription
    # Every model of the large-prompt chains can take the largest prompt the analysis sends.
    assert all(s.fits(config.analysis.max_input_chars) for s in llm.chain("deep_analysis"))
    assert all(s.fits(config.analysis.synthesis_max_chars) for s in llm.chain("synthesis"))


def test_workflows_pin_the_version(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    daily = (tmp_path / ".github/workflows/daily.yml").read_text()
    weekly = (tmp_path / ".github/workflows/weekly.yml").read_text()
    for workflow in (daily, weekly):
        assert "auto-biblio@v1.2.3" in workflow
        assert "${{ secrets.GITHUB_TOKEN }}" in workflow
    assert "auto-biblio signals refresh" in daily
    assert "auto-biblio feedback ingest" in daily
    assert "auto-biblio health" in daily
    assert "issues: write" in daily
    assert "auto-biblio triage" in weekly
    assert "auto-biblio analyze" in weekly
    assert "continue-on-error: true" in weekly
    assert "git add state kb" in weekly
    assert '${WEEK:+--week "$WEEK"}' in weekly


def workflow_job(tmp_path: Path, file: str, job: str) -> dict[str, Any]:
    scaffold_data_repo(tmp_path, "1.2.3")
    raw = yaml.safe_load((tmp_path / ".github/workflows" / file).read_text())
    return raw["jobs"][job]


def steps_of(job: dict[str, Any]) -> dict[str, dict[str, object]]:
    return {str(step["name"]): step for step in job["steps"] if "name" in step}


def weekly_steps(tmp_path: Path) -> dict[str, dict[str, object]]:
    return steps_of(workflow_job(tmp_path, "weekly.yml", "triage"))


def test_daily_scouts_between_the_feedback_and_the_commit(tmp_path: Path) -> None:
    job = workflow_job(tmp_path, "daily.yml", "collect")
    steps = steps_of(job)
    names = list(steps)
    start = names.index("Ingest feedback")
    assert names[start : start + 4] == [
        "Ingest feedback",
        "Install Claude Code",
        "Scout",
        "Commit state",
    ]
    assert job["timeout-minutes"] == 45
    assert steps["Scout"]["timeout-minutes"] == 20
    assert steps["Scout"]["run"] == "auto-biblio scout"
    for name in ("Install Claude Code", "Scout"):
        assert steps[name]["continue-on-error"] is True
        assert "!cancelled()" in str(steps[name]["if"])


def test_daily_model_secrets_only_reach_the_scouting(tmp_path: Path) -> None:
    job = workflow_job(tmp_path, "daily.yml", "collect")
    steps = steps_of(job)
    for secret in ("CLAUDE_CODE_OAUTH_TOKEN", "GEMINI_API_KEY"):
        assert [n for n, s in steps.items() if secret in str(s)] == ["Scout"]
        assert secret not in str(job["env"])


def test_weekly_catches_up_on_the_scouting_before_the_triage(tmp_path: Path) -> None:
    job = workflow_job(tmp_path, "weekly.yml", "triage")
    steps = steps_of(job)
    assert job["timeout-minutes"] == 120
    assert steps["Scout"]["timeout-minutes"] == 20
    assert steps["Scout"]["continue-on-error"] is True
    assert steps["Scout"]["run"] == "auto-biblio scout"


@pytest.mark.parametrize(("file", "job"), [("daily.yml", "collect"), ("weekly.yml", "triage")])
def test_a_run_that_waited_starts_from_the_latest_state(
    tmp_path: Path, file: str, job: str
) -> None:
    # On Sunday the weekly run may wait for the daily one: by default it would check out the
    # commit of its trigger, and conflict with the state the daily run has just pushed.
    checkout = workflow_job(tmp_path, file, job)["steps"][0]
    assert checkout["uses"] == "actions/checkout@v4"
    assert checkout["with"] == {"ref": "${{ github.ref_name }}"}


def test_scouting_models(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    llm = load_repo_config(tmp_path).require_llm()
    chain = llm.chain("scout")
    assert [s.id for s in chain] == [
        "claude-agent:claude-haiku-5-5",
        "google:gemini-3.5-flash-lite",
        "google:gemini-3.1-flash-lite",
    ]
    assert chain[0].batch_size == 60
    # A verdict takes up to 100 tokens: the default of 4096 could cut an answer short.
    assert all(s.max_output_tokens == 8192 for s in chain)
    assert llm.scout_budget.tokens == 1_000_000


def test_weekly_builds_and_deploys_the_site_before_the_digest(tmp_path: Path) -> None:
    steps = weekly_steps(tmp_path)
    names = list(steps)
    assert names[names.index("Analyze") :] == [
        "Analyze",
        "Wiki link",
        "Site build",
        "Site deploy",
        "Digest",
        "Keep the dry-run digest",
        "Keep the dry-run site",
        "Commit state",
        "Report a site failure",
    ]
    assert steps["Site build"]["continue-on-error"] is True
    assert steps["Site build"]["run"] == "auto-biblio site build --out site"
    deploy = steps["Site deploy"]
    assert deploy["continue-on-error"] is True
    assert deploy["uses"] == "cloudflare/wrangler-action@v3"
    assert "inputs.dry_run" in str(deploy["if"])
    assert "pages deploy site" in str(deploy["with"])
    assert "${{ secrets.CLOUDFLARE_API_TOKEN }}" in str(deploy["with"])
    assert "inputs.dry_run" in str(steps["Keep the dry-run site"]["if"])


def test_weekly_analysis_cannot_use_up_the_time_of_the_job(tmp_path: Path) -> None:
    analyze = weekly_steps(tmp_path)["Analyze"]
    assert analyze["timeout-minutes"] == 30
    assert analyze["continue-on-error"] is True


def test_weekly_picks_before_the_analysis_without_blocking(tmp_path: Path) -> None:
    steps = weekly_steps(tmp_path)
    names = list(steps)
    start = names.index("Install Claude Code")
    assert names[start : start + 5] == [
        "Install Claude Code",
        "Scout",
        "Triage",
        "Pick",
        "Analyze",
    ]
    for name in ("Install Claude Code", "Pick"):
        assert steps[name]["continue-on-error"] is True
    assert steps["Pick"]["run"] == 'auto-biblio pick ${WEEK:+--week "$WEEK"}'


def test_subscription_token_only_reaches_the_steps_that_use_it(tmp_path: Path) -> None:
    steps = weekly_steps(tmp_path)
    holders = [name for name, step in steps.items() if "CLAUDE_CODE_OAUTH_TOKEN" in str(step)]
    assert holders == ["Scout", "Triage", "Pick", "Analyze"]
    text = (tmp_path / ".github/workflows/weekly.yml").read_text()
    assert text.count("secrets.CLAUDE_CODE_OAUTH_TOKEN") == len(holders)


def test_weekly_fails_the_run_after_a_site_failure(tmp_path: Path) -> None:
    steps = weekly_steps(tmp_path)
    assert list(steps)[-1] == "Report a site failure"
    assert steps["Site build"]["id"] == "site_build"
    assert steps["Site deploy"]["id"] == "site_deploy"
    report = steps["Report a site failure"]
    assert "steps.site_build.outcome == 'failure'" in str(report["if"])
    assert "steps.site_deploy.outcome == 'failure'" in str(report["if"])
    assert "exit 1" in str(report["run"])


def test_weekly_links_the_wiki_without_blocking(tmp_path: Path) -> None:
    step = weekly_steps(tmp_path)["Wiki link"]
    assert step["continue-on-error"] is True
    assert step["run"] == 'auto-biblio wiki link ${WEEK:+--week "$WEEK"}'


def test_skills_are_copied_verbatim(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    for skill in ("wiki-plan", "wiki-rediger", "wiki-reprendre"):
        text = (tmp_path / ".claude/skills" / skill / "SKILL.md").read_text()
        meta = yaml.safe_load(text.split("---")[1])
        assert meta["name"] == skill
        assert meta["description"]
        assert "$ARGUMENTS" in text
    guide = (tmp_path / "wiki/GUIDE.md").read_text()
    assert "## Règles issues des relectures" in guide


def test_wiki_check_workflow(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    raw = yaml.safe_load((tmp_path / ".github/workflows/wiki-check.yml").read_text())
    # PyYAML reads the `on` key as the boolean True.
    assert raw[True]["pull_request"]["paths"] == ["wiki/**"]
    runs = [str(step.get("run", "")) for step in raw["jobs"]["check"]["steps"]]
    assert any("auto-biblio@v1.2.3" in run for run in runs)
    assert "auto-biblio wiki check" in runs
    assert "auto-biblio site build --out site" in runs


def test_wiki_link_chain(tmp_path: Path) -> None:
    scaffold_data_repo(tmp_path, "1.2.3")
    llm = load_repo_config(tmp_path).require_llm()
    assert [s.id for s in llm.chain("wiki_link")] == [
        "google:gemini-3.5-flash-lite",
        "google:gemini-3.1-flash-lite",
        "google:gemma-4-31b-it",
    ]


@pytest.mark.parametrize("workflow", ["daily.yml", "weekly.yml"])
def test_state_commit_replays_on_a_moved_branch(tmp_path: Path, workflow: str) -> None:
    # A wiki PR merged during the run must not lose the run's state.
    scaffold_data_repo(tmp_path, "1.2.3")
    raw = yaml.safe_load((tmp_path / ".github/workflows" / workflow).read_text())
    steps = next(iter(raw["jobs"].values()))["steps"]
    run = str(next(s for s in steps if s.get("name") == "Commit state")["run"])
    assert run.index("git pull --rebase") < run.index("git push")
    assert "for attempt in 1 2 3" in run
    assert "git rebase --abort" in run
