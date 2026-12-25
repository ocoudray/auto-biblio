"""What the digest shows, independent of its rendering (pure)."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict

from auto_biblio.domain.features import ThemeId
from auto_biblio.domain.feedback import feedback_issue_url
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.kb.changelog import ChangelogEntry
from auto_biblio.domain.kb.notes import DeepAnalysis, Note, note_id_for
from auto_biblio.domain.models import Item
from auto_biblio.domain.picks import PickedItem, PickRun
from auto_biblio.domain.run_report import RunReport
from auto_biblio.domain.triage import ScoredItem, TriageRun
from auto_biblio.repo_config.profile import Profile


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class DigestItem(_Frozen):
    """One line of the digest."""

    title: str
    url: str
    sources: str
    reason: str | None
    item_type: str | None
    revenant: bool
    unverified: bool
    up_url: str | None
    known_url: str | None
    down_url: str | None
    note_url: str | None = None
    verdict: str | None = None
    """Verdict of the deep analysis, when there is one."""
    caveat: str | None = None
    """The main doubt of the reading committee, for a pick."""
    to_confirm: bool = False
    """The text makes a claim without visible support."""


class ThemeSection(_Frozen):
    """The items of one theme, or another group with its label."""

    label: str
    items: tuple[DigestItem, ...]


class SourceHealth(_Frozen):
    """A source failing on its latest runs."""

    source: str
    consecutive_failures: int


class HealthSummary(_Frozen):
    """Pipeline health shown in the digest footer."""

    failing_sources: tuple[SourceHealth, ...] = ()

    @classmethod
    def from_runs(cls, reports: Sequence[RunReport]) -> "HealthSummary":
        """Count, per source, how many of its latest runs failed in a row.

        Args:
            reports: Recent run reports, oldest first.

        Returns:
            The sources whose latest run failed.
        """
        history: defaultdict[str, list[bool]] = defaultdict(list)
        for report in reports:
            for source in report.sources:
                if source.status != "skipped":
                    history[source.source].append(source.status == "failed")
        failing: list[SourceHealth] = []
        for source, failures in sorted(history.items()):
            streak = 0
            for failed in reversed(failures):
                if not failed:
                    break
                streak += 1
            if streak:
                failing.append(SourceHealth(source=source, consecutive_failures=streak))
        return cls(failing_sources=tuple(failing))


class NoteLink(_Frozen):
    """Where the note of an item is, and its verdict when it is a deep one."""

    url: str
    verdict: str | None = None


class KBChange(_Frozen):
    """One line of the knowledge base changes."""

    title: str
    change: str
    url: str | None


class KBChanges(_Frozen):
    """What the knowledge base gained this week."""

    notes: tuple[KBChange, ...] = ()
    theme: str | None = None
    theme_url: str | None = None
    links_removed: tuple[str, ...] = ()
    """`<url> : <reason>` lines."""

    @property
    def is_empty(self) -> bool:
        """Whether there is nothing to show."""
        return not (self.notes or self.theme or self.links_removed)


_CHANGE_LABEL = {
    "created": "nouvelle fiche",
    "deepened": "fiche approfondie",
    "refreshed": "fiche réécrite",
}


def kb_url(repo: str | None, path: PurePosixPath) -> str | None:
    """Link to a file of the knowledge base on GitHub.

    Args:
        repo: `owner/repo` of the data repository.
        path: The file, relative to `kb/`.

    Returns:
        The URL, or None without repository.
    """
    return f"https://github.com/{repo}/blob/main/kb/{path}" if repo else None


class KBLinks(_Frozen):
    """Where the digest's links to the knowledge base point."""

    repo: str | None = None
    """`owner/repo` of the data repository: links go to GitHub when there is no site."""
    site_url: str | None = None
    """Address of the published site, with a trailing slash."""
    relative_to: str | None = None
    """Prefix of relative Markdown links, for pages of the site itself (e.g. `../`)."""

    def page(self, path: PurePosixPath) -> str | None:
        """Link to a page of the knowledge base.

        Args:
            path: The file, relative to `kb/`.

        Returns:
            A relative Markdown link, a site address or a GitHub address, in that order of
            preference; None when none can be built.
        """
        if self.relative_to is not None:
            return f"{self.relative_to}{path}"
        if self.site_url is not None:
            return f"{self.site_url}{path.with_suffix('').as_posix()}/"
        return kb_url(self.repo, path)

    def digest(self, week: str) -> str | None:
        """Address of the archived digest of a week on the site.

        Args:
            week: ISO week.

        Returns:
            The address, or None without site.
        """
        return f"{self.site_url}digests/{week}/" if self.site_url is not None else None


def note_links(
    run: TriageRun, notes: Mapping[ItemId, Note], links: KBLinks
) -> dict[ItemId, NoteLink]:
    """Link each selected item of a run to its note, when it has one.

    Args:
        run: The weekly journal.
        notes: The notes of the knowledge base, by id.
        links: Where links point.

    Returns:
        The note link of each item that has a note.
    """
    found: dict[ItemId, NoteLink] = {}
    for scored in run.selected():
        note = notes.get(note_id_for(scored.item_id))
        url = links.page(note.path) if note is not None else None
        if note is not None and url is not None:
            verdict = note.content.verdict if isinstance(note.content, DeepAnalysis) else None
            found[scored.item_id] = NoteLink(url=url, verdict=verdict)
    return found


def kb_changes(
    entry: ChangelogEntry,
    note_paths: Mapping[ItemId, PurePosixPath],
    profile: Profile,
    links: KBLinks,
) -> KBChanges:
    """Turn the week's changelog into the digest section.

    Args:
        entry: The changelog of the week.
        note_paths: Location of each note.
        profile: The interest profile (theme labels).
        links: Where links point.

    Returns:
        The section.
    """
    labels = {t.id: t.label for t in profile.themes}
    notes = tuple(
        KBChange(
            title=change.title,
            change=_CHANGE_LABEL[change.change],
            url=links.page(path) if (path := note_paths.get(change.note_id)) else None,
        )
        for change in entry.notes
    )
    theme_path = PurePosixPath("themes", f"{entry.theme}.md")
    return KBChanges(
        notes=notes,
        theme=labels.get(entry.theme, entry.theme) if entry.theme else None,
        theme_url=links.page(theme_path) if entry.theme else None,
        links_removed=tuple(f"{r.url} : {r.reason}" for r in entry.links_removed),
    )


class Committee(_Frozen):
    """What the reading committee says about the week, besides its picks."""

    model_id: str
    passed_over: str
    others: int
    """Items of the week's selection left out of the digest."""


LANDMARKS_LABEL = "Idées marquantes"
PICKS_LABEL = "Pour tes thèmes"


class DigestView(_Frozen):
    """Everything the digest templates render."""

    week: str
    sections: tuple[ThemeSection, ...]
    discoveries: tuple[DigestItem, ...]
    health: HealthSummary
    scoring_version: str
    auc: float | None
    unverified: int
    cost_usd: float
    tokens: int
    degradations: tuple[str, ...]
    kb_changes: KBChanges = KBChanges()
    online_url: str | None = None
    """Address of this digest on the site, when there is one."""
    committee: Committee | None = None
    """Set when the digest only shows the picks of the week."""

    @property
    def count(self) -> int:
        """Number of items shown."""
        return sum(len(s.items) for s in self.sections) + len(self.discoveries)


def build_view(  # noqa: PLR0913 - the digest combines every weekly output
    run: TriageRun,
    items: Mapping[ItemId, Item],
    profile: Profile,
    health: HealthSummary,
    repo: str | None,
    *,
    notes: Mapping[ItemId, NoteLink] | None = None,
    changes: KBChanges | None = None,
    online_url: str | None = None,
) -> DigestView:
    """Assemble the digest of a triage run.

    Args:
        run: The weekly journal.
        items: The items of the run, by id; a selected item missing here is skipped.
        profile: The interest profile (theme labels and order).
        health: Pipeline health.
        repo: `owner/repo` of the data repository, for the feedback links (none without).
        notes: The note of each item that has one.
        changes: The knowledge base changes of the week.
        online_url: Address of this digest on the site.

    Returns:
        The view.
    """
    links = notes or {}
    by_theme: defaultdict[ThemeId | None, list[DigestItem]] = defaultdict(list)
    discoveries: list[DigestItem] = []
    landmarks: list[tuple[int, DigestItem]] = []
    for scored in run.selected():
        item = items.get(scored.item_id)
        if item is None:  # dropped from the store since: nothing left to show
            continue
        line = _line(scored, item, run.week, repo, links.get(scored.item_id))
        if scored.slot == "discovery":
            discoveries.append(line)
        elif scored.slot == "landmark":
            impact = scored.verdict.impact if scored.verdict else None
            landmarks.append((impact or 0, line))
        else:
            by_theme[scored.theme].append(line)
    landmarks.sort(key=lambda entry: -entry[0])  # stable: the best score first at equal impact
    themes = tuple(
        ThemeSection(label=t.label, items=tuple(by_theme[ThemeId(t.id)]))
        for t in profile.themes
        if by_theme[ThemeId(t.id)]
    )
    usd, tokens = run.usage_totals()
    auc = max(
        (a for a in (run.scoring.auc_without_weak, run.scoring.auc_with_weak) if a is not None),
        default=None,
    )
    return DigestView(
        week=run.week,
        sections=(*_section(LANDMARKS_LABEL, [line for _, line in landmarks]), *themes),
        discoveries=tuple(discoveries),
        health=health,
        scoring_version=run.scoring.version,
        auc=auc,
        unverified=sum(1 for s in run.selected() if s.verdict is None),
        cost_usd=usd,
        tokens=tokens,
        degradations=run.degradations,
        kb_changes=changes or KBChanges(),
        online_url=online_url,
    )


def _section(label: str, items: Sequence[DigestItem]) -> tuple[ThemeSection, ...]:
    """Build a section, or nothing when it would be empty."""
    return (ThemeSection(label=label, items=tuple(items)),) if items else ()


def _line(
    scored: ScoredItem, item: Item, week: str, repo: str | None, note: NoteLink | None
) -> DigestItem:
    verdict = scored.verdict
    sources = ", ".join(sorted({s.source for s in item.sightings}))
    return DigestItem(
        title=item.title,
        url=str(item.url),
        sources=sources,
        reason=verdict.reason if verdict else None,
        item_type=verdict.item_type if verdict else None,
        revenant=scored.features.revenant,
        unverified=verdict is None,
        up_url=feedback_issue_url(repo, item.id, 1, week) if repo else None,
        known_url=feedback_issue_url(repo, item.id, 0, week) if repo else None,
        down_url=feedback_issue_url(repo, item.id, -1, week) if repo else None,
        note_url=note.url if note else None,
        verdict=note.verdict if note else None,
        to_confirm=verdict is not None and verdict.evidence == "claim_only",
    )


def build_picks_view(  # noqa: PLR0913, PLR0917 - the digest combines every weekly output
    run: TriageRun,
    picks: PickRun,
    items: Mapping[ItemId, Item],
    profile: Profile,
    health: HealthSummary,
    repo: str | None,
    *,
    notes: Mapping[ItemId, NoteLink] | None = None,
    online_url: str | None = None,
) -> DigestView:
    """Assemble the digest of a week whose picks were made: only they are shown.

    Args:
        run: The weekly triage journal.
        picks: The picks of the same week.
        items: The items of the run, by id; a pick missing here is skipped.
        profile: The interest profile.
        health: Pipeline health.
        repo: `owner/repo` of the data repository, for the feedback links (none without).
        notes: The note of each item that has one.
        online_url: Address of the full digest on the site.

    Returns:
        The view.
    """
    links = notes or {}
    scored = {s.item_id: s for s in run.selected()}

    def lines(chosen: Sequence[PickedItem], prefix: str = "") -> tuple[DigestItem, ...]:
        return tuple(
            _line(scored[pick.item_id], item, run.week, repo, links.get(item.id)).model_copy(
                update={"reason": f"{prefix}{pick.reason}", "caveat": pick.caveat}
            )
            for pick in chosen
            if pick.item_id in scored and (item := items.get(pick.item_id)) is not None
        )

    sections = (
        *_section(LANDMARKS_LABEL, lines(picks.landmarks, "Ce qui change : ")),
        *_section(PICKS_LABEL, lines(picks.picks)),
    )
    full = build_view(run, items, profile, health, repo, online_url=online_url)
    return full.model_copy(
        update={
            "sections": sections,
            "discoveries": (),
            "unverified": 0,
            "cost_usd": full.cost_usd + picks.usage.cost_usd,
            "tokens": full.tokens + picks.usage.input_tokens + picks.usage.output_tokens,
            "degradations": (*full.degradations, *picks.degradations),
            "committee": Committee(
                model_id=picks.usage.model_id,
                passed_over=picks.passed_over,
                others=full.count - sum(len(section.items) for section in sections),
            ),
        }
    )
