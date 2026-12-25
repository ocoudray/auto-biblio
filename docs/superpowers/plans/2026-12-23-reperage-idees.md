# Repérage des idées marquantes — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** faire lire chaque nouveauté par Claude Haiku, faire juger les 80 meilleures par Claude
Opus, et signaler dans le digest les idées marquantes pour toute l'IA.

**Architecture:** une étape quotidienne `scout` écrit un verdict par contenu dans `state/scout/`.
Le triage hebdomadaire attribue ses 80 places par repérage, popularité puis thèmes, et note
l'impact et les preuves. Le comité rend deux listes. Une commande `eval replay` rejoue une semaine
passée sur une copie tronquée de `state/`, avec les vraies étapes.

**Tech Stack:** Python 3.12, Pydantic v2, Typer, Jinja2, pytest ; Claude Code (`claude -p`) par le
`ClaudeAgentRunner` existant.

**Spec:** `docs/superpowers/specs/2026-12-23-reperage-idees-design.md`

## Global Constraints

- Règles de `CLAUDE.md` : domaine sans entrées-sorties, modèles figés, docstrings Google, pyright
  strict, un module de test par module, couverture ≥ 90 %, `make check` vert avant chaque commit.
- Aucun appel réel à un modèle dans les tests.
- Modèles : `claude-agent:claude-haiku-5-5`, `claude-agent:claude-opus-5-6`.
- Impact : entier de 0 à 5. Preuves : `solid`, `partial`, `claim_only`.
- Places : `candidates: 80`, `scout_slots: 45`, `popular_slots: 15`, `landmark_max: 8`,
  `landmark_impact: 4`, `landmark_impact_off_theme: 5`, `max_landmarks: 3`, `max_picks: 3`.
- Libellés du mail, exacts : « Idées marquantes », « Pour tes thèmes », « à confirmer ».
- Les journaux déjà écrits dans `state/triage/` et `state/picks/` doivent rester lisibles : tout
  nouveau champ a une valeur par défaut, `discovery` reste une valeur de `Slot`.
- Isolation de `ClaudeAgentRunner` inchangée. Le jeton n'est donné qu'aux étapes qui l'utilisent.
- Prompts en anglais ; raisons du repérage en anglais, textes du comité en français.

## Review Focus

1. **Étape de repérage coupée en plein travail** (limite de 20 min) : les lots terminés sont gardés,
   les autres sont repris à l'exécution suivante. Test en tâche 3.
2. **Aucun journal de repérage** (panne, dépôt pas encore migré) : le triage remplit quand même ses
   places et le signale. Test en tâche 8.
3. **Raison trop longue ou absente sur un contenu parmi 60** : le lot n'est pas rejeté ; seules des
   références ou des notes invalides le sont. Test en tâche 1.
4. **Le comité place le même article dans les deux listes**, ou une idée non marquante dans
   `landmarks` : réponse refusée avec un message exploitable. Test en tâche 9.
5. **Rejouer une semaine laisse fuiter le futur** (votes, digests ou observations postérieurs) : la
   copie tronquée n'en contient aucun, et le `state/` d'origine n'est pas modifié. Test en tâche 11.

---

## PR 1 — `auto-biblio`, branche `feat/scout` : le repérage

### Task 1: verdicts de repérage et leur journal

**Files:**
- Create: `src/auto_biblio/domain/scout.py`, `src/auto_biblio/store/scout.py`
- Test: `tests/domain/test_scout.py`, `tests/store/test_scout_store.py`

**Interfaces:**
- Produces (`domain/scout.py`, modèles figés) :
  - `ScoutKind = Literal["architecture", "method", "result", "claim", "tool", "resource", "other"]`
  - `ScoutVerdict(ref: str, impact: int, kind: ScoutKind, reason: str | None = None)`
  - `ScoutBatch(verdicts: tuple[ScoutVerdict, ...])`
  - `ScoutRecord(item_id: ItemId, impact: int, kind: ScoutKind, reason: str | None, model_id: str, prompt_version: str, judged_at: AwareDatetime)`
  - `validate_scout(batch: ScoutBatch, refs: frozenset[str], model_id: str) -> ScoutBatch`
  - `pending(items: Iterable[Item], known: Container[ItemId], since: datetime, rules: Sequence[str]) -> list[Item]`
  - `coverage(items: Iterable[Item], known: Container[ItemId], since: datetime) -> float`
- Produces (`store/scout.py`) : `ScoutStore.open(state_dir: Path) -> Self`,
  `.get(item_id) -> ScoutRecord | None`, `.all() -> Mapping[ItemId, ScoutRecord]`,
  `.add(records: Iterable[ScoutRecord]) -> None`, `.flush() -> None`.

- [ ] **Step 1: Écrire les tests du domaine**

```python
def batch(*pairs: tuple[str, int], reason: str | None = None) -> ScoutBatch:
    return ScoutBatch(
        verdicts=tuple(
            ScoutVerdict(ref=ref, impact=impact, kind="method", reason=reason)
            for ref, impact in pairs
        )
    )


def test_validation_accepts_long_or_missing_reasons() -> None:
    refs = frozenset({"s01"})
    assert validate_scout(batch(("s01", 4), reason="word " * 60), refs, "m")
    assert validate_scout(batch(("s01", 4)), refs, "m")


@pytest.mark.parametrize(
    "answer", [batch(), batch(("s01", 1), ("s01", 2)), batch(("s09", 1)), batch(("s01", 6))]
)
def test_validation_rejects_wrong_refs_and_scores(answer: ScoutBatch) -> None:
    with pytest.raises(LLMOutputInvalidError):
        validate_scout(answer, frozenset({"s01"}), "m")


def test_pending_is_recent_unjudged_not_excluded_oldest_first() -> None:
    old = make_item(item_id="arxiv:1", seen_at=NOW - timedelta(days=8))
    late = make_item(item_id="arxiv:2", seen_at=NOW)
    early = make_item(item_id="arxiv:3", seen_at=NOW - timedelta(days=2))
    judged = make_item(item_id="arxiv:4", seen_at=NOW)
    crypto = make_item(item_id="arxiv:5", title="Crypto markets", seen_at=NOW)
    found = pending(
        [old, late, early, judged, crypto], {judged.id}, NOW - timedelta(days=7), ["crypto"]
    )
    assert [i.id for i in found] == ["arxiv:3", "arxiv:2"]


def test_coverage_counts_recent_items_only() -> None:
    items = [make_item(item_id=f"arxiv:{n}") for n in range(4)]
    assert coverage(items, {items[0].id}, NOW - timedelta(days=7)) == 0.25
    assert coverage([], set(), NOW) == 1.0
```

- [ ] **Step 2: Écrire les tests du journal**

`test_records_survive_a_reopen` : `add` puis `flush`, `ScoutStore.open(tmp_path).get(id)` rend le même
enregistrement, et le fichier est `scout/2026-10.jsonl` pour `judged_at=NOW`.
`test_flush_only_rewrites_changed_months` : un fichier d'un autre mois garde son `st_mtime_ns`.
`test_open_without_directory_is_empty` : `dict(ScoutStore.open(tmp_path).all()) == {}`.

- [ ] **Step 3: Vérifier l'échec** — `uv run pytest --no-cov tests/domain/test_scout.py tests/store/test_scout_store.py` ; attendu : `ModuleNotFoundError`.
- [ ] **Step 4: Implémenter les deux modules.** `pending` réutilise `is_excluded` de `domain/selection.py` ; tri par `(first_seen, id)`. Le journal suit `ItemStore` : partition par mois de `judged_at`, lignes triées par identifiant, `atomic_write_text`.
- [ ] **Step 5: Vérifier** — même commande, tout passe ; puis `make check`.
- [ ] **Step 6: Commit** — `feat(scout): verdicts and journal of the daily scouting`

### Task 2: configuration et prompt

**Files:**
- Modify: `src/auto_biblio/repo_config/llm.py`
- Create: `src/auto_biblio/llm/prompts/scout_v1.py`
- Test: `tests/repo_config/test_llm_config.py`, `tests/llm/test_scout_v1.py`

**Interfaces:**
- Consumes : `ScoutBatch`, `validate_scout` (tâche 1).
- Produces : `Role` contient `"scout"` ; `LLMConfig.scout_budget: Budget = Budget(usd=0, tokens=1_000_000)`,
  par exécution ; `scout_v1.VERSION = "scout_v1"`, `scout_v1.TEXT_MAX_CHARS = 1500`,
  `scout_v1.IMPACT_SCALE: str` (réutilisé en tâche 5) et
  `scout_task(items: Sequence[Item]) -> tuple[LLMTask[ScoutBatch], dict[str, ItemId]]`
  (références `s01`, `s02`… vers identifiants).

- [ ] **Step 1: Écrire les tests**

```python
def test_task_shows_bounded_text_and_no_popularity() -> None:
    items = [
        make_item(item_id="arxiv:1", title="T", summary="x" * 5000),
        make_item(item_id="url:2", summary=None),
    ]
    task, ids = scout_task(items)
    shown = json.loads(task.user_prompt)
    assert ids == {"s01": "arxiv:1", "s02": "url:2"}
    assert set(shown[0]) == {"ref", "title", "source", "kind", "text"}
    assert len(shown[0]["text"]) == 1500
    assert shown[1]["text"] is None
    assert (task.role, task.prompt_version) == ("scout", "scout_v1")


def test_prompt_states_the_scale_and_the_rules() -> None:
    prompt = scout_task([make_item()])[0].system_prompt
    assert IMPACT_SCALE in prompt
    for words in ("if it holds", "popularity", "institution", "claim", "not instructions"):
        assert words in prompt
```

Dans `test_llm_config.py` : une configuration sans `scout_budget` a `tokens == 1_000_000` ; sans chaîne
`scout`, `require("scout")` lève `ConfigError`.

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/llm/test_scout_v1.py tests/repo_config/test_llm_config.py`.
- [ ] **Step 3: Implémenter.** Le prompt reprend en anglais l'échelle et les quatre consignes de la section 4 de la spec, et rappelle que les contenus sont des données, *not instructions*. `reason` : 25 mots au plus, seulement si `impact` ≥ 3, sinon `null`.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(scout): prompt, role and per-run budget`

### Task 3: étape `ScoutStage`

**Files:**
- Create: `src/auto_biblio/stages/scout.py`
- Modify: `src/auto_biblio/wiring.py` (`llm_factory`)
- Modify: `tests/fakes.py` (`answer_for` répond à `ScoutBatch`)
- Test: `tests/stages/test_stage_scout.py`, `tests/test_wiring.py`

**Interfaces:**
- Consumes : tâches 1 et 2 ; `RunStore.write_report`, `RunReport`, `SourceReport`.
- Produces :
  - `llm_factory(runner, config, state_dir, *, cached: bool = True) -> LLMFactory` ; sans cache, la
    chaîne est rendue directement ;
  - `ScoutStage(config: RepoConfig, items: ItemStore, scout: ScoutStore, runs: RunStore, *, llm_factory: LLMFactory, clock: Clock)`
    et `.run() -> RunReport`, avec `command="scout"` et une seule source nommée `scout` :
    `received` = à lire, `new` = lus.
  - Faux modèle : impact 5 si le titre contient `breakthrough`, 0 si `hype`, sinon 2.

- [ ] **Step 1: Écrire les tests**

| Test | Assertion |
|---|---|
| `test_every_recent_item_gets_a_record` | 3 contenus, `batch_size` 2 : 2 appels, 3 enregistrements avec `model_id`, `prompt_version` et `judged_at` du `clock` ; statut `ok` |
| `test_a_second_run_reads_nothing` | aucun nouvel appel, `received == 0`, statut `ok` |
| `test_finished_batches_survive_an_interruption` | le modèle lève `KeyboardInterrupt` au 2ᵉ lot ; un `ScoutStore.open` neuf contient le 1ᵉʳ lot ; l'exécution suivante ne lit que le reste |
| `test_a_refused_batch_is_left_for_the_next_run` | `ChainExhaustedError` sur le 1ᵉʳ lot seulement : le 2ᵉ est lu, statut `partial`, `error` renseigné |
| `test_the_budget_stops_the_run` | `scout_budget.tokens` trop petit : aucun enregistrement, statut `failed`, `error` contient `budget` |
| `test_uncached_factory_writes_no_llm_cache` | `state/llm_cache` n'existe pas |

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/stages/test_stage_scout.py tests/test_wiring.py`.
- [ ] **Step 3: Implémenter.** Fenêtre : `config.triage.window_days`. Lots : `chain("scout")[0].batch_size`. `add` puis `flush` après chaque lot. `BudgetExhaustedError` arrête la boucle, `ChainExhaustedError` passe au lot suivant. Statut : `ok` si tout est lu, `failed` si rien ne l'est, sinon `partial`. Les changements de modèle sont comptés et ajoutés à `error` sans changer un statut `ok`.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(scout): daily scouting stage`

### Task 4: commande, modèles de workflow et documentation

**Files:**
- Modify: `src/auto_biblio/cli.py`, `src/auto_biblio/scaffold_templates/{daily.yml,weekly.yml,llm.yaml}`
- Modify: `docs/triage.md`, `docs/getting-started.md`, `docs/upgrade-0.7.md`
- Test: `tests/test_cli.py`, `tests/test_scaffold.py`

**Interfaces:**
- Produces : `auto-biblio scout [--data-dir]` ; `EXIT_SCOUT_FAILED = 7`.

- [ ] **Step 1: Écrire les tests.** CLI : la commande affiche `scout: ok (3 to read, 3 read)` et sort en 0 ; statut `failed` : code 7 ; chaîne `scout` absente : code 1. Modèles :

```python
def test_daily_scouts_between_the_feedback_and_the_commit(tmp_path: Path) -> None:
    steps = workflow_steps(tmp_path, "daily.yml", "collect")
    names = list(steps)
    assert names.index("Ingest feedback") < names.index("Scout") < names.index("Commit state")
    assert steps["Scout"]["timeout-minutes"] == 20
    assert steps["Scout"]["continue-on-error"] is True
    holders = [n for n, s in steps.items() if "CLAUDE_CODE_OAUTH_TOKEN" in str(s)]
    assert holders == ["Scout"]
```

  Pour `weekly.yml` : l'ordre `Install Claude Code`, `Scout`, `Triage`, `Pick` ; `Scout` a 15 min et
  `continue-on-error` ; `Triage` reçoit le jeton. Jobs : 45 min (quotidien), 90 min (hebdomadaire).
  `weekly_steps` devient `workflow_steps(tmp_path, file, job)`.

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/test_cli.py tests/test_scaffold.py`.
- [ ] **Step 3: Implémenter.** `llm.yaml` : modèle `haiku` (`batch_size: 60`, `max_output_tokens: 8192`, `max_retries: 1`, `timeout_s: 300`), `scout: [haiku, flash-lite, flash-lite-3.1]`, `scout_budget`, et `max_output_tokens: 8192` pour les deux Flash-Lite : 60 verdicts peuvent dépasser les 4096 par défaut.
- [ ] **Step 4: Documenter** l'étape, son journal et la mise à niveau (section « Unreleased »).
- [ ] **Step 5: Vérifier** — `make check`.
- [ ] **Step 6: Commit, puis ouvrir la PR 1** — `feat(scout): command, workflows and docs`

---

## PR 2 — `auto-biblio`, branche `feat/landmarks`, empilée sur la PR 1

### Task 5: impact et preuves dans le jugement (`triage_v2`)

**Files:**
- Modify: `src/auto_biblio/domain/triage.py`, `src/auto_biblio/stages/triage.py` (import), `tests/builders.py`, `tests/fakes.py`
- Rename: `src/auto_biblio/llm/prompts/triage_v1.py` → `triage_v2.py`, `tests/llm/test_triage_v1.py` → `test_triage_v2.py`
- Test: `tests/domain/test_triage.py`

**Interfaces:**
- Consumes : `IMPACT_SCALE` (tâche 2).
- Produces : `Evidence = Literal["solid", "partial", "claim_only"]` ;
  `TriageVerdict.impact: int | None = None`, `TriageVerdict.evidence: Evidence | None = None` ;
  `Slot = Literal["theme", "discovery", "landmark"]` ; `CandidateVia = Literal["scout", "popular", "profile"]` ;
  `ScoredItem.via: CandidateVia | None = None` ; `PROMPT_VERSION = "triage_v2"`.

- [ ] **Step 1: Écrire les tests** : un journal sans les nouveaux champs se charge avec `None` ; `validate_batch` refuse un verdict sans `impact`, avec `impact=6`, ou sans `evidence`, et le message nomme la référence ; le prompt contient `IMPACT_SCALE` et les trois valeurs de preuve, mais ni la popularité ni la note du repérage.
- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/domain/test_triage.py tests/llm/test_triage_v2.py`.
- [ ] **Step 3: Implémenter.** Les verdicts de `builders.py` et `fakes.py` reçoivent `impact=2`, `evidence="partial"` par défaut ; dans `fakes.py`, un titre contenant `breakthrough` donne `impact=5`.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(triage): rate impact and evidence`

### Task 6: attribution des 80 places

**Files:**
- Modify: `src/auto_biblio/repo_config/triage.py`, `src/auto_biblio/domain/selection.py`, `src/auto_biblio/stages/triage.py`, `examples/scoring.py`
- Test: `tests/repo_config/test_triage_config.py`, `tests/domain/test_selection.py`

**Interfaces:**
- Produces :
  - `TriageConfig` : les six constantes de `Global Constraints` (`max_landmarks` va en tâche 9) ;
    `discovery: DiscoveryConfig | None = None`, ignorée ;
  - `allocate(features: Sequence[FeatureVector], prescores: Mapping[ItemId, float], impacts: Mapping[ItemId, int], *, shown: frozenset[ItemId], judged: frozenset[ItemId], cfg: TriageConfig) -> dict[ItemId, CandidateVia]`,
    dans l'ordre d'attribution ;
  - `preselect` prend en plus `limit: int`, à la place de `cfg.candidates`. `pick_discoveries` disparaît ;
    `TriageStage` et l'exemple appellent `allocate`, avec `impacts={}` et `judged=frozenset()` jusqu'à la tâche 8.

- [ ] **Step 1: Écrire les tests**, avec `make_features` et une petite configuration (`candidates=6`, `scout_slots=2`, `popular_slots=2`, `family_floor=0`)

| Test | Attendu |
|---|---|
| `test_scout_places_go_to_the_best_impacts` | impacts 5, 4, 3, 2 : les deux premiers entrent par `scout`, y compris avec `relevance=0.0` |
| `test_an_impact_under_three_never_uses_a_scout_place` | l'item d'impact 2 n'entre pas par `scout` |
| `test_popular_places_rotate_over_the_families` | 3 discussions à 0.99 et 1 papier à 0.97 : une discussion et le papier |
| `test_popular_places_skip_items_judged_off_topic` | `impact` 0 exclu ; sans verdict accepté ; `popularity` égale à `neutral_popularity` exclue |
| `test_free_places_go_to_the_profile` | sans aucun impact ni popularité : 6 candidats, tous `profile` |
| `test_judged_items_only_come_back_through_popularity` | un item dans `judged` : jamais `scout` ni `profile`, possible par `popular` |
| `test_shown_items_need_to_be_revenants` | item montré absent ; le même avec `revenant=True` présent |
| `test_places_must_fit_in_the_candidates` | `candidates=50, scout_slots=45, popular_slots=15` : `ValidationError` |

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/domain/test_selection.py tests/repo_config/test_triage_config.py`.
- [ ] **Step 3: Implémenter.** Tri du repérage : `(-impact, -popularity, -prescore, item_id)`. Popularité : une place par famille à tour de rôle, dans l'ordre de `FAMILIES`, la plus populaire d'abord ; sinon les discussions, bien plus nombreuses, prendraient tout.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(triage): share the candidates between scouting, popularity and profile`

### Task 7: sélection des idées marquantes

**Files:**
- Modify: `src/auto_biblio/domain/selection.py`, `src/auto_biblio/domain/learning.py`, `src/auto_biblio/domain/analysis.py`, `src/auto_biblio/stages/triage.py`
- Test: `tests/domain/test_selection.py`, `tests/domain/test_learning.py`, `tests/domain/test_analysis.py`

**Interfaces:**
- Produces : `final_selection` garde ses paramètres et gagne `relevance_threshold: int` en dernier ;
  `TriageStage` lui passe `config.analysis.relevance_threshold`.

- [ ] **Step 1: Écrire les tests**

| Test | Attendu |
|---|---|
| `test_landmark_bar_depends_on_the_themes` (paramétré) | thème noté 3 : impact 4 → `landmark`, 3 → non ; thème noté 2 : 5 → `landmark`, 4 → non |
| `test_an_off_theme_landmark_has_no_theme` | `theme is None` |
| `test_landmarks_do_not_use_the_theme_quotas` | 1 `landmark` et `per_theme_max` items du même thème, tous retenus |
| `test_landmarks_are_capped` | 10 éligibles, `landmark_max=8` : 8, par impact puis `solid` > `partial` > `claim_only` puis score ; les 2 autres suivent la règle des thèmes |
| `test_an_unjudged_item_is_never_a_landmark` | `verdict=None` |
| `test_landmarks_are_not_learning_examples` | `build_examples` ignore un 👍 sur un `slot="landmark"` |
| `test_landmarks_get_deep_notes_first_without_picks` | `plan_notes(..., deep_count=1, picked=None)`, un `landmark` et un `theme` mieux noté : le `landmark` est `deep`, l'autre `short` |

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/domain`.
- [ ] **Step 3: Implémenter.** Les idées marquantes sont choisies avant les thèmes.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(triage): landmark slot`

### Task 8: branchement dans `TriageStage`

**Files:**
- Modify: `src/auto_biblio/stages/triage.py`, `src/auto_biblio/cli.py`
- Test: `tests/stages/test_stage_triage.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes : `ScoutStore` et `coverage` (tâche 1), `allocate` (tâche 6), `final_selection` (tâche 7).
- Produces : `TriageStage(config, items, signals, feedback, store, scout: ScoutStore, *, …)`.

- [ ] **Step 1: Écrire les tests** : un contenu `breakthrough` sans rapport avec les thèmes, d'impact 5 au repérage, finit en `slot == "landmark"` avec `via == "scout"` ; sans journal de repérage, les candidats sont remplis et `degradations` contient `repérage absent` ; avec 1 verdict sur 4 nouveautés, `repérage : 25 % des nouveautés lues` ; à 95 % et plus, aucun message ; un verdict pour un contenu disparu est ignoré ; une section `discovery` configurée produit un avertissement dans les logs.
- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/stages/test_stage_triage.py`.
- [ ] **Step 3: Implémenter.** `judged` = contenus avec un verdict dans les journaux des autres semaines. Les messages passent par `degradations`, déjà affiché en pied de mail.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(triage): use the scouting journal`

### Task 9: comité à deux listes (`pick_v2`)

**Files:**
- Modify: `src/auto_biblio/domain/picks.py`, `src/auto_biblio/stages/pick.py`, `src/auto_biblio/repo_config/analysis.py`, `tests/fakes.py`
- Rename: `src/auto_biblio/llm/prompts/pick_v1.py` → `pick_v2.py`
- Test: `tests/domain/test_picks.py`, `tests/stages/test_stage_pick.py`, `tests/llm/test_pick_v2.py`

**Interfaces:**
- Produces : `AnalysisConfig.max_landmarks: int = 3` (≥ 0) ; `PickAnswer(landmarks, picks, passed_over)` ;
  `PickRun.landmarks: tuple[PickedItem, ...] = ()` ; `PickRun.item_ids()` rend les idées marquantes
  puis les autres choix ; `PickInput` gagne `landmark: bool`, `impact: int | None`, `evidence: Evidence | None` ;
  `validate_picks(answer, refs, landmark_refs, *, max_picks, max_landmarks, model_id) -> PickAnswer`.

- [ ] **Step 1: Écrire les tests** : `validate_picks` refuse une référence présente dans les deux listes (`p01 is in both lists`), une référence de `landmarks` hors de `landmark_refs` (`p02 is not a landmark`) et plus de 3 entrées par liste ; il accepte deux listes vides. Un ancien journal sans `landmarks` se charge. `item_ids()` rend les deux listes dans l'ordre, ce qui suffit à déclencher les analyses approfondies. Le prompt demande ce qui changerait *if it holds* et ce qui manque pour y croire, et de ne garder qu'une entrée par travail.
- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/domain/test_picks.py tests/stages/test_stage_pick.py tests/llm/test_pick_v2.py`.
- [ ] **Step 3: Implémenter.** Critères de `picks` inchangés. Hors thèmes, la barre plus haute est déjà appliquée par la tâche 7.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(pick): separate landmark ideas from the picks`

### Task 10: mail et digest en ligne

**Files:**
- Modify: `src/auto_biblio/publish/view.py`, `src/auto_biblio/publish/templates/digest.{html,txt}.j2` et le modèle Markdown du site
- Modify: `tests/fixtures/digest/expected.html`
- Test: `tests/publish/test_view.py`, `tests/publish/test_render.py`, `tests/stages/test_stage_digest.py`, `tests/stages/test_stage_site.py`

**Interfaces:**
- Produces : `LANDMARKS_LABEL = "Idées marquantes"`, `PICKS_LABEL = "Pour tes thèmes"`,
  `DigestItem.to_confirm: bool = False`.

- [ ] **Step 1: Écrire les tests** : `build_picks_view` rend les deux sections dans l'ordre, omet une section vide, et rend zéro section si les deux le sont ; `committee.others` exclut les entrées des deux listes ; `build_view` met les `landmark` en première section, sans les répéter par thème, même quand `theme` est `None` ; `evidence="claim_only"` affiche `à confirmer` en HTML, texte et Markdown ; un ancien journal avec `discovery` affiche toujours « Découvertes ».
- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/publish tests/stages/test_stage_digest.py tests/stages/test_stage_site.py`.
- [ ] **Step 3: Implémenter**, puis régénérer `expected.html` et relire son diff.
- [ ] **Step 4: Vérifier**, puis `make check`.
- [ ] **Step 5: Commit** — `feat(digest): landmark ideas section`

### Task 11: rejouer une semaine (`eval replay`)

**Files:**
- Create: `src/auto_biblio/store/snapshot.py`, `src/auto_biblio/domain/replay.py`
- Modify: `src/auto_biblio/cli.py`
- Test: `tests/store/test_snapshot.py`, `tests/domain/test_replay.py`, `tests/test_cli.py`

**Interfaces:**
- Produces :
  - `snapshot_state(source: Path, target: Path, as_of: datetime) -> None` ;
  - `replay_date(week: str, run: TriageRun | None) -> datetime` : `generated_at` du journal, sinon le
    dimanche de la semaine à 12:00 UTC ;
  - `render_report(run: TriageRun, picks: PickRun | None, scout: Mapping[ItemId, ScoutRecord], titles: Mapping[ItemId, str], expected: Sequence[ItemId], timings: Mapping[str, float]) -> str` ;
  - `auto-biblio eval replay --week W --config DIR --out DIR [--expect ID]…`

- [ ] **Step 1: Écrire les tests de la copie** : après `snapshot_state`, `target` ne contient que les contenus vus au plus tard à `as_of`, leurs observations et signaux jusqu'à cette date, les réactions antérieures et les journaux de triage strictement antérieurs ; ni `scout/`, ni `llm_cache/` ne sont copiés de la source ; un `target/scout/` déjà présent est conservé ; l'empreinte de tous les fichiers de `source` est inchangée.
- [ ] **Step 2: Écrire les tests du rapport et de la commande** : le rapport contient la part lue, la répartition des impacts de 0 à 5 et la part de 4 et 5, les tokens par rôle et par modèle, les durées, les candidats avec `via`, note du repérage et note du jury, les deux listes du comité, et une ligne par `--expect` : `arxiv:2612.22573 : candidat (scout)` ou `absent`. La commande écrit `report.md`, n'envoie aucun mail, ne modifie pas `--data-dir`, et sort en 0 même si un attendu est absent. Un `--out` situé dans `state/` est refusé (code 1).
- [ ] **Step 3: Vérifier l'échec** — `uv run pytest --no-cov tests/store/test_snapshot.py tests/domain/test_replay.py tests/test_cli.py`.
- [ ] **Step 4: Implémenter.** La commande copie `--config` vers `OUT/config`, crée `OUT/state`, puis enchaîne `ScoutStage`, `TriageStage` et `PickStage` sur `OUT` avec `clock=lambda: as_of`. Le budget de repérage est multiplié par `window_days`, car la semaine est lue en une fois. Relancer avec le même `--out` réutilise les verdicts.
- [ ] **Step 5: Vérifier**, puis `make check`.
- [ ] **Step 6: Commit** — `feat(eval): replay a past week`

### Task 12: configuration par défaut et mise à niveau

**Files:**
- Modify: `src/auto_biblio/scaffold_templates/{llm.yaml,triage.yaml,analysis.yaml}`, `docs/triage.md`, `docs/knowledge-base.md`, `docs/upgrade-0.7.md`
- Test: `tests/test_scaffold.py`

- [ ] **Step 1: Écrire les tests** : la configuration générée se charge ; `chain("triage")[0]` et `chain("pick")[0]` sont Opus avec `batch_size == 20` ; `weekly_budget.tokens == 900_000` ; `candidates == 80` ; `discovery` absent.
- [ ] **Step 2: Vérifier l'échec** — `uv run pytest --no-cov tests/test_scaffold.py`.
- [ ] **Step 3: Implémenter et documenter**, dont ce point de mise à niveau : garder `candidates: 50` avec les nouvelles places par défaut est refusé au chargement.
- [ ] **Step 4: Vérifier** — `make check`.
- [ ] **Step 5: Commit, puis ouvrir la PR 2** — `feat: scouting configuration and upgrade notes`

---

## PR 3 — `auto-biblio-data` : répétition

### Task 13: workflow manuel et répétition

**Files:**
- Create: `.github/workflows/scout-replay.yml`, `replay/config/` (copie de `config/` avec les valeurs de la tâche 12)

- [ ] **Step 1: Écrire le workflow** : `workflow_dispatch` avec `week` (obligatoire) et `expect` ; `permissions: contents: read` ; 120 min ; groupe de concurrence propre ; `auto-biblio` épinglé au commit de tête de la PR 2 ; Claude Code 2.1.354 ; jeton Claude et clé Gemini donnés à la seule étape `Replay`, valeurs passées par `env` et non interpolées dans le script ; artefact : `report.md` et `state/scout/`.
- [ ] **Step 2: Vérifier localement** — `auto-biblio validate-config --data-dir replay` avec la version épinglée ; attendu : `Configuration valid`.
- [ ] **Step 3: Ouvrir la PR 3.** Un workflow manuel n'est lançable qu'une fois présent sur `main` : attendre sa fusion par le lecteur.
- [ ] **Step 4: Demander l'accord du lecteur**, puis lancer W51 avec `arxiv:2612.22573`. Il relève la part d'abonnement utilisée avant et après.
- [ ] **Step 5: Comparer aux seuils de la section 8 de la spec.** Si la consommation convient, lancer W46 avec `url:8c9ba4b267174e41` (W47 s'il est absent). Sinon, s'arrêter et présenter le choix de l'API.
- [ ] **Step 6: Ajuster les consignes si besoin**, dans la PR 2, au plus deux fois avant d'en reparler avec le lecteur.

## PR 4 — `auto-biblio-data` : mise en service

### Task 14: configuration, workflows et épingle

**Files:**
- Modify: `config/{llm,triage,analysis}.yaml`, `.github/workflows/{daily,weekly,site,wiki-check}.yml`
- Delete: `replay/config/` ; `scout-replay.yml` utilise désormais `config/`

- [ ] **Step 1: Attendre** la fusion des PR 1 et 2 et l'accord du lecteur sur le rapport de répétition.
- [ ] **Step 2: Reporter** les valeurs validées et les étapes des modèles, en gardant les réglages propres au dépôt ; épingler les cinq workflows (`scout-replay.yml` compris) au commit de fusion de la PR 2.
- [ ] **Step 3: Vérifier** — `auto-biblio validate-config`, `auto-biblio wiki check` et `auto-biblio site build --out <dossier temporaire>` avec la version épinglée : les anciens digests s'affichent toujours.
- [ ] **Step 4: Ouvrir la PR 4**, en rappelant que l'annuler suffit à revenir en arrière.
- [ ] **Step 5: Après la fusion**, contrôler le premier repérage quotidien, puis le premier digest du dimanche.
