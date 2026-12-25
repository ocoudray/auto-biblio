import hashlib
from datetime import timedelta
from pathlib import Path

import pytest
from builders import NOW, make_item, make_run, make_signal

from auto_biblio.domain.errors import ReplayOutputError
from auto_biblio.domain.feedback import FeedbackEvent
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.models import Sighting
from auto_biblio.store.feedback import FeedbackStore
from auto_biblio.store.items import ItemStore
from auto_biblio.store.signals import SignalStore
from auto_biblio.store.snapshot import prepare_replay_dir, snapshot_state
from auto_biblio.store.triage import TriageStore

BEFORE, AFTER = NOW - timedelta(days=1), NOW + timedelta(days=1)


def event(name: str, *, past: bool) -> FeedbackEvent:
    return FeedbackEvent.model_validate(
        {
            "item_id": "gh:o/r",
            "polarity": 1,
            "channel": "explicit",
            "at": BEFORE if past else AFTER,
            "digest_week": None,
            "origin": name,
        }
    )


def seed(state: Path) -> None:
    items = ItemStore.open(state)
    known = make_item(item_id="gh:o/r", kind="repo", source_type="github_search", seen_at=BEFORE)
    later = Sighting(source="hn", source_type="hackernews", seen_at=AFTER, origin_url="x")
    items.upsert(known.model_copy(update={"sightings": (*known.sightings, later)}))
    items.upsert(make_item(item_id="gh:o/new", kind="repo", title="New", seen_at=AFTER))
    items.flush()
    signals = SignalStore.open(state)
    signals.add(
        [make_signal(value=10, observed_at=BEFORE), make_signal(value=99, observed_at=AFTER)]
    )
    signals.flush()
    feedback = FeedbackStore.open(state)
    feedback.add(event("past", past=True))
    feedback.add(event("future", past=False))
    feedback.flush()
    triage = TriageStore(state)
    triage.write(make_run("2026-W40", (), BEFORE))
    triage.write(make_run("2026-W41", (), NOW))
    triage.write(make_run("2026-W42", (), AFTER))
    for name in ("scout", "llm_cache"):
        (state / name).mkdir()
        (state / name / "x.jsonl").write_text("{}\n")


def fingerprint(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_the_copy_knows_nothing_of_the_future(tmp_path: Path) -> None:
    source, target = tmp_path / "state", tmp_path / "copy"
    seed(source)
    before = fingerprint(source)
    snapshot_state(source, target, NOW)
    (item,) = ItemStore.open(target).all()
    assert item.id == "gh:o/r"
    assert [s.source for s in item.sightings] == ["github_search"]
    assert [s.value for s in SignalStore.open(target).history(ItemId("gh:o/r"))] == [10]
    assert [e.origin for e in FeedbackStore.open(target).all()] == ["past"]
    assert [run.week for run in TriageStore(target).all()] == ["2026-W40"]
    assert not (target / "scout").exists()
    assert not (target / "llm_cache").exists()
    assert fingerprint(source) == before


def test_a_new_copy_keeps_the_scouting_but_replaces_the_rest(tmp_path: Path) -> None:
    source, target = tmp_path / "state", tmp_path / "copy"
    seed(source)
    (target / "scout").mkdir(parents=True)
    (target / "scout" / "2026-10.jsonl").write_text("kept\n")
    TriageStore(target).write(make_run("2026-W41", (), NOW))
    snapshot_state(source, target, NOW)
    assert (target / "scout" / "2026-10.jsonl").read_text() == "kept\n"
    assert [run.week for run in TriageStore(target).all()] == ["2026-W40"]


def test_an_empty_state_gives_an_empty_copy(tmp_path: Path) -> None:
    snapshot_state(tmp_path / "state", tmp_path / "copy", NOW)
    assert list(ItemStore.open(tmp_path / "copy").all()) == []


def test_the_output_gets_its_own_configuration(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / "llm.yaml").write_text("a: 1\n")
    out = tmp_path / "out"
    prepare_replay_dir(out, tmp_path / "state", config)
    prepare_replay_dir(out, tmp_path / "state", config)  # a second replay reuses the directory
    assert (out / "config" / "llm.yaml").read_text() == "a: 1\n"


def test_an_unsafe_output_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "data"
    seed(root / "state")
    (root / "config").mkdir()
    before = fingerprint(root)
    for out in (root / "state", root / "state" / "replay", root):
        with pytest.raises(ReplayOutputError):
            prepare_replay_dir(out, root / "state", root / "config")
    assert fingerprint(root) == before


def test_a_new_replay_drops_the_previous_configuration(tmp_path: Path) -> None:
    config, out = tmp_path / "config", tmp_path / "out"
    config.mkdir()
    for name in ("llm.yaml", "triage.yaml"):
        (config / name).write_text(f"{name}: 1\n")
    prepare_replay_dir(out, tmp_path / "state", config)
    (config / "triage.yaml").unlink()
    prepare_replay_dir(out, tmp_path / "state", config)
    assert [p.name for p in (out / "config").iterdir()] == ["llm.yaml"]
    prepare_replay_dir(out, tmp_path / "state", out / "config")  # its own copy still works
    assert (out / "config" / "llm.yaml").read_text() == "llm.yaml: 1\n"
