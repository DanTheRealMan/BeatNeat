"""0.7.91: rules (bo)-(bt) (third set), each the
default of a setting.

Synthetic MusicBrainz data shaped like real library examples: Shirley Bassey's "Goldfinger" (bo),
Melanie B's "Word Up" (bp), "Bali Ha'i" on a studio cast album (bq), Roxy Music's "Lover" (br),
"Der Kommissar (Long Version)" (bs) and the Hallelujah Chorus (bt). No provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.application.test_v0784_curation_rules import (
    _Catalog,
    _recording,
    _release,
    _research,
)
from tests.unit.application.test_v0791_curation_rules import (
    _copy,
    _fingerprint,
    _research_file,
    _research_full,
)

from beatneat.application.deep_research_service import (
    _is_title_song,
    curation_rules_0791_may_change,
)
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    CLASSICAL_VA_COPY_HOLD_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    EDIT_B_SIDE_PARENT_MARKER,
    FILM_COMPOSER_SOUNDTRACK_MARKER,
    LONG_VERSION_FIRST_RELEASE_MARKER,
    SOUNDTRACK_EDIT_SINGLE_MARKER,
    STUDIO_CAST_ALBUM_MARKER,
    TITLE_SONG_SOUNDTRACK_MARKER,
    AlbumChoicePolicy,
)
from beatneat.application.written_twin import (
    WrittenTwin,
    WrittenTwinValues,
    written_twin_rule_conflicts,
)
from beatneat.config import UserSettings
from beatneat.domain.curation_rules_0791 import is_classical_excerpt, names_long_version


def test_the_settings_and_the_research_stamp() -> None:
    settings = UserSettings()
    defaults = {
        "album_choice_title_song_soundtrack": "various_artists",
        "album_choice_soundtrack_edit_single": "single",
        "album_choice_studio_cast_album": "various_artists",
        "album_choice_edit_b_side_parent": "b_side_single",
        "album_choice_long_version": "first_release",
        "album_choice_classical_va_copy": "hold_until_original",
    }
    assert {field: getattr(settings, field) for field in defaults} == defaults
    fields = {
        "title_song_soundtrack",
        "soundtrack_edit_single",
        "studio_cast_album",
        "edit_b_side_parent",
        "long_version",
        "classical_va_copy",
    }
    assert fields <= set(ALBUM_CHOICE_RESEARCH_FIELDS)
    for field, value in (
        ("title_song_soundtrack", "composer"),
        ("soundtrack_edit_single", "soundtrack"),
        ("studio_cast_album", "release_credit"),
        ("edit_b_side_parent", "soundtrack"),
        ("long_version", "research_order"),
        ("classical_va_copy", "keep_with_copy"),
    ):
        changed = AlbumChoicePolicy(**{field: value})  # type: ignore[arg-type]
        assert changed.research_stamp != DEFAULT_ALBUM_CHOICE_POLICY.research_stamp, field


# ---- ruling bo: a pop title song on a composer's soundtrack is Various Artists -------------------


def _goldfinger(*, own_single: bool = True, title: str = "Goldfinger") -> _Catalog:
    releases = [
        _release(
            "Goldfinger (Original Motion Picture Soundtrack)", "1964-09-21", "Soundtrack",
            credit="John Barry", group="group-goldfinger-ost",
        ),
    ]  # fmt: skip
    if own_single:
        releases.append(_release(title, "1964-10-01", primary="Single", credit="Shirley Bassey"))
    return _Catalog(_recording(40, title, "Shirley Bassey", *releases))


def _research_goldfinger(catalog: _Catalog, policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research(
        catalog, title="Goldfinger", artist="Shirley Bassey", album="Best of Bond",
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bo_a_title_song_takes_various_artists() -> None:
    candidates = _research_goldfinger(_goldfinger())

    soundtrack = next(item for item in candidates if "Soundtrack" in (item.album or ""))
    assert soundtrack.album_artist == "Various Artists"
    assert TITLE_SONG_SOUNDTRACK_MARKER in soundtrack.query_summary
    assert FILM_COMPOSER_SOUNDTRACK_MARKER not in soundtrack.query_summary


def test_ruling_bo_the_composer_as_before_and_a_film_musicals_songs() -> None:
    composer = _research_goldfinger(
        _goldfinger(), AlbumChoicePolicy(title_song_soundtrack="composer")
    )
    soundtrack = next(item for item in composer if "Soundtrack" in (item.album or ""))
    assert soundtrack.album_artist == "John Barry"
    assert TITLE_SONG_SOUNDTRACK_MARKER not in soundtrack.query_summary
    # Sung only on the soundtrack (no release of the performer's own): ruling l's composer.
    musical = _research_goldfinger(_goldfinger(own_single=False))
    only = next(item for item in musical if "Soundtrack" in (item.album or ""))
    assert only.album_artist == "John Barry"
    assert TITLE_SONG_SOUNDTRACK_MARKER not in only.query_summary


def test_ruling_bo_a_james_bond_theme_is_a_title_song() -> None:
    soundtrack = _release(
        "The Spy Who Loved Me", "1977-07-07", "Soundtrack", credit="Marvin Hamlisch",
        group="group-spy",
    )  # fmt: skip
    single = _release("Nobody Does It Better", "1977-07-01", primary="Single", credit="Carly Simon")
    theme = _recording(41, "Nobody Does It Better", "Carly Simon", soundtrack, single)
    assert _is_title_song(theme, soundtrack)
    other = _release("Sunrise", "1980", "Soundtrack", credit="Composer", group="group-sunrise")
    song = _recording(42, "Morning", "Singer", other, _release("Morning", "1980", credit="Singer"))
    assert not _is_title_song(song, other)


# ---- ruling bp: a soundtrack of edits leaves the full version to the single ----------------------


def _word_up() -> _Catalog:
    return _Catalog(
        _recording(
            50, "Word Up", "Melanie B",
            _release("Word Up", "1999-06", primary="Single", credit="Melanie B",
                     group="group-word-up"),
            duration_ms=240_000,
        ),
        _recording(
            51, "Word Up", "Melanie B",
            _release(
                "Austin Powers: The Spy Who Shagged Me", "1999-06", "Soundtrack",
                credit="Various Artists", group="group-austin-powers",
            ),
            duration_ms=215_000,
        ),
    )  # fmt: skip


def _research_word_up(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research_file(
        _word_up(), title="Word Up", artist="Melanie B", album="Hits 99", duration=240.0,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bp_the_full_version_takes_the_single() -> None:
    candidates = _research_word_up()

    first = candidates[0]
    assert first.album in {"Word Up", "Word Up (single)"}
    assert SOUNDTRACK_EDIT_SINGLE_MARKER in first.query_summary


def test_ruling_bp_soundtrack_keeps_ruling_al() -> None:
    candidates = _research_word_up(AlbumChoicePolicy(soundtrack_edit_single="soundtrack"))

    assert all(SOUNDTRACK_EDIT_SINGLE_MARKER not in item.query_summary for item in candidates)


# ---- ruling bq: a studio-cast album is Various Artists -------------------------------------------


def _bali_hai(disambiguation: str = "1986 studio cast") -> _Catalog:
    album = replace(
        _release("South Pacific", "1986", credit="Kiri Te Kanawa", group="group-sp-studio"),
        disambiguation=disambiguation,
    )
    return _Catalog(_recording(60, "Bali Ha'i", "Kiri Te Kanawa", album))


def test_ruling_bq_a_studio_cast_album_takes_various_artists() -> None:
    candidates = _research(
        _bali_hai(), title="Bali Ha'i", artist="Kiri Te Kanawa", album="Show Tunes"
    )

    first = candidates[0]
    assert first.album == "South Pacific"
    assert first.album_artist == "Various Artists"
    assert STUDIO_CAST_ALBUM_MARKER in first.query_summary


def test_ruling_bq_its_own_credit_and_an_ordinary_album() -> None:
    credited = _research(
        _bali_hai(), title="Bali Ha'i", artist="Kiri Te Kanawa", album="Show Tunes",
        policy=AlbumChoicePolicy(studio_cast_album="release_credit"),
    )  # fmt: skip
    assert credited[0].album_artist != "Various Artists"
    assert STUDIO_CAST_ALBUM_MARKER not in credited[0].query_summary
    plain = _research(
        _bali_hai(disambiguation=""), title="Bali Ha'i", artist="Kiri Te Kanawa",
        album="Show Tunes",
    )  # fmt: skip
    assert STUDIO_CAST_ALBUM_MARKER not in plain[0].query_summary


# ---- ruling br: a soundtrack edit takes its full take's B-side single ----------------------------


def _lover() -> _Catalog:
    return _Catalog(
        _recording(
            70, "Lover", "Roxy Music",
            _release("Jealous Guy", "1981-02", primary="Single", credit="Roxy Music",
                     group="group-jealous-guy"),
            duration_ms=270_000,
        ),
        _recording(
            71, "Lover", "Roxy Music",
            _release("Film Soundtrack", "1990-05", "Soundtrack", credit="Various Artists",
                     group="group-film-ost"),
            duration_ms=225_000,
        ),
    )  # fmt: skip


def _research_lover(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    return _research_file(
        _lover(), title="Lover", artist="Roxy Music", album="Film Soundtrack", duration=225.0,
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_br_a_soundtrack_edit_takes_the_b_side_single() -> None:
    candidates = _research_lover()

    first = candidates[0]
    assert first.album == "Jealous Guy"
    assert EDIT_B_SIDE_PARENT_MARKER in first.query_summary


def test_ruling_br_soundtrack_keeps_research_s_answer() -> None:
    candidates = _research_lover(AlbumChoicePolicy(edit_b_side_parent="soundtrack"))

    assert candidates[0].album == "Film Soundtrack"
    assert all(EDIT_B_SIDE_PARENT_MARKER not in item.query_summary for item in candidates)


# ---- ruling bs: a long version takes its first release -------------------------------------------


def _kommissar(single: bool = False) -> _Catalog:
    long_releases = [
        _release("Maxi Hits 83", "1983-05", "Compilation", credit="Various Artists",
                 group="group-maxi-hits"),
    ]  # fmt: skip
    if single:
        long_releases.append(
            _release("Der Kommissar", "1983-08", primary="Single", credit="Falco",
                     group="group-kommissar-12")
        )  # fmt: skip
    return _Catalog(
        _recording(
            80, "Der Kommissar", "Falco",
            _release("Einzelhaft", "1982-10", credit="Falco", group="group-einzelhaft"),
            duration_ms=230_000,
        ),
        _recording(81, "Der Kommissar (Long Version)", "Falco", *long_releases,
                   duration_ms=380_000),
    )  # fmt: skip


def _research_kommissar(
    catalog: _Catalog, policy: AlbumChoicePolicy | None = None, title: str | None = None
) -> list[Any]:
    return _research_file(
        catalog, title=title or "Der Kommissar (Long Version)", artist="Falco",
        album="80s Club", duration=380.0, policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bs_a_long_version_takes_the_compilation_it_first_appeared_on() -> None:
    candidates = _research_kommissar(_kommissar())

    first = candidates[0]
    assert first.album == "Maxi Hits 83"
    assert LONG_VERSION_FIRST_RELEASE_MARKER in first.query_summary


def test_ruling_bs_or_the_single_it_was_released_as() -> None:
    candidates = _research_kommissar(_kommissar(single=True))

    first = candidates[0]
    assert first.album == "Der Kommissar"
    assert LONG_VERSION_FIRST_RELEASE_MARKER in first.query_summary


def test_ruling_bs_research_order_and_no_long_version() -> None:
    kept = _research_kommissar(_kommissar(), AlbumChoicePolicy(long_version="research_order"))
    assert all(LONG_VERSION_FIRST_RELEASE_MARKER not in item.query_summary for item in kept)
    assert names_long_version("Der Kommissar (Long Version)")
    assert names_long_version('Relax (12" Version)')
    assert not names_long_version("Long Train Runnin'")
    assert not names_long_version("Song (Extended Mix)")


# ---- ruling bt: a classical excerpt held only by a VA copy waits for its original ----------------


def test_is_classical_excerpt() -> None:
    assert is_classical_excerpt("Hallelujah Chorus", "Mormon Tabernacle Choir")
    assert is_classical_excerpt("Messiah, HWV 56: Hallelujah", "London Symphony Orchestra")
    assert is_classical_excerpt("Symphony No. 5", None, "Classical")
    assert not is_classical_excerpt("Hallelujah", "Jeff Buckley")
    assert not is_classical_excerpt("Suite: Judy Blue Eyes", "Crosby, Stills & Nash")


def _twin(album_artist: str | None, title: str = "Hallelujah Chorus") -> WrittenTwin:
    values = WrittenTwinValues(
        title=title, artist="Mormon Tabernacle Choir", album="Classical Favourites",
        album_artist=album_artist, date="1990", genre=None, composer=None, producer=None,
        publisher=None, track_number=1, track_total=12, disc_number=None, disc_total=None,
    )  # fmt: skip
    return SimpleNamespace(values=values, release=None)  # type: ignore[return-value]


def test_ruling_bt_a_classical_twin_on_a_va_set_is_not_carried() -> None:
    rules = {item.rule for item in written_twin_rule_conflicts(_twin("Various Artists"))}
    assert "classical_va_excerpt" in rules
    kept = written_twin_rule_conflicts(_twin("Various Artists"), classical_va_copy="keep_with_copy")
    assert "classical_va_excerpt" not in {item.rule for item in kept}
    assert "classical_va_excerpt" not in {
        item.rule for item in written_twin_rule_conflicts(_twin("Mormon Tabernacle Choir"))
    }
    assert "classical_va_excerpt" not in {
        item.rule for item in written_twin_rule_conflicts(_twin("Various Artists", "Lady"))
    }


def _choir() -> _Catalog:
    return _Catalog(
        _recording(
            90, "Hallelujah Chorus", "Mormon Tabernacle Choir",
            _release("Classical Favourites", "1990", "Compilation", credit="Various Artists",
                     group="group-classical-favourites"),
        )
    )  # fmt: skip


def _research_choir(policy: AlbumChoicePolicy | None = None) -> tuple[list[Any], str]:
    return _research_full(
        _choir(), title="Hallelujah Chorus", artist="Mormon Tabernacle Choir",
        album="Classical Favourites", fingerprint=_fingerprint(7),
        copies=(
            _copy(
                "Classical Favourites", album_artist="Various Artists", print_seed=7,
                artist="Mormon Tabernacle Choir", title="Hallelujah Chorus", date="1990",
            ),
        ),
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_bt_a_classical_excerpt_on_a_va_copy_is_held() -> None:
    candidates, summary = _research_choir()

    assert candidates
    assert CLASSICAL_VA_COPY_HOLD_MARKER in candidates[0].query_summary
    assert "(Classical excerpt on a VA copy)" in summary
    kept, _summary = _research_choir(AlbumChoicePolicy(classical_va_copy="keep_with_copy"))
    assert all(CLASSICAL_VA_COPY_HOLD_MARKER not in item.query_summary for item in kept)


# ---- resolver 36 ---------------------------------------------------------------------------------


def _saved(**values: Any) -> Any:
    base = {
        "provider": "musicbrainz-deep-research",
        "provider_release_id": "release-1",
        "title": "Goldfinger",
        "artist": "Shirley Bassey",
        "album": "Goldfinger (Original Motion Picture Soundtrack)",
        "album_artist": "John Barry",
        "rank": 1,
        "query_summary": f"Deep Research; {FILM_COMPOSER_SOUNDTRACK_MARKER}.",
        "release_date": "1964",
        "original_release_date": "1964",
        "release_track_number": None,
    }
    return SimpleNamespace(**{**base, **values})


@pytest.mark.parametrize(
    ("saved", "record", "changes"),
    [
        (_saved(), None, True),
        (_saved(title="Morning", album="Sunrise"), None, False),
        (
            _saved(query_summary="Deep Research.", title="Der Kommissar", album="Einzelhaft"),
            SimpleNamespace(
                title="Der Kommissar (Long Version)", path=Path("C:/m/Falco.mp3"), artist="Falco"
            ),
            True,
        ),
        (
            _saved(
                provider="library-copy", title="Hallelujah Chorus", album="Classical Favourites",
                album_artist="Various Artists", query_summary="Library copy.",
            ),
            SimpleNamespace(
                title="Hallelujah Chorus", path=Path("C:/m/x.mp3"),
                artist="Mormon Tabernacle Choir", genre=None,
            ),
            True,
        ),
    ],
)  # fmt: skip
def test_resolver_36_researches_the_runs_the_third_set_changes(
    saved: Any, record: Any, changes: bool
) -> None:
    assert curation_rules_0791_may_change([saved], record) is changes


# ---- the post-research steps of rulings br and bs, built from release chronology -----------------


def _inventory_of(title: str, artist: str, seconds: float) -> Any:
    return SimpleNamespace(
        title=title,
        artist=artist,
        path=Path(f"C:/Music/{artist} - {title}.mp3"),
        duration_seconds=seconds,
        fingerprint_duration_seconds=None,
        header_duration_seconds=None,
    )


def _soundtrack_lead(title: str, artist: str) -> Any:
    from tests.unit.application.test_v0784_curation_rules import _NOW

    from beatneat.application.release_policy import VA_ORIGINAL_MARKER
    from beatneat.domain.identification import CandidateProposal

    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-ost",
        provider_release_id="release-ost",
        title=title,
        artist=artist,
        album="Film Soundtrack",
        release_group_id="group-film-ost",
        release_date="1990-05",
        original_release_date="1990-05",
        edition="US · Official",
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary=f"Deep Research; {VA_ORIGINAL_MARKER}. Human review remains required.",
        retrieved_at=_NOW,
        recording_confidence_score=0.9,
        release_confidence_score=0.45,
        album_artist="Various Artists",
    )


def test_ruling_br_builds_the_b_side_single_over_a_soundtrack_lead() -> None:
    from beatneat.application.deep_research_service import (
        _review_queue_score,
        _with_edit_b_side_parent,
    )

    full_take = _recording(
        72, "Lover", "Roxy Music",
        _release("Jealous Guy", "1981-02", primary="Single", credit="Roxy Music",
                 group="group-jealous-guy-2"),
        _release("The Best of Roxy Music", "2001", "Compilation", credit="Roxy Music"),
        duration_ms=270_000,
    )  # fmt: skip
    lead = _soundtrack_lead("Lover", "Roxy Music")
    first, second = _with_edit_b_side_parent(
        _inventory_of("Lover", "Roxy Music", 225.0), (lead,), [(full_take, None, None, 1.0)]
    )
    assert (first.album, first.album_artist) == ("Jealous Guy", None)
    assert EDIT_B_SIDE_PARENT_MARKER in first.query_summary
    assert first.provider_recording_id == full_take.recording_id
    assert (first.rank, second.rank) == (1, 2)
    assert _review_queue_score(first) > _review_queue_score(second)
    # The file as long as the take is no edit: nothing changes.
    assert _with_edit_b_side_parent(
        _inventory_of("Lover", "Roxy Music", 270.0), (lead,), [(full_take, None, None, 1.0)]
    ) == (lead,)


def test_ruling_bs_builds_the_compilation_when_research_lacks_it() -> None:
    from beatneat.application.deep_research_service import _with_long_version_first_release

    long_take = _recording(
        82, "Der Kommissar (Long Version)", "Falco",
        _release("Maxi Hits 83", "1983-05", "Compilation", credit="Various Artists",
                 group="group-maxi-hits-2"),
        duration_ms=380_000,
    )  # fmt: skip
    lead = replace(
        _soundtrack_lead("Der Kommissar (Long Version)", "Falco"),
        album="Einzelhaft",
        album_artist=None,
        query_summary="Deep Research. Human review remains required.",
    )
    first, second = _with_long_version_first_release(
        _inventory_of("Der Kommissar (Long Version)", "Falco", 380.0),
        (lead,),
        [(long_take, None, None, 1.0)],
    )
    assert (first.album, first.album_artist) == ("Maxi Hits 83", "Various Artists")
    assert LONG_VERSION_FIRST_RELEASE_MARKER in first.query_summary
    assert second.album == "Einzelhaft"
