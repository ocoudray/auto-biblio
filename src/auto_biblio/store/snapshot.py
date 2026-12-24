"""Copy of `state/` as it was at a past date, to replay a week without touching the original."""

import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from auto_biblio.domain.errors import ReplayOutputError
from auto_biblio.domain.feedback import FeedbackEvent
from auto_biblio.domain.models import Item, Signal
from auto_biblio.store._files import atomic_write_text, read_lines
from auto_biblio.store.triage import TriageStore

MARKER = "replay.txt"
"""Marks a directory made by a replay: only those are written again."""
_COPIED = ("items", "signals", "feedback", "triage")


def prepare_replay_dir(out: Path, state: Path, config: Path) -> None:
    """Create the directory of a replay, with its own copy of the configuration.

    Args:
        out: The output directory: a new one, an empty one or the one of a previous replay.
        state: The original `state/` directory.
        config: The configuration files to use.

    Raises:
        ReplayOutputError: If writing there could damage something else.
    """
    if out.resolve().is_relative_to(state.resolve()):
        raise ReplayOutputError(str(out), "it is inside the state/ directory")
    if out.exists() and not (out / MARKER).exists() and any(out.iterdir()):
        raise ReplayOutputError(str(out), "it is not empty and was not made by a replay")
    # Read first: `config` may be the copy made by a previous replay.
    files = {path.name: path.read_text(encoding="utf-8") for path in config.glob("*.yaml")}
    (out / "config").mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("Made by `auto-biblio eval replay`; may be deleted.\n")
    for old in (out / "config").glob("*.yaml"):
        if old.name not in files:
            old.unlink()
    for name, text in files.items():
        atomic_write_text(out / "config" / name, text)


def snapshot_state(source: Path, target: Path, as_of: datetime) -> None:
    """Copy what the weekly steps would have read at a past date.

    Neither the scouting verdicts nor the LLM cache are copied; those already in the target,
    left by a previous replay, are kept.

    Args:
        source: The original `state/` directory, never written.
        target: The `state/` directory of the replay; what it holds of the copied stores is
            replaced.
        as_of: The past date.
    """
    for name in _COPIED:
        shutil.rmtree(target / name, ignore_errors=True)
    _copy(source / "items", target / "items", Item, lambda item: _item_at(item, as_of))
    _copy(
        source / "signals",
        target / "signals",
        Signal,
        lambda signal: signal if signal.observed_at <= as_of else None,
    )
    _copy(
        source / "feedback",
        target / "feedback",
        FeedbackEvent,
        lambda event: event if event.at <= as_of else None,
    )
    journals = TriageStore(target)
    for run in TriageStore(source).all():
        if run.generated_at < as_of:
            journals.write(run)


def _item_at(item: Item, as_of: datetime) -> Item | None:
    """Return an item without what was seen of it later, or nothing if it was not known yet."""
    if item.first_seen > as_of:
        return None
    seen = tuple(s for s in item.sightings if s.seen_at <= as_of)
    return item.model_copy(update={"sightings": seen or item.sightings[:1]})


def _copy[M: BaseModel](
    source: Path, target: Path, model: type[M], keep: Callable[[M], M | None]
) -> None:
    for path in sorted(source.glob("*.jsonl")):
        kept = [k for line in read_lines(path) if (k := keep(model.model_validate_json(line)))]
        if kept:
            atomic_write_text(target / path.name, "".join(f"{k.model_dump_json()}\n" for k in kept))
