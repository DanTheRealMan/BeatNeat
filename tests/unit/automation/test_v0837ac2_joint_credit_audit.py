"""0.8.37 part AC2, limitation AUD-5: a joint credit against one act is another album artist.

The approved-contradictions audit called "Diana Ross & The Supremes and The Temptations" against
"The Temptations" a spelling difference (one name's words are all within the other's), so it
offered to "correct" a joint album's album artist to one of its acts. Ruling cj makes the joint
credit the album artist of a joint album: the pair is a real album-artist difference.
"""

from __future__ import annotations

from datetime import UTC, datetime

from beatneat.automation.approved_contradiction_operations import _Copy, _reasons

_WHEN = datetime(2026, 11, 1, tzinfo=UTC)


def _copy(index: int, album_artist: str) -> _Copy:
    return _Copy(
        inventory_id=index,
        path=f"M:/Music/Artist/Album/{index:02d} Title.mp3",
        title="I'm Gonna Make You Love Me",
        artist="Diana Ross & The Supremes",
        album="Diana Ross & The Supremes Join The Temptations",
        album_artist=album_artist,
        date="1968-11-08",
        duration=187.0,
        fingerprint=None,
        recording_id=None,
        decided_at=_WHEN,
        kind="written",
    )


def test_a_joint_credit_against_one_of_its_acts_is_another_album_artist() -> None:
    joint = _copy(1, "Diana Ross & The Supremes and The Temptations")
    one_act = _copy(2, "The Temptations")

    assert _reasons(one_act, joint) == ["album_artist"]
    assert _reasons(joint, one_act) == ["album_artist"]


def test_two_spellings_of_one_act_or_of_one_joint_credit_stay_spellings() -> None:
    assert _reasons(_copy(1, "Temptations"), _copy(2, "The Temptations")) == [
        "album_artist_spelling"
    ]
    assert _reasons(
        _copy(3, "Diana Ross and the Supremes"), _copy(4, "Diana Ross & The Supremes")
    ) == ["album_artist_spelling"]
    # A non-act tail is no joint credit: the leader and his orchestra are one act.
    assert _reasons(_copy(5, "Percy Faith"), _copy(6, "Percy Faith and His Orchestra")) == [
        "album_artist_spelling"
    ]
