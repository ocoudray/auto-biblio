# Triage

Every Sunday, `auto-biblio triage` turns the items collected during the week into a short,
ranked and justified selection; `auto-biblio digest` mails it. The full design is in the
[triage spec](superpowers/specs/2026-10-10-triage-design.md). Every constant below is a key of
`config/triage.yaml` (the file `init` writes lists them all with their defaults).

## Pipeline

```
DAILY            collect → signals refresh → feedback ingest → scout (LLM) → health
WEEKLY           scout: what the daily runs left
                 triage: window → embed → features → 80 candidates → context → jury (LLM) → selection
                 pick: landmark ideas and items to read, chosen by the reading committee (LLM)
                 digest: journal → HTML + text → SMTP
```

`triage` writes `state/triage/<ISO week>.json`, the journal of every candidate (selected or
not) with the features, LLM verdict and score that decided its fate. `digest` only reads that
journal: if the mail fails, re-run `digest` alone.

## Scouting

`auto-biblio scout` has a fast model (Claude Haiku by default) read the title and the abstract
of **every** item first seen during the last `window_days` days. Each gets an **impact** from 0
(not about AI) to 5 (could change how things are done across a large part of AI), whatever its
popularity, its authors or its distance to the themes. Something that is not about AI gets 0,
even a breakthrough in its own field. A bold claim with little support is
rated for what it would change if it holds. The best ratings earn most of the candidate places
of the [selection](#selection) below.

The journal is `state/scout/<month>.jsonl`, one line per item, saved after each batch. An item
is read once; what a run could not read (`--max-minutes`, 14 by default, failed models,
`scout_budget` reached in `config/llm.yaml`) is read by the next one. A model that fails
twice in a row is skipped for the rest of the run. A failed run shows up in the pipeline health of the
digest and never blocks it.

## Fairness across sources

Sources do not provide the same material: an arXiv paper has a 200-word abstract, a Hacker
News post often only a title, a GitHub repository counts stars while a paper has no signal.
The triage puts every item on comparable scales before combining anything.

| Problem | Answer |
|---|---|
| Longer texts get different similarities | Every item is embedded in the same shape: title + `embed_summary_words` words |
| Families have different similarity scales | Similarity is turned into a **percentile within the item's family** (paper, repo, discussion, feed), over `reference_days` |
| Small families give unstable percentiles | Below `min_family_population` items, the global population is used |
| Signals have different scales | Popularity is the percentile of the signal's velocity **within its kind** (stars vs stars) |
| arXiv has no signal | No signal means `neutral_popularity` (0.5), not 0 |
| arXiv dominates by volume | The places by popularity go to each family in turn, and each family first gets `family_floor` of the places by profile |

## Scores

- **Relevance**: `max over themes (weight × percentile)`, with two anchors per theme: the
  `description` and `label: keywords`.
- **Popularity**: `log1p(growth per day)` over the window, ranked within its signal kind; the
  best kind wins. For an item found during the window, the votes it already had are averaged over
  the days since its publication (since its discovery when the date is unknown), and the growth
  observed since then counts when it is faster: a paper keeps the votes of its first day, and an
  old repository found this week does not pass for a new success. A repository of unknown age
  (found through a link) counts only for the stars seen arriving.
- **Prescore**: `weights.relevance × relevance + weights.popularity × popularity +
  weights.multi_source × multi + weights.watched × watched`.
- **Final score (fixed)**: `llm_weight × LLM relevance + (1 − llm_weight) × prescore`; an
  item the LLM did not triage keeps its prescore and is shown as *non vérifié*.

## Selection

1. Exclusion rules (`exclude`, `global_exclude`) drop items before any score, on whole words.
2. An item already shown is out, unless it is a **revenant**: at least `revenant.min_age_days` old, and either very popular over
   the window or newly seen by another family (an old paper reaching Hacker News), at most
   once every `revenant.cooldown_weeks`.
3. The `candidates` places (80) are given in this order, without duplicates:

    | Places | To | Condition |
    |---|---|---|
    | `scout_slots` (45) | the best impacts of the scouting | impact of 3 or more |
    | `popular_slots` (15) | the most popular items, one family at a time | not rated 0 by the scouting |
    | the 20 others and all those left free | the best prescores | `relevance ≥ relevance_gate` |

    Popularity is the safety net of the scouting, and the only way back for an item already
    judged in a previous week.
4. The jury (Claude Opus by default) rates each theme from 0 to 5 in batches (titles-only items
   get a snippet from the page, the README or the model card first). It also rates the
   **impact**, on the scale of the scouting but without seeing its rating, and the **evidence**:
   `solid`, `partial` or `claim_only`. It only reads the abstract: evidence is what the text
   reports, not something that was verified.
5. **Landmark ideas**, at most `landmark_max` (8): items of a theme with an impact of at least
   `landmark_impact` (4), and items outside the themes with `landmark_impact_off_theme` (5). An
   item belongs to a theme from a score of `relevance_threshold` (`config/analysis.yaml`).
6. **Themes**: an item whose best score is at most `llm_gate` is dropped, then at most
   `per_theme_max` items per theme and `selected` in total, landmark ideas not counted. A quiet
   week gives a shorter digest, never a padded one.

The journal says which place each candidate came through (`via`). When the scouting read less than
95 % of the new items, the digest footer says so; without any scouting, the places go to popularity
and to the profile.

## Reading committee

`auto-biblio pick` runs after the triage and builds two separate lists, possibly empty, with a
reason and a caveat for each item (limits in `config/analysis.yaml`):

- ***Idées marquantes***, at most `max_landmarks` (3), among the landmark ideas: what would change
  if the idea holds, and what is missing to believe it. *À confirmer* marks an item whose text
  makes a claim without visible support.
- ***Pour tes thèmes***, at most `max_picks` (3), among the whole selection.

The mail then only shows these items; the rest of the selection stays in the knowledge base and in
the online digest. They are also the items `analyze` reads in full.

The model sees the abstracts of the selection and the reader's latest 40 reactions with their
comments, so a comment changes the choices from the following week, long before there are
enough labels to train a scoring.

The journal is `state/picks/<ISO week>.json`. If the step fails, the digest shows the whole
selection, landmark ideas first, and the `deep_count` first items are read in full.

## Claude subscription

A model id `claude-agent:<model>` runs through [Claude Code](https://code.claude.com/docs/en/headless)
with the token of a Claude Pro or Max plan instead of an API key:

1. Run `claude setup-token` on your machine; the token is valid for one year.
2. Save it as the `CLAUDE_CODE_OAUTH_TOKEN` secret of the data repository.

Calls draw on the usage limits of the plan, shared with your other uses of Claude, and are
counted as free in `llm.yaml`. Without the token, or once a limit is reached, the next model
of the chain takes over, and the digest names the model that made the picks. Claude Code runs
in an empty directory without any tool, setting or MCP server, and receives no other secret:
an instruction hidden in an article has nothing to act with.

## LLM, budget and degradation

`config/llm.yaml` lists the models, the chain tried for each role and the weekly budget
(dollars for paid models, tokens for all). A model whose API key is missing is skipped. Calls
to a model are spaced by its `min_interval_s`, to stay under the free tiers' requests-per-minute
caps. A rate limit or an overloaded provider is retried up to `max_retries` times (default 2),
after the delay the provider asks for or an exponential backoff; so
is a call left without an answer for `timeout_s` seconds (default 240). A spent daily quota or an
unknown model is not retried, and the model is skipped for the rest of the run; so is a model
whose `tpm` (tokens per minute) is smaller than the call. Google's free tier gives each model
its own quota: the default `llm.yaml` chains several Flash models for the large prompts.
On a persisting quota or availability error, or an invalid answer after one corrective retry,
the next model of the chain takes over; every fallback is written in the journal and the digest footer.
Answers are cached in `state/llm_cache/`, so re-running a week costs nothing and never
exceeds its budget. When the budget runs out, the remaining items are kept unverified.

## Feedback and learning

Each digest line has 👍 / 🔁 / 👎 links that open a prefilled issue in the data repository; the
daily `feedback ingest` records it in `state/feedback/` and closes the issue. A sentence written
in the issue, under the marked line, is kept as a comment for the reading committee.

| Label | Source | Use |
|---|---|---|
| positive | 👍 | training and evaluation |
| negative | 👎 | training and evaluation |
| none | 🔁 already known: right topic, nothing new | shown to the reading committee only |
| weak negative | shown, no reaction after `learning.weak_negative_grace_days` | training only, weighted by `learning.weak_negative_weight`; 0 by default, since an item nobody read is not a bad item |

Once `learning.min_reliable_labels` reliable labels exist (with `learning.min_per_polarity`
of each), landmark ideas left out since they do not depend on the themes, a logistic regression is trained every week, with and without weak negatives. Both
are evaluated by cross-validation **grouped by digest week, on reliable labels only**; the
better one replaces the fixed scoring if its AUC reaches `learning.min_auc`. The journal and
the digest footer show which scoring ran, its AUC and coefficients.
`auto-biblio eval scoring` compares the three variants at any time.

## Replay a past week

`auto-biblio eval replay` runs the scouting, the jury and the committee on a past week, to try a
configuration before using it:

```bash
auto-biblio eval replay --week 2026-W46 --config config --out ../replay-w46 --expect arxiv:2612.22573
```

It works on a copy of `state/` that knows nothing later than the original triage (or the Sunday of
the week at 12:00 UTC): later items, sightings, votes, reactions and journals are left out. The
text of an item is the one stored today. It sends no mail and never writes in the data repository.
`--out` must be a new directory, or the one of a previous replay.

`report.md` gives the share of items read, the ratings, the tokens and durations, the 80
candidates, the choices of the committee, and what became of each `--expect` item. A replay reads a
whole week with the scouting model, about 1.4 million tokens. Running it again with the same
`--out` reuses these ratings but asks the jury and the committee again, so that trying another
jury setting is cheap.
