# LLM Eval Lab — document de conception

*2026-12-04 — brouillon issu du brainstorming. Destiné à devenir le premier commit du nouveau
repo ; il est rangé provisoirement dans auto-biblio, non commité.*

## 1. Intention

Deux enjeux, par ordre d'importance :

1. **Choisir le bon candidat pour une nouvelle tâche.** Pour une tâche donnée, je constitue une
   vérité terrain (VT), puis je compare des candidats sur la **qualité** et sur la
   **consommation de tokens / coût**. Un candidat n'est pas qu'un modèle : c'est un
   **modèle + un harnais** (collection de skills chargée localement, prompt système, outils).
2. **Me former** aux bonnes pratiques d'évaluation et de monitoring de LLM. Le projet doit donc
   faire pratiquer les outils standards (traces OpenTelemetry, LLM-as-a-judge, jeux de données
   versionnés, rapports comparatifs, rigueur statistique), pas les masquer derrière une
   surcouche maison.

À côté du pipeline, un module de **fouille de conversations** propose des exemples curated pour
alimenter la VT, que je valide avant qu'ils y entrent.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs**

- Pipeline agnostique au modèle et au prompt : un candidat se déclare en configuration, sans
  code. Les candidats couvrent les **modèles frontière en API** et les **petits modèles locaux**
  (Ollama, via le fournisseur compatible OpenAI de pydantic-ai) : comparer « petit modèle local
  + harnais » à « modèle frontière » est un cas d'usage visé.
- Traçage des tokens (entrée, sortie, cache) et du coût par cas, par candidat, par run.
- Évaluation de la qualité : critères qualitatifs via LLM juge (majorité des tâches),
  critères déterministes quand la tâche le permet.
- Rapport comparatif multi-candidats : qualité × tokens × coût × latence, avec une mesure
  d'incertitude.
- Fouille des conversations **claude.ai** (export de données), puis **Claude Code** (sessions
  JSONL locales), pour produire des cas candidats à valider.
- Monitoring des runs dans une interface d'observabilité standard.

**Non-objectifs (v1)**

- Tâches agentiques rejouables sur un repo en bac à sable (étape 2 : le format de cas doit la
  permettre, mais rien n'est construit).
- Harnais externes lancés comme processus (CLI d'agents) : possibles plus tard derrière la même
  interface.
- Service multi-utilisateur, interface web maison, monitoring de production pour des tiers.
- Les benchmarks publics (MMLU, etc.) : ce projet mesure **mes** tâches.

**Anti-objectifs** (ce qui ferait échouer le projet même s'il « marche »)

- Une comparaison biaisée en silence : des runs comparés sur des versions de VT différentes, ou
  avec une boucle d'agent différente (refus). Les candidats **peuvent** différer par leurs
  paramètres (température, effort de raisonnement…) et leur gabarit de prompt — c'est souvent ce
  qu'on veut comparer — mais le rapport affiche toujours ces différences en clair.
- Des scores présentés comme fiables sans incertitude ni vérification du juge.
- Un framework maison qui réimplémente ce que pydantic-evals / pydantic-ai / OpenTelemetry
  font déjà : l'apprentissage porte sur ces outils.
- Des données personnelles de conversations qui fuient dans git. (L'envoi aux API des
  fournisseurs de modèles pour l'extraction, les candidats et le juge est **accepté** par
  l'utilisateur.)

## 3. Contraintes

- **Pratiques du template `ocoudray/template`** (Copier), identiques à auto-biblio : uv, ruff
  `select = ["ALL"]`, pyright strict, pytest avec couverture de branches ≥ 90 %, docs zensical +
  mkdocstrings, pre-commit, CI GitHub, `make check`, `CLAUDE.md` repris tel quel. Le repo est
  généré avec `copier copy gh:ocoudray/template`.
- Python ≥ 3.12, domaine pur sans I/O, entrées/sorties aux bords, Pydantic à chaque frontière,
  `Settings` (pydantic-settings) comme unique lecture de configuration, `Protocol` pour les
  abstractions.
- Outils sur étagère au maximum.
- Les conversations brutes et les cas issus de conversations restent **hors git par défaut**
  (voir §7.5).

## 4. Approches considérées

| Approche | Pour | Contre |
|---|---|---|
| **A. pydantic-evals + pydantic-ai(-harness) + OpenTelemetry → Langfuse** *(retenue)* | Continuité avec la pile d'auto-biblio ; tout est code testé et versionné ; OTel est le standard du monitoring ; `pydantic-ai-harness` fournit les skills et, plus tard, les bacs à sable | pydantic-evals est jeune ; rapport multi-candidats à compléter |
| B. Inspect AI | Moteur le plus mûr, bacs à sable Docker, visualiseur de logs | Écosystème à part, hors pydantic-ai et OTel ; harnais de skills à réécrire en « solveur » |
| C. Tout dans Langfuse (datasets, expériences, juges dans l'UI) | Interface riche immédiate | Logique d'évaluation hors de git et des tests ; on apprend un produit, pas des principes |

Écartés d'emblée : promptfoo (YAML/JS, loin des pratiques Python typées), DeepEval (métriques
opaques, orienté vers leur cloud).

**Choix : A** (choisi par l'utilisateur). B reste une porte de sortie si les tâches agentiques
deviennent centrales.

## 5. Briques sur étagère

| Besoin | Brique | Remarque |
|---|---|---|
| Jeux de cas, évaluateurs, exécution, rapports | `pydantic-evals` | `Dataset`/`Case` sérialisables en YAML ; `EqualsExpected`, `Contains`, `IsInstance`, `LLMJudge`, `GEval`, `MaxDuration`… ; `repeat=`, `max_concurrency=` ; `report.print(baseline=...)` |
| Boucle d'agent agnostique au fournisseur | `pydantic-ai` (`Agent`) | Anthropic, Google, OpenAI, Ollama… via extras |
| Chargement des skills `SKILL.md` | `pydantic-ai-harness` (capacité `Skills`) | Catalogue + `load_skill` à la demande ; plus tard `docker_sandbox`, `file_system`, `shell` pour l'étape agentique |
| Traces et tokens | OpenTelemetry (instrumentation native de pydantic-ai, conventions `gen_ai.*`) | Export OTLP |
| Interface de monitoring | **Langfuse auto-hébergé** (docker compose) | Ingestion OTLP ; explorer runs, coûts, latences ; files d'annotation |
| Prix des tokens | `genai-prices` | Coût calculé à partir de l'usage, pas codé en dur |
| CLI | `typer` | Comme auto-biblio |
| Statistiques (IC bootstrap, tests appariés) | `numpy` / `scipy` | Pas de lib d'éval supplémentaire |
| Rendu console | `rich` (déjà dépendance de pydantic-evals) | |

Les versions sont à vérifier à l'installation (pydantic-evals et pydantic-ai-harness 0.79 /
2.79 au moment de la rédaction ; les API bougent vite).

## 6. Modèle de domaine

- **Tâche** (`Task`) : ce qu'on veut savoir faire. Nom, description, schéma d'entrée (texte
  libre par défaut, ou modèle Pydantic), type de sortie attendu (texte ou modèle Pydantic).
- **Cas** (`Case` de pydantic-evals) : une entrée, éventuellement une sortie attendue, des
  métadonnées (provenance, tags, difficulté) et des évaluateurs propres au cas (ex. une grille
  de critères spécifique).
- **Vérité terrain** : un `Dataset` par tâche, versionné. Toute comparaison référence la version
  exacte de la VT (hash du fichier).
- **Harnais** : un dossier local contenant des skills (`skills/<nom>/SKILL.md`), un prompt
  système optionnel et une liste d'outils activés parmi un registre fermé (aucun outil en v1
  par défaut).
- **Candidat** : `{modèle, paramètres du modèle, harnais (ou aucun), gabarit de prompt}`.
  Déclaré en YAML, identifié par un nom stable et un hash de sa configuration.
- **Run** : exécution d'une VT par un candidat, `repeat` fois. Produit un `EvaluationReport`
  sérialisé + les traces OTel.
- **Comparaison** : plusieurs runs sur la même version de VT → tableau qualité / tokens / coût /
  latence avec intervalles de confiance et différences appariées par cas.

Organisation des fichiers d'un projet d'évaluation (proposition) :

```
evals/
  tasks/<tâche>/
    task.yaml            # description, types d'entrée/sortie, évaluateurs par défaut
    dataset.yaml         # VT (cas validés) — ou hors git, cf. §7.5
  candidates/*.yaml      # modèle + harnais + prompt
  harnesses/<nom>/       # skills/, system_prompt.md, harness.yaml
runs/                    # rapports sérialisés (hors git)
```

## 7. Modules

### 7.1 Exécution (`runner`)

- Construit, pour un candidat, une fonction `async (entrée) -> sortie` : un `Agent` pydantic-ai
  avec le modèle, le prompt système du harnais, la capacité `Skills` pointée sur son dossier, et
  `output_type` de la tâche.
- **La boucle est identique pour tous les candidats** ; seuls le modèle, ses paramètres et le
  contenu du harnais varient (anti-objectif n°1).
- Appelle `Dataset.evaluate(task_fn, repeat=n, max_concurrency=k)`.
- Limites par cas (`UsageLimits` : requêtes, tokens) pour borner les coûts d'une boucle d'agent
  qui dérape.
- Un « candidat sans harnais » (appel direct au modèle) sert de baseline.

### 7.2 Évaluateurs (`evaluators`)

- Déterministes : ceux de pydantic-evals, plus des évaluateurs maison quand la tâche le demande
  (ex. validation JSON Schema, regex, score numérique avec tolérance).
- Qualitatifs : `LLMJudge` avec une **grille de critères par tâche** (et par cas si la curation
  en a extrait). Modèle juge fixé et distinct des candidats évalués quand c'est possible, pour
  limiter le biais d'auto-préférence.
- **Méta-évaluation du juge** : un petit lot de cas notés à la main par moi ; on mesure l'accord
  juge/humain (taux d'accord, kappa de Cohen) avant de faire confiance au juge sur une tâche.
- Le coût du juge est tracé à part, pour ne pas l'imputer aux candidats.

### 7.3 Traçage et monitoring (`telemetry`)

- `Agent.instrument_all()` (ou équivalent) + exporteur OTLP vers Langfuse ; chaque run porte des
  attributs : candidat, hash de la VT, id de run.
- Pour un modèle local, le coût monétaire est nul : le rapport montre alors tokens et latence
  (et le matériel utilisé en métadonnée du run), pas un faux coût.
- Les tokens et le coût du rapport viennent de l'usage pydantic-ai (`RunUsage`) + `genai-prices`
  ; Langfuse sert à l'exploration, pas de source de vérité pour le rapport (le rapport doit
  marcher hors-ligne, sans Langfuse).
- `docker-compose.yml` fourni pour lancer Langfuse localement ; documentation dans `docs/`.

### 7.4 Rapport comparatif (`reporting`)

- Agrège N runs (même VT) : par candidat, score moyen par évaluateur, taux de réussite des
  assertions, tokens in/out, coût total et par cas, latence p50/p95.
- Incertitude : IC bootstrap sur les scores ; différences **appariées par cas** entre candidats
  (mêmes cas, donc test apparié) ; variance entre répétitions.
- Une vue « frontière » qualité/coût pour faire ressortir les candidats non dominés.
- Sorties : tableau console (`rich`) et fichier Markdown/HTML statique. Pas d'interface web.

### 7.5 Fouille et curation de conversations (`mining`)

Deux temps, sur un **modèle de conversation interne commun** :

1. **Lecteurs** (un par source, aux bords) traduisant vers `Conversation` / `Message` /
   `ToolCall` / usage :
   - v1 : export claude.ai (`conversations.json` du zip d'export de données) ;
   - v2 : sessions Claude Code (`~/.claude/projects/**/*.jsonl`).
   Les formats ne sont pas documentés officiellement : chaque lecteur est testé sur des
   fixtures tirées d'un vrai export (anonymisées) et échoue explicitement sur un format inconnu.
2. **Extraction** : un LLM (pydantic-ai, sortie structurée) parcourt une conversation et propose
   des **cas candidats** : demande initiale + contexte nécessaire rendu autonome, réponse
   finalement acceptée comme **référence**, **critères** déduits de mes corrections successives,
   tâche suggérée, raison. Un pré-filtre déterministe écarte d'abord les conversations sans
   intérêt (trop courtes, sans réponse acceptée…).
3. **Validation humaine** : rien n'entre dans la VT sans mon accord. Les candidats sont écrits
   dans une file (`pending/` en YAML) que je relis : accepter / éditer / rejeter via une
   commande CLI. (Alternative à étudier : files d'annotation Langfuse.)
4. **Confidentialité** : conversations brutes et cas candidats hors git (`data/` ignoré) ; une
   étape d'anonymisation (règles + LLM) avant qu'un cas devienne versionnable. Les API cloud sont
   autorisées pour l'extraction (décision utilisateur) : pas de contrainte « modèle local ».
5. **Déduplication** : éviter des quasi-doublons dans la VT (similarité d'embeddings ou simple
   hash normalisé — au choix du constructeur).

Le format de cas réserve des champs pour l'étape 2 (référence de repo + commit, critère de
réussite exécutable) sans rien construire derrière.

### 7.6 CLI (`cli`, mince)

```
eval-lab run      <tâche> --candidate a --candidate b [--repeat 3]
eval-lab compare  <run-id>...
eval-lab mine     claude-ai <export.zip> [--task <tâche>]
eval-lab review   <tâche>             # valider les cas candidats
eval-lab judge-check <tâche>          # accord juge/humain
```

## 8. Ce qui est décidé, et ce qui est laissé au constructeur

**Décidé par l'utilisateur** : objectifs (§1), approche A, harnais = collection de skills
chargée localement en priorité (aucun harnais concret à comparer pour l'instant : la v1 garde des
harnais sans outils), comparaison frontière vs petits modèles locaux, API cloud acceptées pour
les conversations, sources de conversation (claude.ai puis Claude Code), cas
autonomes d'abord puis agentiques (format extensible), évaluation mixte LLM juge + déterministe.

**Mes propositions (à valider)** : nom du repo `llm-eval-lab` / paquet `eval_lab` ; Langfuse
auto-hébergé comme interface de monitoring ; rapports hors-ligne indépendants de Langfuse ;
validation des cas en CLI ; données de conversations hors git ; méta-évaluation du juge comme
étape obligatoire ; modèle juge distinct des candidats.

**Mes arbitrages issus de la relecture (à valider)** :
- *Ce qu'un candidat peut faire varier* : modèle, paramètres, gabarit de prompt, harnais. `compare`
  refuse des runs sur des VT de versions différentes ; il affiche un tableau des différences de
  configuration entre candidats.
- *Tâche = code + données* : une tâche est un module Python (types d'entrée/sortie Pydantic,
  évaluateurs maison, grille du juge), vérifié par pyright strict ; les cas (VT), candidats et
  harnais sont en YAML. `evals/` vit dans le repo de l'outil en v1 (pas de projet séparé).
- *Contrat du juge* : verdict **pass/fail par critère** + justification (pas d'échelle 1–10),
  ce qui rend le kappa calculable et l'annotation humaine simple. La méta-évaluation ne bloque
  pas : un juge non validé (ou kappa < 0,6) est signalé par un avertissement dans le rapport.

**Laissé au constructeur** : découpage précis des modules, format exact des fichiers YAML de
candidat/harnais, choix de la méthode de déduplication, stockage des runs (fichiers JSON
suffisent en v1), mise en forme des rapports.

## 9. Étapes suggérées

1. Générer le repo depuis le template, CI verte.
2. Exécution minimale : 1 tâche, VT écrite à la main, 2 candidats sans harnais (un modèle API, un
   modèle Ollama local), évaluateurs
   déterministes, rapport console avec tokens/coût.
3. LLM juge + grille de critères + méta-évaluation.
4. Harnais de skills (`pydantic-ai-harness`).
5. Traces OTel → Langfuse local.
6. Rapport comparatif avec incertitude et frontière qualité/coût.
7. Fouille claude.ai → file de candidats → validation CLI.
8. (v2) Lecteur Claude Code ; (étape 2) cas agentiques en bac à sable.
