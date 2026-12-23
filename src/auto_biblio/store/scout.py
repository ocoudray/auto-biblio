"""Scouting journal: one JSONL file per month of reading, sorted by item."""

from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Self

from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.scout import ScoutRecord
from auto_biblio.store._files import atomic_write_text, month_key, read_lines


class ScoutStore:
    """In-memory index of every scouting verdict, persisted to `state/scout/YYYY-MM.jsonl`."""

    def __init__(self, directory: Path, records: dict[ItemId, ScoutRecord]) -> None:
        """Wrap already-loaded records; use `ScoutStore.open` instead.

        Args:
            directory: The `state/scout` directory.
            records: Loaded records by item.
        """
        self._dir = directory
        self._records = records
        self._dirty: set[str] = set()

    @classmethod
    def open(cls, state_dir: Path) -> Self:
        """Load every verdict stored under `state_dir`.

        Args:
            state_dir: The data repository's `state/` directory.

        Returns:
            The store.
        """
        directory = state_dir / "scout"
        records: dict[ItemId, ScoutRecord] = {}
        for path in sorted(directory.glob("*.jsonl")):
            for line in read_lines(path):
                record = ScoutRecord.model_validate_json(line)
                records[record.item_id] = record
        return cls(directory, records)

    def get(self, item_id: ItemId) -> ScoutRecord | None:
        """Return the verdict on an item, if it was read."""
        return self._records.get(item_id)

    def all(self) -> Mapping[ItemId, ScoutRecord]:
        """Return a read-only view of every verdict, by item."""
        return MappingProxyType(self._records)

    def add(self, records: Iterable[ScoutRecord]) -> None:
        """Record verdicts, each replacing the one the item may already have.

        Args:
            records: The new verdicts.
        """
        for record in records:
            previous = self._records.get(record.item_id)
            if previous is not None:
                self._dirty.add(_partition(previous))
            self._records[record.item_id] = record
            self._dirty.add(_partition(record))

    def flush(self) -> None:
        """Rewrite the months changed since the last flush."""
        for key in sorted(self._dirty):
            records = sorted(
                (r for r in self._records.values() if _partition(r) == key),
                key=lambda r: r.item_id,
            )
            path = self._dir / f"{key}.jsonl"
            if records:
                atomic_write_text(path, "".join(f"{r.model_dump_json()}\n" for r in records))
            else:
                path.unlink(missing_ok=True)
        self._dirty.clear()


def _partition(record: ScoutRecord) -> str:
    return month_key(record.judged_at.year, record.judged_at.month)
