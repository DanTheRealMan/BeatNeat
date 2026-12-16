"""Personal words count only for untagged files (0.8.x, unreleased; part Y1).

Example: the personal words ("family", "my son", "my daughter", "home
recordings") matched anywhere in a file name or title kept 199 commercial tracks out of research
and identification. ``content_personal_name_words`` = ``untagged_only`` (default) counts them only
for a file with no readable artist and no album; ``always`` restores the old rule; ``off`` never.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from beatneat.application.content_classes import content_policy, personal_recording_reasons
from beatneat.config import UserSettings
from beatneat.domain import content_class as cc

# Commercial tracks (artist, title, file name) the old rule called personal.
COMMERCIAL = (
    (
        "Sly & the Family Stone",
        "Family Affair",
        r"D:\Music\Sly & the Family Stone - Family Affair.mp3",
    ),
    ("Your Band", "Running in the Family", r"D:\Music\Your Band - Running in the Family.mp3"),
    ("Your Artist", "Keep It in the Family", r"D:\Music\Your Artist - Keep It in the Family.mp3"),
    ("Your Artist", "In My Daughter's Eyes", r"D:\Music\Your Artist - In My Daughter's Eyes.mp3"),
    (
        "Your Artist",
        "My Son Calls Another Man Daddy",
        r"D:\Music\Your Artist - My Son Calls Another Man Daddy.mp3",
    ),
    ("The Samples", "Waited Up (Home Recordings)", r"D:\Music\The Samples - Waited Up.mp3"),
)


def _facts(
    path: str, *, artist: str | None = None, title: str | None = None, **tags: str
) -> cc.ContentFacts:
    return cc.ContentFacts(
        path=path,
        artist=artist,
        title=title,
        album=tags.get("album"),
        **{key: value for key, value in tags.items() if key != "album"},
    )


@pytest.mark.parametrize(("artist", "title", "path"), COMMERCIAL)
def test_tagged_commercial_tracks_are_not_personal_under_the_default(
    artist: str, title: str, path: str
) -> None:
    facts = _facts(path, artist=artist, title=title, album="An Album")

    assert cc.personal_markers(facts) == ()
    assert cc.classify(facts).content_class != "personal"
    # The old rule (always) still finds the words.
    assert cc.personal_markers(facts, name_words="always") == ("personal words in the name",)
    assert cc.classify(facts, personal_name_words="always").content_class == "personal"


@pytest.mark.parametrize(
    "path", [r"D:\Music\Family video 2004.mp3", r"D:\Music\Voicemail from Mom.mp3"]
)
def test_untagged_personal_names_stay_personal(path: str) -> None:
    facts = _facts(path)

    markers = cc.personal_markers(facts)
    assert markers == ("personal words in the name of a file without readable tags",)
    assert cc.classify(facts).content_class == "personal"
    # Unreadable tags ("???") count as no tags.
    assert cc.personal_markers(_facts(path, artist="???")) == markers
    # Off: the words never mark a file.
    assert cc.personal_markers(facts, name_words="off") == ()


def test_the_private_groupings_tags_and_folders_mark_a_file_under_every_choice() -> None:
    tagged = _facts(
        r"D:\Music\School report.mp3",
        artist="Personal Recordings",
        title="School report",
        album="Personal Recordings",
        album_artist="Personal Recordings",
    )
    folder = _facts(r"D:\Music\Home Recordings\Song A.mp3", artist="Your Artist", album="Album")
    for choice in ("untagged_only", "always", "off"):
        assert "tagged Personal Recordings" in cc.personal_markers(tagged, name_words=choice)
        assert any(
            marker.startswith("folder") for marker in cc.personal_markers(folder, name_words=choice)
        )


def test_research_and_the_audit_follow_the_setting() -> None:
    record = SimpleNamespace(
        path=COMMERCIAL[0][2],
        title=COMMERCIAL[0][1],
        artist=COMMERCIAL[0][0],
        album="Greatest Hits",
        album_artist=None,
        genre=None,
    )
    untagged = SimpleNamespace(
        path=r"D:\Music\Family video 2004.mp3",
        title=None,
        artist=None,
        album=None,
        album_artist=None,
        genre=None,
    )
    default = personal_recording_reasons(UserSettings())
    assert default is not None
    assert default(record) == () and default(untagged)
    always = personal_recording_reasons(UserSettings(content_personal_name_words="always"))
    assert always is not None and always(record)
    never = personal_recording_reasons(UserSettings(content_personal_name_words="off"))
    assert never is not None and never(untagged) == ()
    assert personal_recording_reasons(UserSettings(content_personal_recordings="off")) is None
    assert content_policy(UserSettings()).personal_name_words == "untagged_only"
    assert UserSettings().content_personal_name_words == "untagged_only"
