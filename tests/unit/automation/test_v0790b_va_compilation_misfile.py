"""0.7.90 (part B): the misfile rule reads the compilation flag under Plex's Various Artists.

Example: a track with an empty album artist and the compilation flag set, filed by
Plex under Various Artists, was reported "misfiled: real_artist_under_various_artists" by
``plex.check``, while 0.7.89's Various Artists rule (``various_artists_tagged``) makes such a
file a Various Artists album's track, so Plex files it correctly. ``misfile_verdict`` now applies
the same rule under Plex's Various Artists (under ``plex_various_artists_tag_authority=enforce``),
and ``plex.misfiled.audit`` reads the flags of the files without an album artist under Various
Artists too. Synthetic MP3 files and in-process fake Plex servers only.
"""

from __future__ import annotations

from tests.unit.automation.test_v0789_va_splits import (  # noqa: F401 - fixtures
    _fresh,
    _item,
    _mp3,
    _World,
    world,
)

from beatneat.application.plex_check import misfile_verdict


def _verdict(**changes: object) -> tuple[bool, str]:
    values: dict[str, object] = {
        "artist": "Artie",
        "album_artist": None,
        "plex_artist": "Various Artists",
        "various_original": False,
        "similarity": 0.6,
        "compilation": True,
        "va_tag_authority": "enforce",
    }
    values.update(changes)
    verdict = misfile_verdict(**values)  # type: ignore[arg-type]
    return verdict.misfiled, verdict.reason


def test_an_empty_album_artist_with_the_flag_is_right_under_various_artists() -> None:
    assert _verdict() == (False, "various_artists_tags")
    # Without the flag (or unread) it is still a real artist's track under Various Artists.
    assert _verdict(compilation=False) == (True, "real_artist_under_various_artists")
    assert _verdict(compilation=None) == (True, "real_artist_under_various_artists")
    # The 0.6.24-0.7.88 rule files such a track under its track artist.
    assert _verdict(va_tag_authority="allow_track_artist") == (
        True,
        "real_artist_under_various_artists",
    )
    # A real album artist (a composer's soundtrack) is that act's album whatever the flag says.
    assert _verdict(album_artist="Alan Menken") == (True, "real_artist_under_various_artists")
    # Under another artist the 0.7.89 verdict stands.
    assert _verdict(plex_artist="Artie") == (True, "va_split")


def test_the_check_and_the_audit_call_it_correctly_filed(world: _World) -> None:  # noqa: F811
    folder = world.music / "Comps" / "Party"
    flagged = _mp3(
        folder / "a.mp3",
        title="A",
        artist="Artie",
        album="Party",
        album_artist=None,
        compilation=True,
    )
    plain = _mp3(folder / "b.mp3", title="B", artist="Bea", album="Party", album_artist=None)
    world.service.scan(roots=[world.music])
    world.plex.artist("21", "Various Artists", guid="plex://artist/various")
    world.plex.album("51", "Party", "21")
    for key, path, title, artist in (("61", flagged, "A", "Artie"), ("62", plain, "B", "Bea")):
        world.plex.track(
            key,
            [world.plex_path(path)],
            title=title,
            album_key="51",
            artist=artist,
            date="1957-01-01",
        )

    result = world.check([flagged, plain])

    flagged_item = _item(result, flagged)
    assert flagged_item["tags"]["compilation"] is True
    assert flagged_item["misfile"]["misfiled"] is False
    assert flagged_item["misfile"]["reason"] == "various_artists_tags"
    assert flagged_item["status"] != "misfiled"
    assert _item(result, plain)["misfile"]["reason"] == "real_artist_under_various_artists"

    audit = world.service.invoke("plex.misfiled.audit", {"artists": ["Various Artists"]})
    listed = {item["path"] for item in audit["items"]}
    assert str(flagged) not in listed
    assert str(plain) in listed
    assert audit["counts"]["compilation_flags_read"] == 2
