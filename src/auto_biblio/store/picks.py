"""Pick journal store: one JSON file per ISO week."""

from pathlib import Path

from auto_biblio.domain.picks import PickRun
from auto_biblio.store._files import atomic_write_text


class PickStore:
    """Weekly pick journals in `state/picks/YYYY-Www.json`."""

    def __init__(self, state_dir: Path) -> None:
        """Build the store.

        Args:
            state_dir: The data repository's `state/` directory.
        """
        self._dir = state_dir / "picks"

    def read(self, week: str) -> PickRun | None:
        """Read the journal of a week.

        Args:
            week: ISO week, `YYYY-Www`.

        Returns:
            The journal, if the picks of that week were made.
        """
        path = self._dir / f"{week}.json"
        if not path.exists():
            return None
        return PickRun.model_validate_json(path.read_text(encoding="utf-8"))

    def write(self, run: PickRun) -> Path:
        """Persist a journal, replacing the one of the same week.

        Args:
            run: The journal.

        Returns:
            The written file.
        """
        path = self._dir / f"{run.week}.json"
        atomic_write_text(path, run.model_dump_json(indent=2) + "\n")
        return path
