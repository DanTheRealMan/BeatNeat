"""0.7.96 part A: rules (cv)-(dg) (ninth set) in research.

Each ruling is the default of a setting: the length and fingerprint win over the tags, folder and
file name (cv); a long version's same-year LP (cw); a remix-titled closest album version (cx); an
independent debut is the original album (da); a soundtrack song an album added only on a reissue
keeps the soundtrack (db); an outtake on a remaster takes the original album's date (dc); the
title printed on the original edition (de); MusicBrainz's date only when it looks right (df); a
single in its composer soundtrack's month (dg). Synthetic MusicBrainz data only.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tests.unit.application.test_v0784_curation_rules import (
    _NOW,
    _Catalog,
    _proposal,
    _recording,
    _release,
    _research,
)
from tests.unit.application.test_v0791_curation_rules import _research_full
from tests.unit.application.test_v0792_curation_rules import _prints

from beatneat.application.deep_research_service import (
    _catalog_evidence_tier,
    _implausible_musicbrainz_date,
    curation_rules_0796_may_change,
)
from beatneat.application.ninth_set_rulings import (
    _independent_debut,
    _printed_titles,
    _remaster_outtake_date,
    names_outtake,
)
from beatneat.application.release_policy import (
    BONUS_EDITION_TRACK_MARKER,
    DATE_SOURCE_ORDER_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    IDENTITY_CONFLICT_FINGERPRINT_MARKER,
    IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER,
    INDEPENDENT_DEBUT_ALBUM_MARKER,
    LENGTH_FINGERPRINT_IDENTITY_MARKER,
    LONG_VERSION_FIRST_RELEASE_MARKER,
    LONG_VERSION_LP_MARKER,
    MACHINE_RENAMED_FILE_NAME_MARKER,
    MAJOR_LABEL_ALBUM_MARKER,
    NEAR_MATCH_REMIX_TITLE_MARKER,
    PRINTED_TITLE_MARKER,
    REISSUE_SOUNDTRACK_SONG_MARKER,
    REMASTER_OUTTAKE_DATE_MARKER,
    SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER,
    SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch


def _policy(**changes: Any) -> AlbumChoicePolicy:
    return replace(DEFAULT_ALBUM_CHOICE_POLICY, **changes)


# ---- ruling cv: the length and the fingerprint over the tags -------------------------------------

_SCHISM = "11111111-0000-4000-8784-000000000100"


def _schism() -> _Catalog:
    return _Catalog(
        _recording(
            100, "Schism", "Tool",
            _release("Lateralus", "2001-05-15", credit="Tool", group="group-lateralus"),
        ),
        _recording(
            101, "Other Song", "Other Act",
            _release("Other Album", "1999-03-01", credit="Other Act", group="group-other"),
        ),
    )  # fmt: skip


def _research_schism(policy: AlbumChoicePolicy) -> tuple[list[Any], str]:
    return _research_full(
        _schism(), title="Other Song", artist="Other Act", album="Other Album",
        album_artist="Other Act", file_name="track01.mp3", leads=((0.95, (_SCHISM,)),),
        policy=policy,
    )  # fmt: skip


def test_ruling_cv_a_fingerprint_and_length_match_lead_without_a_hold() -> None:
    """The AcoustID match (0.95) runs as long as the file: the fingerprint's song leads."""

    candidates, summary = _research_schism(DEFAULT_ALBUM_CHOICE_POLICY)

    assert candidates[0].title == "Schism"
    assert LENGTH_FINGERPRINT_IDENTITY_MARKER in candidates[0].query_summary
    assert all(
        IDENTITY_CONFLICT_FINGERPRINT_MARKER not in item.query_summary for item in candidates
    )
    assert "(Length and fingerprint over tags)" in summary

    held, _summary = _research_schism(_policy(length_fingerprint_identity="tags_and_folder"))
    assert all(IDENTITY_CONFLICT_FINGERPRINT_MARKER in item.query_summary for item in held)


def _taylor_hicks() -> _Catalog:
    """Ruling bb's catalog with "The Distance" as long as the file (4:00)."""

    return _Catalog(
        _recording(
            30, "The Distance", "Taylor Hicks",
            _release("The Distance", "2009-03-10", credit="Taylor Hicks", group="group-distance"),
        ),
        _recording(
            31, "Do I Make You Proud", "Taylor Hicks",
            _release(
                "Taylor Hicks", "2006-12-12", credit="Taylor Hicks", group="group-taylor-hicks",
            ),
        ),
    )  # fmt: skip


def test_ruling_cv_refines_bb_when_the_length_confirms_the_file_name() -> None:
    """Taylor Hicks: a chart folder and the tags name "Do I Make You Proud", the file name and the
    AcoustID match "The Distance"; with the match's length equal to the file's, the fingerprint
    and length win (cv) and bb's tags-and-folder rule does not apply."""

    candidates, summary = _research_full(
        _taylor_hicks(), title="Do I Make You Proud", artist="Taylor Hicks",
        album="Hot 100 of 2006", file_name="Taylor Hicks - The Distance.mp3",
        folder="Billboard Hot 100 2006", date="2006",
        leads=((0.99, ("11111111-0000-4000-8784-000000000030",)),),
    )  # fmt: skip

    assert all(MACHINE_RENAMED_FILE_NAME_MARKER not in item.query_summary for item in candidates)
    distance = [item for item in candidates if item.title == "The Distance"]
    assert distance and LENGTH_FINGERPRINT_IDENTITY_MARKER in distance[0].query_summary
    assert "Length and fingerprint over tags" in summary

    renamed, _summary = _research_full(
        _taylor_hicks(), title="Do I Make You Proud", artist="Taylor Hicks",
        album="Hot 100 of 2006", file_name="Taylor Hicks - The Distance.mp3",
        folder="Billboard Hot 100 2006", date="2006",
        leads=((0.99, ("11111111-0000-4000-8784-000000000030",)),),
        policy=_policy(length_fingerprint_identity="tags_and_folder"),
    )  # fmt: skip
    assert all(MACHINE_RENAMED_FILE_NAME_MARKER in item.query_summary for item in renamed)


# ---- ruling cw: a long version on the same-year LP and a 12-inch ---------------------------------


def _kommissar() -> _Catalog:
    return _Catalog(
        _recording(
            200, "Der Kommissar (Long Version)", "After the Fire",
            _release("ATF", "1982-09", credit="After the Fire", group="group-atf"),
            _release(
                "Der Kommissar", "1982-11", primary="Single", credit="After the Fire",
                group="group-12-inch",
            ),
        ),
    )  # fmt: skip


def test_ruling_cw_the_lp_of_the_12_inch_year_leads() -> None:
    candidates = _research(
        _kommissar(), title="Der Kommissar (Long Version)", artist="After the Fire",
        album="80s Hits", album_artist=VARIOUS_ARTISTS,
    )  # fmt: skip

    assert candidates[0].album == "ATF"
    assert LONG_VERSION_LP_MARKER in candidates[0].query_summary

    single = _research(
        _kommissar(), title="Der Kommissar (Long Version)", artist="After the Fire",
        album="80s Hits", album_artist=VARIOUS_ARTISTS,
        policy=_policy(long_version_lp="twelve_inch"),
    )  # fmt: skip
    assert single[0].album == "Der Kommissar"
    assert LONG_VERSION_FIRST_RELEASE_MARKER in single[0].query_summary


# ---- ruling cx: ruling bu with a remix-titled album version --------------------------------------


def _research_fuel(policy: AlbumChoicePolicy | None = None) -> tuple[list[Any], str]:
    soundtrack = _release(
        "Daredevil: The Album", "2003-02-04", "Soundtrack", credit="Various Artists",
        group="group-daredevil",
    )  # fmt: skip
    catalog = _Catalog(_recording(300, "Won't Back Down", "Fuel", soundtrack, duration_ms=246_000))
    file_print, near_print = _prints(31, 0.2)
    copy = {
        "artist": "Fuel",
        "title": "Won't Back Down (Remix)",
        "album": "Natural Selection",
        "album_artist": "Fuel",
        "date": "2003-09-16",
        "fingerprint": near_print,
    }
    return _research_full(
        catalog, title="Won't Back Down", artist="Fuel", album="Daredevil: The Album",
        seconds=246.0, fingerprint=file_print,
        leads=((0.95, ("11111111-0000-4000-8784-000000000300",)),), copies=(copy,),
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip


def test_ruling_cx_a_remix_titled_album_version_still_takes_the_mix() -> None:
    candidates, summary = _research_fuel()

    first = candidates[0]
    assert first.album == "Natural Selection"
    assert NEAR_MATCH_REMIX_TITLE_MARKER in first.query_summary
    assert "(Soundtrack mix close to the album version)" in summary

    passed, _summary = _research_fuel(_policy(near_match_remix_title="not_remix"))
    assert passed[0].album == "Daredevil: The Album"


# ---- ruling da: an independent debut later replaced ----------------------------------------------


def _edition(group: str, date: str, titles: tuple[str, ...]) -> MusicBrainzEdition:
    return MusicBrainzEdition(
        f"edition-{group}",
        date,
        "US",
        1,
        tuple(
            MusicBrainzEditionTrack(1, len(titles), index, title, f"rec-{group}-{index}")
            for index, title in enumerate(titles, start=1)
        ),
    )


class _Service:
    """What the ninth-set rules read of research: the policy and the edition browse."""

    def __init__(self, policy: AlbumChoicePolicy, catalog: _Catalog | None = None) -> None:
        self._policy = policy
        self._musicbrainz = catalog or _Catalog()

    def _musicbrainz_call(self, reader: Any, *args: Any, **kwargs: Any) -> Any:
        return reader(*args, **kwargs)


def _vanilla_ice() -> tuple[_Catalog, MusicBrainzRecording, Any, Any]:
    hooked = _release("Hooked", "1989", credit="Vanilla Ice", group="group-hooked")
    extreme = _release("To the Extreme", "1990-09-01", credit="Vanilla Ice", group="group-extreme")
    songs = ("Ice Ice Baby", "Play That Funky Music", "Dancin'", "It's a Party")
    catalog = _Catalog(
        editions={
            "group-hooked": (_edition("group-hooked", "1989", songs),),
            "group-extreme": (
                _edition("group-extreme", "1990-09-01", (*songs, "Stop That Train")),
            ),
        }
    )
    recording = _recording(400, "Ice Ice Baby", "Vanilla Ice", hooked, extreme)
    return catalog, recording, hooked, extreme


def _inventory(title: str, artist: str) -> Any:
    return SimpleNamespace(
        id=1, title=title, artist=artist, path=Path(f"{artist} - {title}.mp3"), album="Hits",
        album_artist="Various Artists", duration_seconds=240.0,
        fingerprint_duration_seconds=None, header_duration_seconds=None,
    )  # fmt: skip


def test_ruling_da_the_independent_debut_counts_as_the_original_album() -> None:
    catalog, recording, hooked, extreme = _vanilla_ice()
    lead = _proposal(
        "To the Extreme", "1990-09-01", title="Ice Ice Baby", artist="Vanilla Ice",
        group="group-extreme", recording=recording.recording_id, release_id=extreme.release_id,
    )  # fmt: skip
    recordings = ((recording, None, None, 1.0),)
    inventory = _inventory("Ice Ice Baby", "Vanilla Ice")

    proposals, note = _independent_debut(
        _Service(DEFAULT_ALBUM_CHOICE_POLICY, catalog),  # type: ignore[arg-type]
        inventory, (lead,), recordings,  # type: ignore[arg-type]
    )  # fmt: skip

    assert proposals[0].album == "Hooked"
    assert INDEPENDENT_DEBUT_ALBUM_MARKER in proposals[0].query_summary
    assert note is not None and "(Independent debut replaced later)" in note

    debut = _proposal(
        "Hooked", "1989", title="Ice Ice Baby", artist="Vanilla Ice", group="group-hooked",
        recording=recording.recording_id, release_id=hooked.release_id,
    )  # fmt: skip
    major, _note = _independent_debut(
        _Service(_policy(independent_debut="major_label_album"), catalog),  # type: ignore[arg-type]
        inventory, (debut,), recordings,  # type: ignore[arg-type]
    )  # fmt: skip
    assert major[0].album == "To the Extreme"
    assert MAJOR_LABEL_ALBUM_MARKER in major[0].query_summary


def test_ruling_da_needs_the_same_recordings() -> None:
    catalog, recording, _hooked, extreme = _vanilla_ice()
    catalog.editions["group-extreme"] = (
        _edition("group-extreme", "1990-09-01", ("Other", "Songs", "Entirely", "New")),
    )
    lead = _proposal(
        "To the Extreme", "1990-09-01", title="Ice Ice Baby", artist="Vanilla Ice",
        group="group-extreme", recording=recording.recording_id, release_id=extreme.release_id,
    )  # fmt: skip

    proposals, note = _independent_debut(
        _Service(DEFAULT_ALBUM_CHOICE_POLICY, catalog),  # type: ignore[arg-type]
        _inventory("Ice Ice Baby", "Vanilla Ice"), (lead,),  # type: ignore[arg-type]
        ((recording, None, None, 1.0),),  # type: ignore[arg-type]
    )  # fmt: skip
    assert proposals == (lead,) and note is None


# ---- ruling db: a soundtrack song an album added only on a reissue -------------------------------


def _end_of_the_road(*, single_date: str = "1992-08-04") -> _Catalog:
    return _Catalog(
        _recording(
            500, "End of the Road", "Boyz II Men",
            _release(
                "Boomerang", "1992-06-30", "Soundtrack", credit=VARIOUS_ARTISTS,
                group="group-boomerang",
            ),
            _release(
                "Cooleyhighharmony", "1993-08-17", credit="Boyz II Men",
                group="group-cooley", group_date="1991-04-30",
            ),
            _release(
                "End of the Road", single_date, primary="Single", credit="Boyz II Men",
                group="group-eotr",
            ),
        ),
    )  # fmt: skip


def test_ruling_db_the_soundtrack_stays_over_the_reissue() -> None:
    candidates = _research(
        _end_of_the_road(), title="End of the Road", artist="Boyz II Men",
        album="Slow Jams", album_artist=VARIOUS_ARTISTS,
    )  # fmt: skip

    assert candidates[0].album == "Boomerang"
    assert REISSUE_SOUNDTRACK_SONG_MARKER in candidates[0].query_summary

    reissue = _research(
        _end_of_the_road(), title="End of the Road", artist="Boyz II Men",
        album="Slow Jams", album_artist=VARIOUS_ARTISTS,
        policy=_policy(reissue_soundtrack_song="reissue_album"),
    )  # fmt: skip
    assert reissue[0].album == "Cooleyhighharmony"


# ---- ruling dc: an outtake first released on a remaster ------------------------------------------


def test_ruling_dc_an_outtake_takes_the_original_albums_date() -> None:
    assert names_outtake("Day of the Eagle (outtake 2)")
    assert not names_outtake("Day of the Eagle")
    remaster = _release(
        "Bridge of Sighs (Remastered)", "2007-03-26", credit="Robin Trower",
        group="group-bos", group_date="1974-04",
    )  # fmt: skip
    recording = _recording(600, "Day of the Eagle (outtake 2)", "Robin Trower", remaster)
    proposal = _proposal(
        "Bridge of Sighs (Remastered)", "2007-03-26",
        "Deep Research used tags; " + BONUS_EDITION_TRACK_MARKER + ". Human review remains.",
        title="Day of the Eagle (outtake 2)", artist="Robin Trower", group="group-bos",
        recording=recording.recording_id, release_id=remaster.release_id,
    )  # fmt: skip
    inventory = _inventory("Day of the Eagle (outtake 2)", "Robin Trower")

    proposals, note = _remaster_outtake_date(
        _Service(DEFAULT_ALBUM_CHOICE_POLICY),  # type: ignore[arg-type]
        inventory, (proposal,), ((recording, None, None, 1.0),),  # type: ignore[arg-type]
    )  # fmt: skip

    first = proposals[0]
    assert first.album == "Bridge of Sighs"
    assert first.original_release_date == "1974-04"
    assert REMASTER_OUTTAKE_DATE_MARKER in first.query_summary
    assert BONUS_EDITION_TRACK_MARKER not in first.query_summary
    assert note is not None and "(Outtake on a remaster)" in note

    kept, _note = _remaster_outtake_date(
        _Service(_policy(remaster_outtake_date="edition_date")),  # type: ignore[arg-type]
        inventory, (proposal,), ((recording, None, None, 1.0),),  # type: ignore[arg-type]
    )  # fmt: skip
    assert kept[0].original_release_date == "2007-03-26"


# ---- ruling de: the title printed on the original edition ----------------------------------------


def test_ruling_de_printed_titles() -> None:
    greek = _release("ΚΕΦΑΛΗΞΘ", "1992-07-14", credit="Ministry", group="group-psalm",
                     group_title="Psalm 69")  # fmt: skip
    uk = replace(
        _release("Bridge of Spies", "1987-02-23", credit="T'Pau", group="group-bos-tpau"),
        country="GB",
    )
    europe = replace(
        _release("Bridge of Spies", "1987-03", credit="T'Pau", group="group-bos-tpau"),
        country="DE",
    )
    us = _release("T'Pau", "1987-06", credit="T'Pau", group="group-bos-tpau",
                  group_title="Bridge of Spies")  # fmt: skip
    recordings = (
        (_recording(700, "Jesus Built My Hotrod", "Ministry", greek), None, None, 1.0),
        (_recording(701, "China in Your Hand", "T'Pau", uk, europe, us), None, None, 1.0),
    )
    proposals = (
        _proposal("ΚΕΦΑΛΗΞΘ", "1992-07-14", group="group-psalm", release_id=greek.release_id),
        _proposal("T'Pau", "1987-06", group="group-bos-tpau", release_id=us.release_id),
        _proposal("Your Hit Parade\N{RATIO} The Early '60s", "1991", release_id="none"),
    )
    inventory = _inventory("Song", "Act")

    changed, note = _printed_titles(
        _Service(DEFAULT_ALBUM_CHOICE_POLICY),  # type: ignore[arg-type]
        inventory, proposals, recordings,  # type: ignore[arg-type]
    )  # fmt: skip

    assert [item.album for item in changed] == [
        "Psalm 69",
        "Bridge of Spies",
        "Your Hit Parade: The Early '60s",
    ]
    assert all(PRINTED_TITLE_MARKER in item.query_summary for item in changed)
    assert note is not None and "(Album title from the original edition)" in note

    chosen, _note = _printed_titles(
        _Service(_policy(album_title_original_edition="chosen_release")),  # type: ignore[arg-type]
        inventory, proposals, recordings,  # type: ignore[arg-type]
    )  # fmt: skip
    assert chosen == proposals


# ---- ruling df: MusicBrainz's date only when it looks right --------------------------------------


def _breakaway() -> tuple[MusicBrainzRecording, Any]:
    odd = _release("Breakaway", "2003", credit="Kelly Clarkson", group="group-breakaway",
                   group_date="2003")  # fmt: skip
    us = _release("Breakaway", "2004-11-30", credit="Kelly Clarkson", group="group-breakaway",
                  group_date="2003")  # fmt: skip
    gb = replace(
        _release("Breakaway", "2004-12-13", credit="Kelly Clarkson", group="group-breakaway",
                 group_date="2003"),
        country="GB",
    )  # fmt: skip
    return _recording(800, "Since U Been Gone", "Kelly Clarkson", odd, us, gb), us


def _tier(recording: MusicBrainzRecording, release: Any, policy_on: bool) -> Any:
    matches = (
        WikidataOriginalAlbumMatch(
            "wikidata-song", "Since U Been Gone", "Kelly Clarkson", "wikidata-album",
            "Breakaway", None, _NOW, False, release_date="2004-11-30", provider_key="wikidata",
        ),
    )  # fmt: skip
    return _catalog_evidence_tier(
        recording=recording,
        album="Breakaway",
        release_group_id="group-breakaway",
        original_release_date="2003",
        local_seconds=None,
        matches=matches,
        musicbrainz_dated=True,
        musicbrainz_implausible=(
            _implausible_musicbrainz_date(recording, release, "2003") if policy_on else None
        ),
    )


def test_ruling_df_a_lone_outlier_gives_way_to_the_best_reasonable_date() -> None:
    recording, release = _breakaway()
    assert _implausible_musicbrainz_date(recording, release, "2003") == (
        "lone_outlier",
        "2004-11-30",
    )

    tier = _tier(recording, release, policy_on=True)
    assert tier.original_release_date == "2004-11-30"
    assert IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER in tier.markers

    old = _tier(recording, release, policy_on=False)
    assert old.original_release_date == "2003"
    assert DATE_SOURCE_ORDER_MARKER in old.markers


def test_ruling_df_a_placeholder_date_gives_way_without_a_catalog() -> None:
    placeholder = replace(
        _release("This Is Me... Then", "2001-01-01", credit="Jennifer Lopez", group="group-timt"),
        country=None,
    )
    us = _release("This Is Me... Then", "2002-11-19", credit="Jennifer Lopez", group="group-timt",
                  group_date="2001-01-01")  # fmt: skip
    recording = _recording(801, "Jenny from the Block", "Jennifer Lopez", placeholder, us)
    found = _implausible_musicbrainz_date(recording, us, "2001-01-01")
    assert found == ("placeholder", "2002-11-19")
    tier = _catalog_evidence_tier(
        recording=recording, album="This Is Me... Then", release_group_id="group-timt",
        original_release_date="2001-01-01", local_seconds=None, matches=(),
        musicbrainz_dated=True, musicbrainz_implausible=found,
    )  # fmt: skip
    # The edition's year: no catalog corroborates its day (the written precision rule).
    assert tier.original_release_date == "2002"
    assert IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER in tier.markers


# ---- ruling dg: a single in its composer soundtrack's month --------------------------------------


def _call_me() -> _Catalog:
    return _Catalog(
        _recording(
            900, "Call Me", "Blondie",
            _release(
                "American Gigolo", "1980-02", "Soundtrack", credit="Giorgio Moroder",
                group="group-gigolo",
            ),
            _release("Call Me", "1980-02", primary="Single", credit="Blondie", group="group-call"),
        ),
    )  # fmt: skip


def test_ruling_dg_the_single_leads_in_its_composer_soundtracks_month() -> None:
    candidates = _research(
        _call_me(), title="Call Me", artist="Blondie", album="80s Hits",
        album_artist=VARIOUS_ARTISTS,
    )  # fmt: skip

    assert candidates[0].album == "Call Me"
    assert SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER in candidates[0].query_summary

    soundtrack = _research(
        _call_me(), title="Call Me", artist="Blondie", album="80s Hits",
        album_artist=VARIOUS_ARTISTS, policy=_policy(same_month_composer_soundtrack="soundtrack"),
    )  # fmt: skip
    assert soundtrack[0].album == "American Gigolo"

    review = _research(
        _call_me(), title="Call Me", artist="Blondie", album="80s Hits",
        album_artist=VARIOUS_ARTISTS, policy=_policy(same_month_composer_soundtrack="review"),
    )  # fmt: skip
    assert any(SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER in item.query_summary for item in review)


# ---- resolver 40 ---------------------------------------------------------------------------------


def _saved(summary: str, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": "Album",
        "title": "Song",
        "artist": "Act",
        "rank": 1,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_resolver_40_repeats_only_runs_the_ninth_set_can_change() -> None:
    assert not curation_rules_0796_may_change([_saved("Deep Research used tags.")])
    assert curation_rules_0796_may_change([_saved(f"x; {DATE_SOURCE_ORDER_MARKER}")])
    assert curation_rules_0796_may_change([_saved(f"x; {MACHINE_RENAMED_FILE_NAME_MARKER}")])
    assert curation_rules_0796_may_change([_saved("x", album="ΚΕΦΑΛΗΞΘ")])
    assert curation_rules_0796_may_change([_saved("x", album="A\N{RATIO} B")])
    assert not curation_rules_0796_may_change(
        [_saved(f"x; {DATE_SOURCE_ORDER_MARKER}", provider="acoustid+musicbrainz")]
    )
