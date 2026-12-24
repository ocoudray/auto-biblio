"""Weekly picks: the landmark ideas and the few items worth reading of the week's selection."""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from auto_biblio.domain.errors import LLMOutputInvalidError
from auto_biblio.domain.feedback import FeedbackEvent
from auto_biblio.domain.ids import ItemId
from auto_biblio.domain.triage import LLMUsage

FEEDBACK_SHOWN = 40
"""Latest reactions given to the model: enough to show a taste, small enough to stay cheap."""


class Pick(BaseModel):
    """One item chosen by the model."""

    model_config = ConfigDict(frozen=True)

    ref: str
    reason: str = Field(description="Why it is worth it: one or two sentences.")
    caveat: str = Field(description="The main doubt or limit: one sentence.")


class PickAnswer(BaseModel):
    """The model's answer: two disjoint lists, possibly empty, best first."""

    model_config = ConfigDict(frozen=True)

    landmarks: tuple[Pick, ...]
    picks: tuple[Pick, ...]
    passed_over: str = Field(description="Why the other items were left out: one sentence.")


def validate_picks(  # noqa: PLR0913 - every argument is a distinct rule of the answer
    answer: PickAnswer,
    refs: Collection[str],
    landmark_refs: Collection[str],
    *,
    max_picks: int,
    max_landmarks: int,
    model_id: str,
) -> PickAnswer:
    """Check an answer against the candidates it chooses from.

    Args:
        answer: The parsed answer.
        refs: The refs of the candidates.
        landmark_refs: The refs of the candidates that may be landmark ideas.
        max_picks: Maximum number of picks.
        max_landmarks: Maximum number of landmark ideas.
        model_id: The model that answered, for the error message.

    Returns:
        The answer, unchanged.

    Raises:
        LLMOutputInvalidError: With a message the model can act on when retried.
    """
    landmarks = [entry.ref for entry in answer.landmarks]
    picks = [entry.ref for entry in answer.picks]
    problems: list[str] = []
    for name, chosen, most in (
        ("landmarks", landmarks, max_landmarks),
        ("picks", picks, max_picks),
    ):
        if len(chosen) > most:
            problems.append(f"at most {most} {name}, got {len(chosen)}")
        repeated = sorted(ref for ref, times in Counter(chosen).items() if times > 1)
        problems.extend(f"{ref} is picked twice" for ref in repeated)
    problems.extend(f"{ref} is in both lists" for ref in sorted({*landmarks} & {*picks}))
    if unknown := sorted({*landmarks, *picks} - {*refs}):
        problems.append(f"unknown refs {unknown}")
    not_landmarks = sorted(({*landmarks} & {*refs}) - {*landmark_refs})
    problems.extend(f"{ref} is not a landmark" for ref in not_landmarks)
    if problems:
        raise LLMOutputInvalidError(model_id, "; ".join(problems))
    return answer


class PickedItem(BaseModel):
    """One item to read, and why."""

    model_config = ConfigDict(frozen=True)

    item_id: ItemId
    reason: str
    caveat: str


class PickRun(BaseModel):
    """The journal of the picks of one week."""

    model_config = ConfigDict(frozen=True)

    week: str
    run_id: str
    generated_at: AwareDatetime
    landmarks: tuple[PickedItem, ...] = ()
    picks: tuple[PickedItem, ...]
    passed_over: str
    usage: LLMUsage
    degradations: tuple[str, ...] = ()

    def item_ids(self) -> tuple[ItemId, ...]:
        """Return the chosen items: the landmark ideas, then the picks, best first.

        Returns:
            Their ids.
        """
        return tuple(pick.item_id for pick in (*self.landmarks, *self.picks))


class PastReaction(BaseModel):
    """A reaction of the reader, as the model sees it."""

    model_config = ConfigDict(frozen=True)

    title: str
    opinion: str
    comment: str | None


_OPINIONS = {1: "useful", 0: "already known", -1: "not for me"}


def past_reactions(
    events: Sequence[FeedbackEvent], titles: Mapping[ItemId, str]
) -> tuple[PastReaction, ...]:
    """Turn the feedback into what the model learns the reader's taste from.

    Args:
        events: Every feedback event, oldest first.
        titles: Title of the known items; a reaction to an unknown item is left out.

    Returns:
        The latest reaction to each item, newest first, at most `FEEDBACK_SHOWN`.
    """
    latest = {event.item_id: event for event in events}
    newest = sorted(latest.values(), key=lambda e: (e.at, e.origin), reverse=True)
    known = [event for event in newest if event.item_id in titles]
    return tuple(
        PastReaction(
            title=titles[event.item_id], opinion=_OPINIONS[event.polarity], comment=event.comment
        )
        for event in known[:FEEDBACK_SHOWN]
    )
