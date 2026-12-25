"""Daily scouting: how much each new item could matter to the AI community."""

from collections import Counter
from collections.abc import Container, Iterable, Sequence
from datetime import datetime
from typing import Annotated, Literal, get_args

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.models import Item
from auto_biblio.domain.selection import is_excluded
from auto_biblio.domain.triage import MAX_IMPACT

ScoutKind = Literal["architecture", "method", "result", "claim", "tool", "resource", "other"]
MIN_COVERAGE = 0.95
"""Share of the new items under which the digest reports an incomplete scouting."""


def _known_kind(value: object) -> object:
    # An unexpected kind is not worth reading a whole batch again.
    return value if value in get_args(ScoutKind) else "other"


class ScoutVerdict(BaseModel):
    """The LLM's opinion on one item of a batch."""

    # No bounds on `impact` here: `validate_scout` reports them with the item's ref.
    model_config = ConfigDict(frozen=True)

    ref: str
    impact: int
    kind: Annotated[ScoutKind, BeforeValidator(_known_kind)]
    reason: str | None = None


class ScoutBatch(BaseModel):
    """The LLM's answer for a batch of items."""

    model_config = ConfigDict(frozen=True)

    verdicts: tuple[ScoutVerdict, ...]


class ScoutRecord(BaseModel):
    """The stored opinion on one item: an item is only read once."""

    model_config = ConfigDict(frozen=True)

    item_id: ItemId
    impact: int
    kind: ScoutKind
    reason: str | None
    model_id: str
    prompt_version: str
    judged_at: AwareDatetime


def validate_scout(batch: ScoutBatch, refs: frozenset[str], model_id: str) -> ScoutBatch:
    """Check an LLM answer against the batch it answers.

    A wordy or missing reason is accepted: it is not worth reading a whole batch again.

    Args:
        batch: The parsed answer.
        refs: The refs of the batch.
        model_id: The model that answered, for the error message.

    Returns:
        The batch, unchanged.

    Raises:
        LLMOutputInvalidError: With a message the model can act on when retried.
    """
    problems: list[str] = []
    answered = Counter(verdict.ref for verdict in batch.verdicts)
    missing = sorted(refs - set(answered))
    extra = sorted(set(answered) - refs)
    repeated = sorted(ref for ref, times in answered.items() if times > 1)
    if missing or extra or repeated:
        problems.append(
            "refs must be exactly the batch refs, once each "
            f"(missing {missing}, extra {extra}, repeated {repeated})"
        )
    problems.extend(
        f"{verdict.ref}: impact must be between 0 and {MAX_IMPACT}"
        for verdict in batch.verdicts
        if not 0 <= verdict.impact <= MAX_IMPACT
    )
    if problems:
        raise LLMOutputInvalidError(model_id, "; ".join(problems))
    return batch


def pending(
    items: Iterable[Item], known: Container[ItemId], since: datetime, rules: Sequence[str]
) -> list[Item]:
    """List the items the scouting still has to read.

    Args:
        items: Collected items.
        known: Items already read.
        since: Start of the window; items first seen before are left alone.
        rules: Exclusion phrases (see `is_excluded`).

    Returns:
        The items, oldest first.
    """
    found = [
        item
        for item in items
        if item.first_seen >= since and item.id not in known and not is_excluded(item, rules)
    ]
    return sorted(found, key=lambda item: (item.first_seen, item.id))


def coverage(items: Iterable[Item], known: Container[ItemId], since: datetime) -> float:
    """Share of the recent items the scouting has read.

    Args:
        items: Collected items, without the excluded ones.
        known: Items already read.
        since: Start of the window.

    Returns:
        A share between 0 and 1; 1 when nothing is new.
    """
    read = [item.id in known for item in items if item.first_seen >= since]
    return sum(read) / len(read) if read else 1.0
