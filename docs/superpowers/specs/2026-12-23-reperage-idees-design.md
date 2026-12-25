# Repérage des idées marquantes — conception

- **Date** : 2026-12-23
- **Statut** : approche validée
- **Portée** : `auto-biblio` (code) et `auto-biblio-data` (configuration, workflows)
- **Prérequis** : le comité de lecture (#15), en place depuis le 2026-12-22

## 1. Intention

Recevoir chaque semaine les articles qui présentent une idée, une technologie ou une nouveauté
intéressante et dimensionnante pour la communauté : une nouvelle architecture, un résultat qui
remet en cause une pratique, l'annonce d'un problème résolu. Pour cela, faire intervenir Claude
dès le début de la sélection, et plus seulement à la fin.

### Constat (mesuré le 2026-12-23)

- En W52, environ 4 300 nouveautés ont été collectées et 52 ont été lues par un modèle. Le reste
  est écarté par un score calculé : 60 % de ressemblance avec les 7 thèmes, 25 % de popularité.
- 215 contenus collectés depuis le 1er novembre parlent de JEPA ; un seul a été lu par un modèle.
  Les semaines W47 et W48, sans triage, y contribuent. Deux exemples jamais lus :
  - `arxiv:2612.22573`, *360°-JEPA: Latent Prediction Is All You Need* (287 votes Hugging Face) ;
  - `url:8c9ba4b267174e41`, *After 600 experiments, here's what I discovered about JEPA world
    models* (295 points Hacker News).
- Le triage ne note pas l'importance d'une idée. Il note la nouveauté, mais le score final n'en
  tient pas compte : 6 des 13 retenus de W52 sont jugés peu nouveaux par le triage lui-même.

### Critères de succès

1. Les deux exemples ci-dessus arrivent jusqu'à Opus quand on rejoue leurs semaines (§8).
2. Au moins 95 % des nouveautés d'une semaine normale sont lues par un modèle.
3. Sur deux semaines rejouées, le lecteur juge qu'au moins la moitié des « idées marquantes »
   proposées méritaient d'être signalées. *Seuil proposé, à ajuster.*
4. Le mail se lit toujours en 5 à 10 minutes, et peut être vide.

### Non-objectifs

- Ajouter des sources. X et LinkedIn restent exclus : une annonce qui n'existe que là reste
  invisible jusqu'à ce qu'une source suivie la reprenne.
- Fusionner les doublons d'un même travail (article et page de projet). Le comité n'en garde qu'un.
- Vérifier une annonce par une recherche web. Les modèles lisent du texte non fiable et n'ont
  volontairement aucun outil.

### Ce qui en ferait un échec

- Un mail plus long, rempli de papiers à la mode.
- Une panne ou une limite d'abonnement qui empêche l'envoi du digest.
- Un abonnement Claude épuisé par la veille au point de gêner l'usage quotidien.

## 2. Approches envisagées

| Approche | Pour | Contre |
|---|---|---|
| **A. Repérage quotidien par Haiku, puis jury hebdomadaire par Opus** (retenue) | Tout est lu ; charge étalée ; réutilise les journaux et étapes existants | Une étape et un journal de plus |
| B. Changer la configuration : 300 candidats et Opus au triage | Aucun code | Le filtre par ressemblance aux thèmes reste en place : 93 % des nouveautés ne sont toujours pas lues |
| C. Un seul agent Opus qui lit toute la semaine | Une seule étape, vue d'ensemble | Environ 1,4 million de tokens, au-delà de sa fenêtre de contexte ; cher en limites ; tout est perdu en cas d'échec |

L'approche A et l'ouverture à **toute l'IA**, au-delà des 7 thèmes, ont été choisies par le lecteur.

## 3. Vue d'ensemble

```text
Chaque jour    collect → signals → feedback → SCOUT (Haiku lit toutes les nouveautés)
Dimanche       SCOUT (rattrapage) → TRIAGE (jury Opus, 80 candidats) → PICK (Opus)
               → analyze → wiki link → site → digest
```

| Étape | Modèle principal | Secours |
|---|---|---|
| `scout` (nouveau) | Claude Haiku 5.5 | Gemini Flash-Lite 3.5, puis 3.1 |
| `triage` (modifié) | Claude Opus 5.6 | Flash-Lite 3.5, Flash-Lite 3.1, Gemma |
| `pick` (modifié) | Claude Opus 5.6 | chaîne actuelle |
| `analyze`, analyses approfondies | Claude Opus 5.6 | chaîne actuelle |

Les fiches courtes, la page de thème et les liens du wiki restent sur Gemini : ils n'influencent
pas le choix des articles.

## 4. Repérage quotidien (`auto-biblio scout`)

**Entrée.** Les contenus vus pour la première fois depuis moins de 7 jours, sans verdict de
repérage, hors `global_exclude`, du plus ancien au plus récent. Un échec se rattrape donc le
lendemain, sans action manuelle.

**Appel.** Lots de 60 : titre, source, type, et 1 500 premiers caractères du résumé. Environ 11 %
des contenus n'ont qu'un titre ; le modèle ne doit pas les pénaliser pour cela.

**Réponse, par contenu :**

| Champ | Valeurs |
|---|---|
| `ref` | référence du lot, inchangée |
| `impact` | 0 à 5, voir l'échelle |
| `kind` | `architecture`, `method`, `result`, `claim`, `tool`, `resource`, `other` |
| `reason` | une phrase de 25 mots au plus, seulement si `impact` ≥ 3 |

**Échelle d'impact**, commune au repérage et au jury :

| Note | Sens |
|---|---|
| 0 | hors de l'IA, ou publicité |
| 1 | variation mineure, application étroite, version de routine |
| 2 | contribution correcte, utile à quelques spécialistes |
| 3 | idée ou résultat notable dans son sous-domaine |
| 4 | peut changer la pratique d'un sous-domaine entier |
| 5 | peut changer la façon de faire dans une grande partie de l'IA |

Consignes du prompt :

- juger l'idée **si elle se confirme**, sans tenir compte de la popularité ni de la notoriété des
  auteurs ou de leur institution ;
- ne pas confondre un titre accrocheur avec une idée forte : nommer ce qui change ;
- garder une annonce audacieuse mais peu étayée, avec `kind: claim` ;
- 4 et 5 sont rares : une dizaine sur une journée de 650 contenus est déjà beaucoup.

**Journal.** `state/scout/AAAA-MM.jsonl`, une ligne par contenu : identifiant, impact, type, raison,
modèle, date, version du prompt. Un contenu n'est lu qu'une fois. Le journal sert de mémoire :
cette étape n'écrit pas dans `state/llm_cache/`.

**Échecs.** Un lot refusé par toute la chaîne est laissé pour le lendemain et noté dans le rapport
d'exécution. Les lots déjà traités sont enregistrés au fur et à mesure, pour ne rien perdre si
l'étape est coupée.

## 5. Jury hebdomadaire (`triage` modifié)

### Choix des 80 candidats

Les places sont attribuées dans cet ordre, sans doublon. Les contenus déjà montrés restent exclus,
sauf retour au goût du jour, comme aujourd'hui.

1. **Repérage, 45 places** : `impact` ≥ 3, par impact, puis popularité, puis score actuel.
2. **Popularité, 15 places** : les plus populaires de la fenêtre, si `impact` ≥ 1 ou s'ils n'ont pas
   été repérés. C'est le filet de sécurité quand Haiku se trompe, et la voie de rattrapage d'un
   article qui perce après sa sortie. Les places tournent entre papiers, dépôts et discussions, pour
   que les plus nombreux ne prennent pas tout. La règle sur l'impact écarte l'actualité sans rapport.
3. **Thèmes, 20 places et toutes celles restées libres** : la présélection actuelle.

Un contenu déjà jugé une semaine précédente, mais non retenu, ne revient que par la popularité.

Sans aucun verdict de repérage, les 80 places reviennent à la popularité et à la présélection
actuelle : le digest part, et le mail signale que le repérage n'a pas eu lieu.

### Jugement (`triage_v2`)

Lots de 20, soit 4 appels à Opus. Le jury garde les champs actuels (pertinence par thème, type,
nouveauté, confiance, raison) et ajoute :

- `impact` : même échelle. Le jury ne voit pas la note de Haiku, pour juger sans être influencé ;
- `evidence` : `solid` (comparaisons et mesures annoncées), `partial`, ou `claim_only` (affirmation
  sans preuve visible). Le jury ne lit que le résumé : il note ce qui est annoncé, pas vérifié.

Il ne voit pas non plus la popularité, comme aujourd'hui. Un candidat non jugé (budget, panne) ne
peut pas devenir une idée marquante.

Dans le journal, ces deux champs sont facultatifs, pour que les anciennes semaines restent lisibles.

### Sélection

- **Idées marquantes**, 8 au plus, nouveau `slot: landmark` : `impact` ≥ 4 pour un contenu de tes
  thèmes, `impact` = 5 hors thèmes. « Hors thèmes » signifie qu'aucun thème n'atteint 3 sur 5
  (`relevance_threshold`). Elles ne consomment pas les quotas par thème.
- **Thèmes** : règles actuelles, 18 au plus.
- **Découvertes** : supprimées, car les idées marquantes les remplacent. La popularité seule y
  amenait surtout de l'actualité. La valeur `discovery` reste lisible dans les anciens journaux.

Le score appris sur les réactions prédit l'intérêt pour les *thèmes*. Les idées marquantes sont donc
exclues de ses exemples d'apprentissage ; leurs réactions restent montrées au comité.

## 6. Comité de lecture et mail (`pick_v2`)

Le comité reçoit la sélection avec `impact` et `evidence`, et répond par deux listes disjointes :

- `landmarks`, 0 à 3 : prises parmi les `slot: landmark` ;
- `picks`, 0 à 3 : prises dans toute la sélection, critères actuels.

Chaque entrée garde une raison et une réserve. Pour une idée marquante, la raison dit **ce qui
changerait si elle se confirme**, et la réserve **ce qui manque pour y croire**.

```text
Veille IA — 2026-W51 (3 contenus)

## Idées marquantes
- <titre>  [à confirmer]
  Ce qui change : …
  Réserve : …

## Pour tes thèmes
- <titre>
  …
```

- « à confirmer » s'affiche quand `evidence` vaut `claim_only`.
- Une section vide disparaît. Si les deux le sont : « Rien d'incontournable cette semaine », comme
  aujourd'hui.
- Les choix des deux listes sont lus en texte intégral par Opus, soit 6 analyses approfondies au
  plus au lieu de 3. Une idée hors thèmes a une fiche sans thème.
- Sans réponse du comité, le mail montre toute la sélection, idées marquantes en tête.
- Le digest en ligne présente les mêmes sections, avec toute la sélection.
- Le pied du mail indique la part de nouveautés lues par le repérage si elle est sous 95 %.

## 7. Configuration, budget et workflows

**`config/triage.yaml`** : `candidates: 80`, `scout_slots: 45`, `popular_slots: 15`,
`landmark_max: 8`, `landmark_impact: 4`, `landmark_impact_off_theme: 5`. La section `discovery` est
acceptée mais ignorée, avec un avertissement, pour ne pas bloquer une ancienne configuration.

**`config/analysis.yaml`** : `max_landmarks: 3`, à côté de `max_picks: 3`.

**`config/llm.yaml`** :

- modèle `haiku` : `claude-agent:claude-haiku-5-5`, lots de 60 ;
- chaîne `scout: [haiku, flash-lite, flash-lite-3.1]` et `triage: [opus, flash-lite,
  flash-lite-3.1, gemma]`. La taille des lots vient du premier modèle de la chaîne : celle d'Opus
  passe de 1 à 20 ;
- `scout_budget.tokens: 1000000` par exécution, distinct du budget hebdomadaire ;
- `weekly_budget.tokens` : de 600 000 à 900 000, pour les 6 analyses possibles.

**Volumes attendus**, estimés à 4 caractères par token :

| Poste | Volume |
|---|---|
| Repérage, jour de semaine | 630 à 770 contenus, environ 240 000 tokens, 11 à 13 appels |
| Repérage, jour de week-end | 70 à 100 contenus, 2 appels |
| Repérage, pic observé (16 décembre) | 1 993 contenus, 700 000 tokens, 34 appels |
| Repérage, semaine | environ 1,4 million de tokens |
| Jury Opus, semaine | environ 30 000 tokens de résumés |
| Analyses approfondies | 27 000 tokens lus en moyenne par analyse en W52 |

**`daily.yml`** : installation de Claude Code, puis `scout` après `Ingest feedback` et avant
`Commit state`. L'étape a 20 min au plus et `continue-on-error` ; le job passe de 30 à 45 min. Aucun lot ne
commence après 14 min, pour que l'étape finisse d'elle-même avec un rapport. Le
jeton n'est donné qu'à cette étape.

**`weekly.yml`** : installation de Claude Code avancée avant le triage, puis `scout` (20 min au
plus, `continue-on-error`) et `triage` avec le jeton. Le job passe de 60 à 120 min :
Opus peut prendre jusqu'à 28 min au triage s'il ne répond pas, avant d'être abandonné.

**Sécurité** : isolation actuelle inchangée (aucun outil, dossier vide, aucun autre secret). Un
article qui réclamerait une bonne note doit tromper Haiku, puis Opus deux fois, et n'obtient au
mieux qu'une ligne dans un mail.

## 8. Répétition avant mise en service

Un workflow manuel `scout-replay.yml`, dans `auto-biblio-data`, rejoue une semaine passée **sans
rien écrire dans `state/`, sans mail et sans déploiement**. Il ne voit que les contenus et votes
connus à la date rejouée, et les seuls digests antérieurs pour savoir ce qui a déjà été montré. Il
publie un rapport en artefact : candidats et voie d'entrée, notes de
Haiku et d'Opus, choix du comité, tokens et durées. Les verdicts de Haiku sont dans l'artefact et peuvent être
réutilisés, pour ajuster le jury sans relire toute la semaine.

Semaines rejouées : **W46** et **W51**, au dimanche du triage. Si un exemple a percé trop tard pour
sa semaine, on rejoue la suivante.

| Contrôle | Attendu |
|---|---|
| Les deux exemples JEPA | présents parmi les 80 candidats |
| Notes 4 et 5 données par Haiku | moins de 3 % des contenus |
| Lecture par toi du rapport | au moins la moitié des idées marquantes méritaient un signalement |
| Durée du repérage | moins de 20 min pour un jour de semaine |
| Limites de l'abonnement | part consommée relevée avant et après, à la main |

Une semaine rejouée consomme environ 1,4 million de tokens Haiku sur l'abonnement : chaque
lancement reste une décision du lecteur.

## 9. Risques

| Risque | Parade |
|---|---|
| Le repérage consomme trop de l'abonnement, partagé avec l'usage quotidien. **Non mesuré.** | La répétition le mesure. Sinon, `haiku` passe par l'API (`anthropic:claude-haiku-5-5`), sans doute moins de 1 $ par semaine ; il faut alors relever `weekly_budget.usd`, à 0 aujourd'hui |
| Haiku note trop haut ou trop bas | Classement par rang plutôt que seuil seul, 15 places par popularité, contrôle à la répétition |
| Opus indisponible ou limite atteinte | Chaînes de secours actuelles ; le mail l'indique |
| Effet de mode | Popularité absente des consignes de jugement ; exigence de 5 hors thèmes |
| Doublons d'un même travail | Le comité n'en choisit qu'un ; fusion hors périmètre |

## 10. Ordre de livraison

1. **`auto-biblio`, PR 1** : `scout`, son journal, sa configuration.
2. **`auto-biblio`, PR 2** : 80 candidats, `triage_v2`, `landmark`, `pick_v2`, mail, site et mode
   de répétition, qui a besoin de toute la chaîne.
3. **`auto-biblio-data`, PR 3** : workflow de répétition seul, avec sa propre épingle et sa propre
   configuration. Lancement sur W46 et W51, puis ajustement des consignes.
4. **`auto-biblio-data`, PR 4**, une fois la répétition acceptée : configuration, workflows et
   épingle. Le digest suivant est le premier au nouveau format.

La production ne change donc qu'à la quatrième PR ; revenir en arrière consiste à l'annuler.

Tests : règles de places, de sélection et de validation en tests unitaires ; étapes avec les faux
modèles existants ; rendu du mail par comparaison avec les fichiers de référence. Aucun appel réel à
un modèle en CI.

## 11. Laissé au constructeur

Noms internes, découpage des modules, formulation exacte des prompts dans le respect des consignes
ci-dessus, mise en forme du rapport de répétition, organisation des pages de documentation.
