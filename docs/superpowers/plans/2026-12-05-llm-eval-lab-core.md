# LLM Eval Lab — Plan 1 : cœur du benchmark

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Comparer des candidats (modèle + paramètres + prompt) sur la VT d'une tâche, avec
qualité (évaluateurs déterministes + LLM juge par critère), tokens, coût et latence, et produire
un rapport comparatif avec incertitude.

**Architecture:** Domaine pur (`eval_lab.domain`) : modèles de tâche, candidat, enregistrements de
run, statistiques, comparaison. Aux bords : chargement depuis le disque (`loading`), exécution
via pydantic-ai / pydantic-evals (`execution`), stockage JSON (`store`), rendu (`reporting`), CLI
typer mince. Les tâches sont des modules Python sous `evals/tasks/<tâche>/task.py`, leurs cas en
YAML pydantic-evals ; les candidats en YAML sous `evals/candidates/`.

**Tech Stack:** Python 3.12, uv, pydantic 2, pydantic-settings, pydantic-ai-slim
(`[anthropic,google,openai]`), pydantic-evals, genai-prices (via `ModelResponse.cost()`), scipy
(bootstrap), scikit-learn (kappa), rich, typer, pytest, ruff, pyright strict, zensical.

**Spec:** `docs/superpowers/specs/2026-12-04-llm-eval-lab-design.md` (§1–§7.4, §7.6 ; étapes 1, 2,
3 et 6 du §9). Hors de ce plan : harnais de skills et OTel/Langfuse (plan 2), fouille de
conversations (plan 3).

## Global Constraints

- Repo **privé** `ocoudray/llm-eval-lab`, paquet `eval_lab`, commande CLI `eval-lab`, généré depuis
  le template Copier `gh:ocoudray/template` (mêmes réglages qu'auto-biblio : ruff `ALL`,
  line-length 100, pyright strict, couverture de branches ≥ 90 %, docs zensical).
- `CLAUDE.md` du template s'applique : domaine pur sans I/O, Pydantic à chaque frontière, modèles
  `frozen`, `Settings` seule source de configuration, `Protocol` pour les abstractions, exceptions
  dédiées, `logging` jamais `print`, docstrings Google, un module de test par module source.
- Aucune requête réseau vers un modèle dans les tests : `pydantic_ai.models.ALLOW_MODEL_REQUESTS =
  False` dans `tests/conftest.py`, modèles de test `TestModel` / `FunctionModel`.
- `make check` vert à la fin de chaque tâche.
- Les données (`runs/`, `data/`) sont ignorées par git.
- Le juge rend **pass/fail par critère + justification** ; son coût est compté à part de celui
  des candidats. C'est le `LLMJudge` **standard** de pydantic-evals (prompt, `GradingOutput`),
  enveloppé pour mesurer son usage — jamais un prompt de juge réécrit.
- **Monitoring systématique et natif de chaque requête** (candidats **et** juge) : tokens
  `input`, `cache_read`, `cache_write`, `output`, durée de la requête et coût, lus dans les
  champs natifs de pydantic-ai (`ModelResponse.usage: RequestUsage`, `ModelResponse.duration`,
  `ModelResponse.cost()`). Aucun comptage ni chronométrage maison.
- `compare` refuse des runs sur des versions de VT différentes.
- Modèle local (`pricing: local`) : coût 0, jamais de faux prix ; modèle API dont le prix est
  introuvable : coût `None`, affiché `n/a`.

## Review Focus

1. **Prix introuvable** (modèle API absent de genai-prices) → le run se termine, coût `None`
   affiché `n/a`, jamais d'exception. Test dans la tâche 3.
2. **Un appel candidat qui échoue** (erreur API, sortie invalide) sur un cas → le run continue, le
   cas est enregistré comme échec avec son message et compte comme qualité 0. Test dans la
   tâche 5.
3. **Runs sur des VT différentes** passés à `compare` → `DatasetMismatchError` qui nomme les deux
   hashes. Test dans la tâche 7.
4. **Gabarit de prompt sans `${input}`** → erreur de validation au chargement du candidat, avec
   le nom du fichier. Test dans la tâche 1.
5. **Juge qui renvoie une sortie invalide** → échec d'évaluateur enregistré pour ce critère, le
   cas reste noté sur les autres assertions, le nombre d'échecs d'évaluateur apparaît dans le
   rapport. Test dans la tâche 4.

---

### Task 0 : Création du repo et squelette

**Files:**
- Create: le repo entier via Copier ; `docs/superpowers/specs/2026-12-04-llm-eval-lab-design.md`
  et ce plan copiés depuis auto-biblio.
- Modify: `pyproject.toml` (dépendances), `.gitignore` (`runs/`, `data/`), `tests/conftest.py`.

**Interfaces:**
- Produces: paquet `eval_lab` installable, `eval_lab.config.Settings`, `eval_lab.log.configure_logging`
  (fournis par le template).

- [ ] **Step 1: Créer le repo GitHub** (avec l'accord explicite de l'utilisateur)
  `gh api user/repos -f name=llm-eval-lab -F private=true`, puis l'attacher à la session
  (`add_repo` owner `ocoudray`, repo `llm-eval-lab`, access `push`). Le template
  `ocoudray/template` doit aussi être attaché en lecture (`add_repo` access `read`) : il n'est pas
  joignable depuis une session limitée à auto-biblio.
- [ ] **Step 2: Générer** `uvx copier copy gh:ocoudray/template llm-eval-lab` avec
  project_name « LLM Eval Lab », package_name `eval_lab`, repo_name `llm-eval-lab`,
  python_version `3.12`, description « Model- and prompt-agnostic LLM evaluation and benchmarking
  lab », features `[]`.
- [ ] **Step 3: Dépendances**
  `uv add pydantic-ai-slim[anthropic,google,openai] pydantic-evals scipy scikit-learn rich typer pyyaml`
  et `uv add --group dev scipy-stubs` si pyright strict l'exige (sinon stub local dans `typings/`
  comme auto-biblio).
- [ ] **Step 4: conftest** — `tests/conftest.py` met `models.ALLOW_MODEL_REQUESTS = False`.
- [ ] **Step 5: Vérifier** `make install && make check` → tout vert.
- [ ] **Step 6: Commit et push** sur `main` (repo vide, premier commit) :
  `chore: scaffold from template, add design and plan`.

### Task 1 : Modèles de domaine — tâche et candidat

**Files:**
- Create: `src/eval_lab/domain/__init__.py`, `src/eval_lab/domain/task.py`,
  `src/eval_lab/domain/candidate.py`, `src/eval_lab/domain/errors.py`
- Test: `tests/domain/test_task.py`, `tests/domain/test_candidate.py`

**Interfaces:**
- Produces:
  - `errors.EvalLabError(Exception)` ; sous-classes ajoutées par les tâches suivantes.
  - `task.Criterion(BaseModel, frozen)` : `name: str` (slug `[a-z0-9_]+`), `description: str`.
  - `task.TaskDefinition[InputT, OutputT]` (`@dataclass(frozen=True)` — porte des types et des
    évaluateurs, pas des données) : `name: str`, `description: str`, `input_type: type[InputT]`,
    `output_type: type[OutputT]`, `criteria: tuple[Criterion, ...] = ()`,
    `evaluators: tuple[Evaluator[InputT, OutputT, Any], ...] = ()` (déterministes, pydantic-evals).
    Invariant : noms de critères uniques (sinon `ValueError` au `__post_init__`).
  - `candidate.Pricing = Literal["api", "local"]`
  - `candidate.CandidateSpec(BaseModel, frozen, extra="forbid")` : `name: str`, `model: str`
    (chaîne de modèle pydantic-ai, ex. `anthropic:claude-haiku-5-5`, `ollama:qwen3:8b`),
    `model_settings: dict[str, float | int | bool | str] = {}`, `system_prompt: str | None = None`,
    `prompt_template: str = "${input}"`, `pricing: Pricing = "api"`.
    Validateur : `prompt_template` contient `${input}`. Méthodes :
    `render_prompt(rendered_input: str) -> str` (`string.Template.safe_substitute`) et propriété
    `config_hash: str` (sha256 des champs hors `name`, JSON trié, 12 premiers caractères).

- [ ] **Step 1: Tests qui échouent**
  - `test_render_prompt_substitutes_input` : template `"Q: ${input}"`, `render_prompt("x") == "Q: x"`.
  - `test_template_without_input_is_rejected` : `pytest.raises(ValidationError, match=r"\$\{input\}")`.
  - `test_config_hash_ignores_name_but_not_settings` : deux specs ne différant que par `name` →
    même hash ; `model_settings={"temperature": 0.0}` vs `0.7` → hashs différents.
  - `test_extra_fields_rejected`.
  - `test_duplicate_criteria_rejected` (task) : deux `Criterion(name="clarity", …)` → `ValueError`.
- [ ] **Step 2:** `uv run pytest tests/domain -v` → FAIL (modules absents).
- [ ] **Step 3:** Implémenter les signatures ci-dessus.
- [ ] **Step 4:** `uv run pytest tests/domain -v` → PASS ; `make check` → vert.
- [ ] **Step 5: Commit** `feat(domain): task definition and candidate spec`.

### Task 2 : Chargement depuis le disque + tâche d'exemple

**Files:**
- Create: `src/eval_lab/loading/__init__.py`, `src/eval_lab/loading/tasks.py`,
  `src/eval_lab/loading/candidates.py`, `evals/tasks/capitals/task.py`,
  `evals/tasks/capitals/dataset.yaml`, `evals/candidates/haiku.yaml`,
  `evals/candidates/qwen-local.yaml`
- Modify: `src/eval_lab/config.py` (ajout `evals_dir: Path = Path("evals")`)
- Test: `tests/loading/test_tasks.py`, `tests/loading/test_candidates.py`, fixtures sous
  `tests/fixtures/evals/`

**Interfaces:**
- Consumes: `TaskDefinition`, `CandidateSpec`.
- Produces:
  - `loading.tasks.LoadedTask[InputT, OutputT]` (dataclass frozen) : `definition: TaskDefinition`,
    `dataset: Dataset[InputT, OutputT, Any]`, `dataset_hash: str` (sha256 des octets de
    `dataset.yaml`, 12 caractères), `directory: Path`.
  - `loading.tasks.load_task(directory: Path) -> LoadedTask[Any, Any]` : importe
    `directory/task.py` via `importlib.util.spec_from_file_location`, lit l'attribut `TASK`
    (doit être un `TaskDefinition`, sinon `TaskLoadError`), charge
    `Dataset[...].from_file(directory / "dataset.yaml")`.
  - `loading.candidates.load_candidate(path: Path) -> CandidateSpec` (YAML → `model_validate`) ;
    une `ValidationError` est re-levée en `CandidateLoadError` dont le message contient le chemin.
  - `errors.TaskLoadError`, `errors.CandidateLoadError` (sous `EvalLabError`).
- Tâche d'exemple `capitals` : entrée `str` (nom de pays), sortie `str` ; évaluateur
  `EqualsExpected()` après normalisation (évaluateur maison `NormalizedEquals` défini dans le
  `task.py` : casse et espaces ignorés) ; un critère `concise` (« La réponse ne contient que le
  nom de la capitale. »). 5 cas.

- [ ] **Step 1: Tests qui échouent**
  - `test_load_task_reads_definition_and_dataset` : fixture minimale → `definition.name ==
    "fixture"`, `len(dataset.cases) == 2`, `dataset_hash` de 12 caractères hexadécimaux.
  - `test_dataset_hash_changes_with_content` (copie dans `tmp_path`, modifie un cas).
  - `test_task_module_without_TASK_raises` → `TaskLoadError` contenant le chemin.
  - `test_load_candidate_ok` ; `test_load_candidate_invalid_mentions_path` (template sans
    `${input}`) → `CandidateLoadError` avec le nom du fichier (Review Focus 4).
  - `test_example_task_loads` : `load_task(Path("evals/tasks/capitals"))` réussit (garde la tâche
    d'exemple valide).
- [ ] **Step 2:** `uv run pytest tests/loading -v` → FAIL.
- [ ] **Step 3:** Implémenter ; ajouter `evals` à `include` de pyright.
- [ ] **Step 4:** `uv run pytest tests/loading -v` → PASS ; `make check` → vert.
- [ ] **Step 5: Commit** `feat(loading): load tasks, datasets and candidates from disk`.

### Task 3 : Exécution d'un candidat — fonction de tâche et comptage tokens/coût

**Files:**
- Create: `src/eval_lab/domain/usage.py`, `src/eval_lab/execution/__init__.py`,
  `src/eval_lab/execution/metering.py`, `src/eval_lab/execution/candidate_task.py`
- Test: `tests/domain/test_usage.py`, `tests/execution/test_metering.py`,
  `tests/execution/test_candidate_task.py`

**Interfaces:**
- Consumes: `CandidateSpec`, `TaskDefinition`.
- Produces:
  - `domain.usage.RequestRecord(BaseModel, frozen)` : une requête modèle —
    `model: str`, `input_tokens: int`, `cache_read_tokens: int`, `cache_write_tokens: int`,
    `output_tokens: int`, `duration_s: float | None`, `cost_usd: float | None`.
  - `domain.usage.UsageTotals(BaseModel, frozen)` : `requests: int = 0`, `input_tokens: int = 0`,
    `cache_read_tokens: int = 0`, `cache_write_tokens: int = 0`, `output_tokens: int = 0`,
    `model_time_s: float = 0.0`, `cost_usd: float | None = 0.0` ; `__add__` (coût `None`
    absorbant : `None + x = None`) ; `from_requests(records: Iterable[RequestRecord]) -> UsageTotals`.
  - `execution.metering.requests_from_messages(messages: Sequence[ModelMessage], pricing: Pricing) -> tuple[RequestRecord, ...]` :
    une entrée par `ModelResponse`, champs copiés de `response.usage` (`input_tokens`,
    `cache_read_tokens`, `cache_write_tokens`, `output_tokens`), `duration_s =
    response.duration.total_seconds()` si présent sinon `None`, `cost_usd = response_cost(...)`,
    `model = response.model_name`. Fichier `src/eval_lab/execution/metering.py`, partagé avec le
    juge (tâche 4).
  - `execution.candidate_task.ModelFactory = Callable[[CandidateSpec], Model | str]` ; défaut
    `default_model_factory(spec) -> str` qui renvoie `spec.model`. Les tests injectent un
    `TestModel` / `FunctionModel`.
  - `execution.candidate_task.response_cost(response: ModelResponse, pricing: Pricing) -> float | None` :
    `local` → `0.0` ; `api` → `float(response.cost().total_price)`, et `LookupError` → `None` avec
    un `logger.warning` nommant le modèle (Review Focus 1).
  - `execution.candidate_task.build_candidate_task(spec: CandidateSpec, task: TaskDefinition[I, O], model_factory: ModelFactory = default_model_factory) -> Callable[[I], Awaitable[O]]` :
    construit un `Agent(model, output_type=task.output_type, instructions=spec.system_prompt, model_settings=spec.model_settings)`.
    Chaque appel rend l'entrée (`str` telle quelle, `BaseModel` → `model_dump_json()`), applique
    `spec.render_prompt`, lance `agent.run` dans `capture_run_messages()` (pour mesurer aussi
    les requêtes d'un appel qui échoue), puis : `set_eval_attribute("requests", [r.model_dump() for r in records])`
    et `increment_eval_metric` pour chaque champ de `UsageTotals.from_requests(records)` ; si un
    coût est `None`, `set_eval_attribute("cost_unknown", True)` au lieu d'incrémenter `cost_usd`.

- [ ] **Step 1: Tests qui échouent**
  - `test_usage_totals_add_and_none_cost_absorbs`.
  - `test_candidate_task_returns_model_output` : `TestModel(custom_output_text="Paris")`, sortie
    `"Paris"`.
  - `test_candidate_task_records_token_metrics` : exécuté via un `Dataset` d'un cas →
    `report.cases[0].metrics["input_tokens"] > 0`, `"requests" == 1`, et l'attribut `requests`
    contient une entrée avec `duration_s` non `None`.
  - `test_requests_from_messages_copies_native_fields` : `ModelResponse` construite avec
    `usage=RequestUsage(input_tokens=100, cache_read_tokens=40, cache_write_tokens=10, output_tokens=20)`
    et `duration=timedelta(milliseconds=1500)` → `RequestRecord` aux mêmes valeurs,
    `duration_s == 1.5` ; `duration=None` → `duration_s is None`.
  - `test_multi_request_run_has_one_record_per_response` : `FunctionModel` qui appelle un outil
    puis répond → 2 `RequestRecord`, `UsageTotals.requests == 2`.
  - `test_prompt_template_applied` : `FunctionModel` qui capture le prompt reçu → contient
    `"Q: France"` pour template `"Q: ${input}"`.
  - `test_local_pricing_costs_zero` ; `test_unknown_api_price_gives_none` (réponse avec
    `model_name="unknown-model-xyz"`, `provider_name="openai"`) → `None` (Review Focus 1).
- [ ] **Step 2:** `uv run pytest tests/execution tests/domain/test_usage.py -v` → FAIL.
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** Tests → PASS ; `make check` → vert.
- [ ] **Step 5: Commit** `feat(execution): run a candidate on a case and meter tokens and cost`.

### Task 4 : Juge par critère

**Files:**
- Create: `src/eval_lab/execution/judge.py`
- Modify: `src/eval_lab/config.py` (ajout `judge_model: str = "anthropic:claude-sonnet-5-5"`)
- Test: `tests/execution/test_judge.py`

**Interfaces:**
- Consumes: `Criterion`, `UsageTotals`, `response_cost`, `ModelFactory`.
- Produces:
  - `judge.JudgeMeter` : accumulateur mutable (pas un modèle de données — un compteur partagé)
    avec `add(records: Iterable[RequestRecord]) -> None`, propriétés `requests: tuple[RequestRecord, ...]`
    et `total: UsageTotals`. Un seul par run, pour séparer l'usage du juge de celui des candidats.
  - `judge.CriterionJudge(Evaluator[Any, Any, Any])` (dataclass) : `criterion: Criterion`,
    `inner: LLMJudge`, `meter: JudgeMeter`. **Enveloppe le `LLMJudge` standard** :
    `inner = LLMJudge(rubric=criterion.description, model=judge_model, include_input=True,
    include_expected_output=True, score=False, assertion=OutputConfig(evaluation_name=f"judge:{criterion.name}", include_reason=True))`.
    `evaluate(ctx)` appelle `await self.inner.evaluate(ctx)` dans `capture_run_messages()`, passe
    les messages capturés à `requests_from_messages(..., pricing="api")` puis à `meter.add`, et
    renvoie tel quel le résultat de `inner`. Le prompt et le format de sortie (`GradingOutput` :
    `reason`, `pass`) sont ceux de pydantic-evals ; rien n'est réécrit.
  - `judge.build_judges(task: TaskDefinition, judge_model: Model | str, meter: JudgeMeter) -> list[CriterionJudge]`
    (un par critère).
  - Une sortie de juge invalide lève dans `evaluate` ; pydantic-evals l'enregistre dans
    `evaluator_failures` du cas, sans arrêter le run (Review Focus 5).

- [ ] **Step 1: Tests qui échouent**
  - `test_judge_pass_and_reason` : `TestModel(custom_output_args={"reason": "ok", "pass": True, "score": 1.0})`
    → assertion `judge:concise` vraie, raison `"ok"`.
  - `test_judge_result_identical_to_plain_llmjudge` : même `TestModel`, même contexte → le
    résultat de `CriterionJudge` égale celui d'un `LLMJudge` nu configuré pareil (garantit qu'on
    reste sur l'implémentation standard).
  - `test_judge_usage_goes_to_meter_not_case_metrics` : après évaluation, `meter.total.requests
    == 1`, `meter.requests[0]` porte tokens et `duration_s`, et la métrique `requests` du cas ne
    compte que l'appel du candidat.
  - `test_invalid_judge_output_is_an_evaluator_failure` : `FunctionModel` renvoyant du texte non
    conforme → `len(case.evaluator_failures) == 1`, les autres assertions présentes.
  - `test_one_judge_per_criterion`.
- [ ] **Step 2:** `uv run pytest tests/execution/test_judge.py -v` → FAIL.
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** Tests → PASS ; `make check` → vert.
- [ ] **Step 5: Commit** `feat(execution): pass/fail LLM judge per criterion with separate cost`.

### Task 5 : Runner, enregistrement et stockage des runs

**Files:**
- Create: `src/eval_lab/domain/records.py`, `src/eval_lab/execution/runner.py`,
  `src/eval_lab/store/__init__.py`, `src/eval_lab/store/runs.py`
- Modify: `src/eval_lab/config.py` (ajout `runs_dir: Path = Path("runs")`)
- Test: `tests/domain/test_records.py`, `tests/execution/test_runner.py`, `tests/store/test_runs.py`

**Interfaces:**
- Consumes: `LoadedTask`, `CandidateSpec`, `build_candidate_task`, `build_judges`, `JudgeMeter`,
  `UsageTotals`.
- Produces:
  - `records.CaseRecord(BaseModel, frozen)` : `case: str` (nom source, sans suffixe de
    répétition), `repeat_index: int`, `succeeded: bool`, `error: str | None`,
    `assertions: dict[str, bool]`, `evaluator_failures: int`, `requests: tuple[RequestRecord, ...]`,
    `usage: UsageTotals` (= `UsageTotals.from_requests(requests)`), `duration_s: float` (durée
    totale du cas, `task_duration` de pydantic-evals) ; propriété `quality: float` = part d'assertions vraies (0.0 si
    `succeeded` est faux ou s'il n'y a aucune assertion et que le cas a échoué ; 1.0 s'il n'y a
    aucune assertion et que le cas a réussi).
  - `records.RunRecord(BaseModel, frozen)` : `run_id: str` (`<tâche>-<candidat>-<horodatage UTC compact>`),
    `task: str`, `dataset_hash: str`, `candidate: CandidateSpec`, `candidate_hash: str`,
    `judge_model: str | None`, `repeat: int`, `started_at: datetime`, `cases: tuple[CaseRecord, ...]`,
    `judge_requests: tuple[RequestRecord, ...]`, `judge_usage: UsageTotals`.
  - `runner.run_benchmark(task: LoadedTask, candidate: CandidateSpec, *, repeat: int, judge_model: str | None, model_factory: ModelFactory = default_model_factory, judge_model_factory: Callable[[str], Model | str] = lambda m: m, clock: Callable[[], datetime]) -> RunRecord` :
    ajoute au dataset les évaluateurs de `task.definition.evaluators` et les juges (si
    `judge_model` et des critères), lance `dataset.evaluate(..., repeat=repeat, progress=False)`,
    convertit `report.cases` **et** `report.failures` (échecs du candidat → `succeeded=False`,
    `error=error_message`, Review Focus 2) en `CaseRecord`.
  - `store.runs.RunStore(root: Path)` : `save(run: RunRecord) -> Path` (`root/<run_id>.json`),
    `load(run_id: str) -> RunRecord`, `list_ids(task: str | None = None) -> list[str]` ;
    `RunNotFoundError` si absent.

- [ ] **Step 1: Tests qui échouent**
  - `test_case_quality` (2 assertions sur 3 → 2/3 ; échec → 0.0).
  - `test_run_benchmark_records_cases_and_hash` : tâche fixture 2 cas, `repeat=2` → 4
    `CaseRecord`, `dataset_hash` égal à celui du `LoadedTask`, `repeat_index` ∈ {1, 2}.
  - `test_failing_candidate_case_is_recorded_not_raised` : `FunctionModel` qui lève sur une
    entrée → run complet, ce cas `succeeded=False`, `quality == 0.0`, `error` non vide.
  - `test_no_judge_without_judge_model`.
  - `test_judge_usage_separated` : `judge_usage.requests == nb cas × nb critères`.
  - `test_failed_case_still_records_its_requests` : le candidat fait une requête puis lève →
    `CaseRecord.requests` contient cette requête (tokens dépensés pour rien = coût réel).
  - `test_store_roundtrip` et `test_load_missing_run_raises`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implémenter.
- [ ] **Step 4:** Tests → PASS ; `make check` → vert.
- [ ] **Step 5: Commit** `feat: run a benchmark and persist run records`.

### Task 6 : Statistiques

**Files:**
- Create: `src/eval_lab/domain/stats.py`
- Test: `tests/domain/test_stats.py`

**Interfaces:**
- Produces:
  - `stats.Interval(BaseModel, frozen)` : `mean: float`, `low: float`, `high: float`.
  - `stats.mean_ci(values: Sequence[float], *, confidence: float = 0.95, seed: int = 0) -> Interval` :
    `scipy.stats.bootstrap` (méthode `percentile`, 2000 rééchantillonnages) ; 1 seule valeur ou
    valeurs identiques → intervalle dégénéré `low == high == mean` (pas d'appel à scipy) ;
    séquence vide → `ValueError`.
  - `stats.paired_difference(a: Mapping[str, float], b: Mapping[str, float], *, seed: int = 0) -> Interval` :
    différences `a[k] - b[k]` sur les clés communes, puis `mean_ci` ; clés différentes → `ValueError`
    nommant les clés manquantes.
  - `stats.pareto_front(points: Mapping[str, tuple[float, float]]) -> frozenset[str]` :
    points `(qualité, coût)`, maximiser la qualité et minimiser le coût ; un point est dominé
    si un autre est ≥ en qualité et ≤ en coût, avec au moins une inégalité stricte.
- Pas de dépendance au reste du domaine : fonctions pures.

- [ ] **Step 1: Tests qui échouent**
  - `test_mean_ci_contains_mean_and_is_ordered` ; `test_mean_ci_constant_values_degenerate` ;
    `test_mean_ci_empty_raises` ; `test_mean_ci_deterministic_with_seed`.
  - `test_paired_difference_sign` (a toujours meilleur de 0.2 → `mean == pytest.approx(0.2)`) ;
    `test_paired_difference_mismatched_keys_raises`.
  - `test_pareto_front` : `{"a": (0.9, 1.0), "b": (0.8, 0.1), "c": (0.7, 0.5)}` → `{"a", "b"}`.
- [ ] **Step 2:** → FAIL. **Step 3:** implémenter. **Step 4:** → PASS, `make check` vert.
- [ ] **Step 5: Commit** `feat(domain): bootstrap intervals, paired differences, Pareto front`.

### Task 7 : Comparaison et rapports

**Files:**
- Create: `src/eval_lab/domain/comparison.py`, `src/eval_lab/reporting/__init__.py`,
  `src/eval_lab/reporting/console.py`, `src/eval_lab/reporting/markdown.py`
- Test: `tests/domain/test_comparison.py`, `tests/reporting/test_console.py`,
  `tests/reporting/test_markdown.py`

**Interfaces:**
- Consumes: `RunRecord`, `CaseRecord`, `UsageTotals`, `stats.*`.
- Produces:
  - `comparison.DatasetMismatchError(EvalLabError)` : message contenant chaque `dataset_hash`
    distinct et les runs concernés (Review Focus 3).
  - `comparison.CandidateSummary(BaseModel, frozen)` : `candidate: str`, `run_id: str`,
    `quality: Interval` (sur la qualité moyenne **par cas**, répétitions moyennées),
    `pass_rates: dict[str, float]` (par assertion), `failed_cases: int`,
    `evaluator_failures: int`, `usage: UsageTotals` (somme), `usage_per_case: UsageTotals`
    (moyenne), `cost_per_case_usd: float | None`, `case_latency_p50_s: float`,
    `case_latency_p95_s: float`, `request_latency_p50_s: float | None`,
    `request_latency_p95_s: float | None` (sur toutes les `RequestRecord` à durée connue ;
    `None` si aucune), `requests_without_duration: int`, `on_pareto_front: bool`.
  - `comparison.Comparison(BaseModel, frozen)` : `task: str`, `dataset_hash: str`,
    `summaries: tuple[CandidateSummary, ...]` (triées par qualité moyenne décroissante),
    `paired_vs_best: dict[str, Interval]` (différence de qualité de chaque candidat vs le
    premier), `config_differences: dict[str, dict[str, str]]` (champ de `CandidateSpec` → valeur
    par candidat, seulement les champs qui diffèrent), `judge_usage: UsageTotals`,
    `judge_validated: bool | None` (rempli par la tâche 8 ; `None` = non vérifié).
  - `comparison.compare_runs(runs: Sequence[RunRecord], *, judge_validated: bool | None = None) -> Comparison`
    (≥ 1 run ; Pareto sur `(qualité moyenne, coût par cas)`, en excluant du front les candidats à
    coût `None`).
  - `reporting.console.render_comparison(comparison: Comparison, console: rich.console.Console) -> None` :
    tableau qualité (qualité [IC], Δ vs meilleur [IC], échecs, ★ si sur le front) et tableau
    **consommation** par candidat **et une ligne pour le juge** : requêtes, tokens input /
    cache read / cache write / output (total et par cas), coût total et par cas (`n/a` si
    inconnu), latence des requêtes p50/p95, latence des cas p50/p95 ; tableau des différences
    de configuration ; avertissement si `judge_validated` n'est pas `True`.
  - `reporting.markdown.comparison_to_markdown(comparison: Comparison) -> str` : mêmes contenus.

- [ ] **Step 1: Tests qui échouent** (runs construits avec des builders dans `tests/builders.py`)
  - `test_compare_refuses_different_datasets` → `DatasetMismatchError`, message contenant les 2 hashes.
  - `test_summaries_sorted_by_quality` ; `test_pareto_flag` ; `test_unknown_cost_not_on_front_and_shown_na`.
  - `test_config_differences_only_lists_differing_fields` (seul `model` diffère → une entrée).
  - `test_repeats_are_averaged_per_case_before_ci`.
  - `test_usage_columns_include_cache_and_request_latency` : runs avec `cache_read_tokens` et
    `cache_write_tokens` non nuls et durées de requêtes connues → résumé et rendu console
    contiennent ces quatre compteurs et les p50/p95 de requêtes ; une requête sans durée est
    comptée dans `requests_without_duration`, pas dans les percentiles.
  - `test_console_warns_when_judge_not_validated` (capture `Console(record=True)`, texte contient
    l'avertissement) ; `test_markdown_contains_table_rows_for_each_candidate`.
- [ ] **Step 2:** → FAIL. **Step 3:** implémenter. **Step 4:** → PASS, `make check` vert.
- [ ] **Step 5: Commit** `feat: compare runs with uncertainty and render reports`.

### Task 8 : Vérification du juge (accord juge/humain)

**Files:**
- Create: `src/eval_lab/domain/agreement.py`, `src/eval_lab/execution/judge_check.py`,
  `src/eval_lab/store/judge_checks.py`, `evals/tasks/capitals/judge_labels.yaml`
- Test: `tests/domain/test_agreement.py`, `tests/execution/test_judge_check.py`,
  `tests/store/test_judge_checks.py`

**Interfaces:**
- Consumes: `CriterionJudge`, `build_judges`, `LoadedTask`, `JudgeMeter`.
- Produces:
  - Fichier `judge_labels.yaml` d'une tâche : liste de `HumanLabel(BaseModel, frozen)` :
    `case: str`, `output: str` (JSON si sortie structurée), `criterion: str`, `passed: bool`.
  - `agreement.Agreement(BaseModel, frozen)` : `n: int`, `accuracy: float`, `kappa: float | None`
    (`None` si une seule classe présente des deux côtés — kappa indéfini).
  - `agreement.compute_agreement(human: Sequence[bool], judge: Sequence[bool]) -> Agreement`
    (`sklearn.metrics.cohen_kappa_score`) ; longueurs différentes ou vide → `ValueError`.
  - `agreement.KAPPA_THRESHOLD = 0.6` ; `Agreement.validated: bool` = `kappa is not None and kappa >= 0.6`.
  - `judge_check.check_judge(task: LoadedTask, labels: Sequence[HumanLabel], judge_model: str, judge_model_factory: Callable[[str], Model | str]) -> JudgeCheckResult`
    (`judge_model`, `dataset_hash`, `agreement`, `per_criterion: dict[str, Agreement]`,
    `judge_usage`) ; un label dont le critère est inconnu → `ValueError`.
  - `store.judge_checks.JudgeCheckStore(root: Path)` : `save(task: str, result) -> Path`,
    `latest(task: str, judge_model: str) -> JudgeCheckResult | None`. `compare` (tâche 9) en
    déduit `judge_validated`.

- [ ] **Step 1: Tests qui échouent**
  - `test_perfect_agreement` (kappa 1.0, validated) ; `test_single_class_kappa_none_not_validated` ;
    `test_length_mismatch_raises`.
  - `test_check_judge_scores_each_label` (`FunctionModel` juge qui répond `passed` selon un
    dictionnaire) → `agreement.n == len(labels)`.
  - `test_unknown_criterion_raises` ; `test_store_latest_roundtrip` ; `test_latest_none_when_absent`.
- [ ] **Step 2:** → FAIL. **Step 3:** implémenter. **Step 4:** → PASS, `make check` vert.
- [ ] **Step 5: Commit** `feat: measure judge/human agreement before trusting the judge`.

### Task 9 : CLI, assemblage, exemple et documentation

**Files:**
- Create: `src/eval_lab/cli.py`, `src/eval_lab/wiring.py`, `examples/compare_candidates.py`,
  `docs/getting-started.md`, `docs/concepts.md`
- Modify: `pyproject.toml` (`[project.scripts] eval-lab = "eval_lab.cli:main"`), `docs/index.md`,
  `README.md`, `.env.example` (clés API, `EVAL_LAB_JUDGE_MODEL`)
- Test: `tests/test_cli.py`, `tests/test_wiring.py`, `tests/test_examples.py` (existant via template)

**Interfaces:**
- Consumes: tout ce qui précède.
- Produces (commandes typer ; chacune ne fait que parser, appeler, afficher) :
  - `eval-lab run <tâche> --candidate <nom>... [--repeat 1] [--no-judge]` : charge
    `evals/tasks/<tâche>` et `evals/candidates/<nom>.yaml`, lance un run par candidat, les
    sauvegarde, puis affiche la comparaison de ces runs.
  - `eval-lab compare <run-id>...` : charge, compare (avec `judge_validated` depuis
    `JudgeCheckStore`), affiche ; `--markdown <fichier>` écrit aussi le Markdown.
  - `eval-lab judge-check <tâche>` : lit `judge_labels.yaml`, affiche accord global et par
    critère, sauvegarde le résultat.
  - `eval-lab runs [--task <tâche>]` : liste les run ids.
  - `EvalLabError` → message d'erreur sur stderr, code de sortie 1 (pas de trace).
  - `wiring.App` (dataclass) : `settings`, `run_store`, `judge_check_store`, `model_factory`,
    `judge_model_factory`, `clock` — construit par `wiring.build_app(settings: Settings) -> App` ;
    les tests CLI injectent un `App` avec des modèles de test.
  - `examples/compare_candidates.py` : utilise `TestModel` pour deux candidats sur la tâche
    `capitals` et affiche la comparaison, sans réseau (exécuté par `tests/test_examples.py`).

- [ ] **Step 1: Tests qui échouent** (`typer.testing.CliRunner`, `App` injecté)
  - `test_run_saves_runs_and_prints_comparison` (2 candidats → 2 fichiers dans `runs_dir`, sortie
    contenant les deux noms).
  - `test_compare_mismatched_datasets_exits_1_with_message`.
  - `test_unknown_candidate_exits_1_naming_file`.
  - `test_judge_check_prints_kappa`.
  - `test_build_app_uses_settings_paths`.
- [ ] **Step 2:** → FAIL. **Step 3:** implémenter ; rédiger `getting-started.md` (installer,
  clés API, lancer Ollama, `eval-lab run capitals --candidate haiku --candidate qwen-local`) et
  `concepts.md` (tâche, VT, candidat, run, juge et méta-évaluation, lecture du rapport et des IC).
- [ ] **Step 4:** `make check` → vert (docs strictes incluses).
- [ ] **Step 5: Smoke test réel (manuel, hors CI)** : avec une clé API et Ollama disponibles,
  `uv run eval-lab run capitals --candidate haiku --candidate qwen-local --repeat 2` → deux runs
  enregistrés, tableau affiché avec coût `0` pour le local. Si l'environnement n'a ni clé ni
  Ollama, le noter comme non exécuté.
- [ ] **Step 6: Commit et push** `feat(cli): run, compare and judge-check commands`.
