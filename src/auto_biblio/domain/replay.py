"""Replay of a past week: when it takes place, and the report comparing models and choices."""

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, time

from pydantic import AwareDatetime, BaseModel, ConfigDict

from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.models import Item
from auto_biblio.domain.picks import PickedItem, PickRun
from auto_biblio.domain.scout import ScoutRecord
from auto_biblio.domain.triage import MAX_IMPACT, LLMUsage, ScoredItem, TriageRun
from auto_biblio.domain.website.text import link_text

HIGH_IMPACT = 4
"""Lowest scouting impact the report lists one by one."""
_NONE = "-"
_SUNDAY = 7


class Replay(BaseModel):
    """Everything a replay produced."""

    model_config = ConfigDict(frozen=True)

    as_of: AwareDatetime
    run: TriageRun
    picks: PickRun | None
    """None when the reading committee did not answer."""
    scout: dict[ItemId, ScoutRecord]
    items: dict[ItemId, Item]
    """The items known at that date."""
    new_items: tuple[ItemId, ...]
    """The items the scouting had to read."""
    expected: tuple[ItemId, ...]
    """Items whose fate the report spells out."""
    usage: tuple[LLMUsage, ...]
    """What the calls of this replay consumed; answers reused from a previous one are not in."""
    seconds: dict[str, float]
    """Duration of each step."""
    notes: tuple[str, ...] = ()
    """Problems met outside the triage and the committee journals."""


def replay_date(week: str, run: TriageRun | None) -> datetime:
    """Choose the moment a week is replayed at.

    Args:
        week: ISO week, `YYYY-Www`.
        run: The original triage journal of the week, if any.

    Returns:
        When the original triage ran, else the Sunday of the week at 12:00 UTC.

    Raises:
        ValueError: If the year has no such week.
    """
    if run is not None:
        return run.generated_at
    year, number = week.split("-W")
    sunday = date.fromisocalendar(int(year), int(number), _SUNDAY)
    return datetime.combine(sunday, time(12), tzinfo=UTC)


def render_report(replay: Replay) -> str:
    """Write the report of a replay, in French.

    Args:
        replay: What the replay produced.

    Returns:
        A Markdown page.
    """
    sections = (
        [f"# Répétition de {replay.run.week}", "", f"Date : {replay.as_of:%Y-%m-%d %H:%M} UTC."],
        _expected(replay),
        _committee(replay),
        _candidates(replay),
        _scouting(replay),
        _consumption(replay),
    )
    return "\n\n".join("\n".join(lines) for lines in sections if lines) + "\n"


def _table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> list[str]:
    lines = [header, ["---"] * len(header), *rows]
    return [f"| {' | '.join(str(cell) for cell in line)} |" for line in lines]


def _title(replay: Replay, item_id: ItemId) -> str:
    item = replay.items.get(item_id)
    if item is None:
        return str(item_id)
    return f"[{link_text(' '.join(item.title.split()))}]({item.url})"


def _expected(replay: Replay) -> list[str]:
    if not replay.expected:
        return []
    places = {s.item_id: s.via for s in replay.run.items}
    lines = ["## Contenus attendus", ""]
    for item_id in replay.expected:
        record = replay.scout.get(item_id)
        if item_id in places:
            fate = f"candidat ({places[item_id]})"
        elif item_id not in replay.items:
            fate = "absent (inconnu à cette date)"
        elif record is None:
            fate = "absent (non lu par le repérage)"
        else:
            fate = f"absent (repérage : {record.impact})"
        lines.append(f"- {item_id} : {fate}")
    return lines


def _committee(replay: Replay) -> list[str]:
    lines = ["## Choix du comité", ""]
    if replay.picks is None:
        return [*lines, "Le comité n'a pas répondu."]
    lists = (
        ("Idées marquantes", "Ce qui change", replay.picks.landmarks),
        ("Pour tes thèmes", "Raison", replay.picks.picks),
    )
    for label, reason, chosen in lists:
        lines += [f"### {label}", "", *_choices(replay, reason, chosen), ""]
    return [*lines, f"Écartés : {link_text(replay.picks.passed_over)}"]


def _choices(replay: Replay, reason: str, chosen: Sequence[PickedItem]) -> list[str]:
    if not chosen:
        return ["Aucun."]
    return [
        f"- {_title(replay, pick.item_id)}\n"
        f"    - {reason} : {link_text(pick.reason)}\n"
        f"    - Réserve : {link_text(pick.caveat)}"
        for pick in chosen
    ]


def _candidates(replay: Replay) -> list[str]:
    header = ("Voie", "Repérage", "Jury", "Preuves", "Retenu", "Contenu", "Avis du jury")
    rows = [_candidate(replay, scored) for scored in replay.run.items]
    return [f"## Candidats ({len(rows)})", "", *_table(header, rows)]


def _candidate(replay: Replay, scored: ScoredItem) -> tuple[object, ...]:
    record, verdict = replay.scout.get(scored.item_id), scored.verdict
    return (
        scored.via or _NONE,
        record.impact if record else _NONE,
        verdict.impact if verdict else _NONE,
        verdict.evidence if verdict else _NONE,
        scored.slot or _NONE,
        _title(replay, scored.item_id),
        link_text(verdict.reason) if verdict else _NONE,
    )


def _scouting(replay: Replay) -> list[str]:
    read = [replay.scout[i] for i in replay.new_items if i in replay.scout]
    total = len(replay.new_items)
    share = f"{100 * len(read) / total:.0f} %" if total else _NONE
    lines = ["## Repérage", "", f"{len(read)} nouveautés lues sur {total} ({share})."]
    if not read:
        return lines
    counts = Counter(record.impact for record in read)
    high = sorted(
        (r for r in read if r.impact >= HIGH_IMPACT), key=lambda r: (-r.impact, r.item_id)
    )
    high_share = f"{100 * len(high) / len(read):.1f}".replace(".", ",")
    rows = [
        (r.impact, r.kind, _title(replay, r.item_id), link_text(r.reason or _NONE)) for r in high
    ]
    return [
        *lines,
        "",
        *_table(("Impact", "Contenus"), [(n, counts[n]) for n in range(MAX_IMPACT + 1)]),
        "",
        f"Notes 4 et 5 : {high_share} % des nouveautés lues.",
        "",
        *_table(("Impact", "Type", "Contenu", "Raison"), rows),
    ]


def _consumption(replay: Replay) -> list[str]:
    calls: Counter[tuple[str, str]] = Counter()
    received: Counter[tuple[str, str]] = Counter()
    written: Counter[tuple[str, str]] = Counter()
    for usage in replay.usage:
        key = (usage.role, usage.model_id)
        calls[key] += 1
        received[key] += usage.input_tokens
        written[key] += usage.output_tokens
    rows = [(*key, calls[key], received[key], written[key]) for key in calls]
    committee = replay.picks.degradations if replay.picks else ()
    problems = (*replay.notes, *replay.run.degradations, *committee)
    return [
        "## Consommation et durées",
        "",
        "Appels de cette exécution seulement : les réponses déjà obtenues sont réutilisées.",
        "",
        *_table(("Rôle", "Modèle", "Appels", "Tokens lus", "Tokens écrits"), rows),
        "",
        *_table(("Étape", "Durée"), [(k, _duration(v)) for k, v in replay.seconds.items()]),
        *(["", "Incidents :", "", *(f"- {link_text(p)}" for p in problems)] if problems else []),
    ]


def _duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"
