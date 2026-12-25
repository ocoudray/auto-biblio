# Upgrade a data repository to 0.7

Version 0.7 adds the [knowledge wiki](wiki.md): the skills that draft its pages, the weekly
`wiki link` step and the wiki section of the site.

Generate the new files in a scratch directory, then copy them:

```bash
auto-biblio init /tmp/fresh
```

1. **Pin the new version.** Replace the tag in both workflows by `@v0.7.0`.
2. **Skills and guide.** Copy `/tmp/fresh/.claude/skills/` (`wiki-plan`, `wiki-rediger`,
   `wiki-reprendre`) and `/tmp/fresh/wiki/GUIDE.md` into the data repository.
3. **Workflows.** Copy `/tmp/fresh/.github/workflows/wiki-check.yml`, and replace
   `.github/workflows/weekly.yml` by the new one: it adds the `Wiki link` step between
   `Analyze` and `Site build`.
4. **LLM chain.** Add the `wiki_link` chain to `config/llm.yaml`:

   ```yaml
   chains:
     wiki_link: [flash-lite, flash-lite-3.1, gemma]
   ```

5. **First domain.** Run `/wiki-plan llm` with Claude Code in the data repository, review and
   merge its pull request, then draft the pages one by one with `/wiki-rediger`.

As soon as `wiki/` exists (the guide is enough), `wiki link` runs every week: with no notion
yet, it only collects the concepts the notes use into `state/wiki/candidates.json`, which
`/wiki-plan` reads. The site shows its wiki section once a domain `index.md` is merged.

## 0.7.1

The `Commit state` step of both workflows now replays its commit on top of `main` before
pushing, and retries up to three times: a pull request merged while a run is going (a wiki
page, typically) no longer makes the run lose its state. Replace the `Commit state` step of
`daily.yml` and `weekly.yml` by the one `auto-biblio init /tmp/fresh` writes, and pin
`@v0.7.1`.

## Unreleased

An overloaded provider could leave a call hanging for up to 20 minutes, until the weekly job
hit its own limit and lost the triage and the digest.

- A call is now given up after `timeout_s` seconds (default 240), then retried like any other
  provider failure. The setting is optional, per model, in `config/llm.yaml`.
- The `Analyze` step stops after 30 minutes and the digest is sent without the missing notes.
  Add `timeout-minutes: 30` to this step of `weekly.yml`.

A [reading committee](triage.md#reading-committee) now reduces the digest to 0 to 3 items, and
models can run on a [Claude subscription](triage.md#claude-subscription).

1. **Secret.** Run `claude setup-token` and save the token as `CLAUDE_CODE_OAUTH_TOKEN`.
   Without it, the free Gemini models of the chain do the work.
2. **`config/llm.yaml`.** Add the `opus` model and the `pick` chain, and put `opus` first in
   `deep_analysis` (see the file `auto-biblio init /tmp/fresh` writes).
3. **`weekly.yml`.** Add the `Install Claude Code` and `Pick` steps between `Triage` and
   `Analyze`, and give the token to `Pick` and `Analyze`.
4. **`config/triage.yaml`.** Set `learning.weak_negative_weight` to 0: an item shown without
   reaction no longer counts against its topic.
5. **`daily.yml`.** Pin the same version as `weekly.yml`: it reads the new 🔁 reaction.

A daily [scouting](triage.md#scouting) step now has Claude Haiku read every new item. Pin the
new version first: an older one rejects the new keys of `config/llm.yaml`.

**Change `config/triage.yaml` in the same commit as the pin.** With `candidates: 50`, the value of
every earlier version, the new version refuses the file, and the daily collection stops too. The
new values are in the second list below. Run `auto-biblio validate-config` before pushing.

1. **`config/llm.yaml`.** Add the `haiku` model, the `scout` chain and `scout_budget`, and set
   `max_output_tokens: 8192` on the two Flash-Lite models.
2. **`daily.yml`.** Add the `Install Claude Code` and `Scout` steps before `Commit state`, and
   set the job's `timeout-minutes` to 45.
3. **`weekly.yml`.** Move `Install Claude Code` before `Triage`, add the `Scout` step between
   them, and raise the job's `timeout-minutes` (value below).
4. **Both workflows.** Give `actions/checkout` the `ref` shown in the new files. On Sunday
   the weekly run may wait for the daily one; without `ref` it would start from the commit
   of its trigger, conflict with the scouting journal just pushed and lose the week's state.

The ratings of the scouting now choose most of the candidates, Claude Opus judges them, and the
digest starts with the [landmark ideas](triage.md#selection) of the week.

1. **`config/triage.yaml`.** Set `candidates: 80` and add `scout_slots`, `popular_slots`,
   `landmark_max`, `landmark_impact` and `landmark_impact_off_theme`. Keeping `candidates: 50`
   with the default places is refused when the file is loaded: 45 + 15 places do not fit.
   Remove the `discovery` section: it is still accepted, but ignored.
2. **`config/llm.yaml`.** Put `opus` first in the `triage` chain, set its `batch_size` to 20, and
   raise `weekly_budget.tokens` to 900000 for the six deep analyses a week can now have.
3. **`config/analysis.yaml`.** Add `max_landmarks: 3` (the default).
4. **`weekly.yml`.** Give the Claude token to the `Triage` step, and set the job's
   `timeout-minutes` to 120.

Popularity is now measured in votes per day since the publication, so the usual selection changes
a little too: see [the scores](triage.md#scores).

Journals already in `state/` stay readable. Try the new configuration on a past week with
[`eval replay`](triage.md#replay-a-past-week) before the first digest.

Scouting draws on the limits of the Claude subscription every day. If that is too much, give the
`scout` chain an API model or only the Flash-Lite ones.
