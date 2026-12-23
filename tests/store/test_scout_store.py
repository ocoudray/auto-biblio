from datetime import datetime, timedelta
from pathlib import Path

from builders import NOW

from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.scout import ScoutRecord
from auto_biblio.store.scout import ScoutStore


def record(item_id: str, judged_at: datetime = NOW, impact: int = 3) -> ScoutRecord:
    return ScoutRecord(
        item_id=ItemId(item_id),
        impact=impact,
        kind="method",
        reason="New idea.",
        model_id="m",
        prompt_version="scout_v1",
        judged_at=judged_at,
    )


def test_records_survive_a_reopen(tmp_path: Path) -> None:
    store = ScoutStore.open(tmp_path)
    store.add([record("arxiv:2"), record("arxiv:1")])
    store.flush()
    path = tmp_path / "scout" / "2026-10.jsonl"
    assert [line[:20] for line in path.read_text().splitlines()] == [
        '{"item_id":"arxiv:1"',
        '{"item_id":"arxiv:2"',
    ]
    reopened = ScoutStore.open(tmp_path)
    assert reopened.get(ItemId("arxiv:1")) == record("arxiv:1")
    assert set(reopened.all()) == {"arxiv:1", "arxiv:2"}
    assert reopened.get(ItemId("arxiv:3")) is None


def test_flush_only_rewrites_changed_months(tmp_path: Path) -> None:
    store = ScoutStore.open(tmp_path)
    store.add([record("arxiv:1", NOW - timedelta(days=40))])
    store.flush()
    old = tmp_path / "scout" / "2026-08.jsonl"
    before = old.stat().st_mtime_ns
    store.add([record("arxiv:2")])
    store.flush()
    assert old.stat().st_mtime_ns == before
    assert (tmp_path / "scout" / "2026-10.jsonl").exists()


def test_a_new_verdict_replaces_the_old_one(tmp_path: Path) -> None:
    store = ScoutStore.open(tmp_path)
    store.add([record("arxiv:1", NOW - timedelta(days=40), impact=1)])
    store.flush()
    store.add([record("arxiv:1", impact=5)])
    store.flush()
    reopened = ScoutStore.open(tmp_path)
    found = reopened.get(ItemId("arxiv:1"))
    assert found is not None
    assert found.impact == 5
    assert not (tmp_path / "scout" / "2026-08.jsonl").exists()


def test_open_without_directory_is_empty(tmp_path: Path) -> None:
    assert dict(ScoutStore.open(tmp_path).all()) == {}
