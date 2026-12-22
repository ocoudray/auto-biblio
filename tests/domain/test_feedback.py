from urllib.parse import parse_qs, urlsplit

import pytest

from auto_biblio.domain.errors import FeedbackParseError
from auto_biblio.domain.feedback import (
    COMMENT_MARKER,
    COMMENT_MAX,
    Polarity,
    feedback_issue_url,
    parse_issue_comment,
    parse_issue_title,
    parse_issue_week,
)
from auto_biblio.domain.ids import ItemId


@pytest.mark.parametrize(
    ("title", "polarity"),
    [
        ("👍 arxiv:2410.12345", 1),
        ("👎 gh:o/r", -1),
        ("+1 doi:10.1/x", 1),
        (" -1 url:abc ", -1),
        ("🔁 gh:o/r", 0),
        ("0 gh:o/r", 0),
    ],
)
def test_parse_title(title: str, polarity: int) -> None:
    parsed = parse_issue_title(title, "issue#1")
    assert parsed.polarity == polarity
    assert parsed.item_id.split(":")[0] in {"arxiv", "gh", "doi", "url"}


def test_parse_rejects_unknown_prefix() -> None:
    with pytest.raises(FeedbackParseError, match="unknown item id"):
        parse_issue_title("👍 foo:bar", "issue#2")


@pytest.mark.parametrize("title", ["👍 arxiv:1 and more", "great paper", "👍"])
def test_parse_rejects_malformed(title: str) -> None:
    with pytest.raises(FeedbackParseError, match="issue#3"):
        parse_issue_title(title, "issue#3")


def test_parse_week() -> None:
    assert parse_issue_week("some text\nweek: 2026-W41\n") == "2026-W41"


@pytest.mark.parametrize("body", [None, "", "week: soon"])
def test_parse_week_absent(body: str | None) -> None:
    assert parse_issue_week(body) is None


@pytest.mark.parametrize("polarity", [1, 0, -1])
def test_issue_url_roundtrip(polarity: Polarity) -> None:
    url = feedback_issue_url("me/data", ItemId("arxiv:2410.12345"), polarity, "2026-W41")
    assert url.startswith("https://github.com/me/data/issues/new?")
    query = parse_qs(urlsplit(url).query)
    assert query["labels"] == ["feedback"]
    parsed = parse_issue_title(query["title"][0], "issue#9")
    assert parsed.item_id == "arxiv:2410.12345"
    assert parsed.polarity == polarity
    assert parse_issue_comment(query["body"][0]) is None  # nothing written yet
    assert parse_issue_week(query["body"][0]) == "2026-W41"


@pytest.mark.parametrize(
    ("body", "comment"),
    [
        (None, None),
        ("week: 2026-W41", None),
        (f"week: 2026-W41\r\n\r\n{COMMENT_MARKER}\r\n", None),
        (f"week: 2026-W41\n\n{COMMENT_MARKER}\nTrop\n  théorique.\n", "Trop théorique."),
        ("week: 2026-W41\nSans la ligne repère.", "Sans la ligne repère."),
    ],
)
def test_parse_comment(body: str | None, comment: str | None) -> None:
    assert parse_issue_comment(body) == comment


def test_long_comment_is_cut() -> None:
    comment = parse_issue_comment(f"{COMMENT_MARKER}\n{'a' * (COMMENT_MAX + 10)}")
    assert comment == "a" * COMMENT_MAX
