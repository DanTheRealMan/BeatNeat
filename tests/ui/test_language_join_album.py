"""Draft album and Rename explanations retain the English application data."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from beatneat.application.album_name_parts import AlbumYear, KeptAlbumFolder
from beatneat.application.filename_rename import (
    RENAME_ROLLED_BACK,
    FilenameRenameMember,
    FilenameRenamePlan,
    FilenameRenamePreview,
    StayingFiles,
)
from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui import filename_rename_controller as rename
from beatneat.ui import server_review_apply
from beatneat.ui.filename_rename_controller import FilenameRenameController, FilenameRenamePreflight

_ALBUM = 'Stays in "year" {genre} & Co'
_OTHER = 'Another "album" {year}'
_YEAR = AlbumYear(_ALBUM, "1973", 3, 4)


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_rename_with_no_changes_reports_the_folder_and_the_album_year(language: str) -> None:
    controller = Mock()
    controller._window.isVisible.return_value = False
    kept = KeptAlbumFolder(_OTHER, 2, 3)
    preview = FilenameRenamePreview(
        FilenameRenamePlan("one", "{title}.mp3", False, Path("backup"), ()),
        2,
        2,
        (),
        kept_album_folders=(kept,),
        album_years=(_YEAR,),
    )
    result = FilenameRenamePreflight(preview, Mock(allowed=True))
    with using_catalog(load_catalog(language)):
        FilenameRenameController._present_filename_preview(controller, result)
    detail = controller._set_filename_rename_status.call_args.kwargs["detail"]
    assert _ALBUM in detail and _OTHER in detail and "1973" in detail
    assert "gets the year" not in detail and "keeps its folder" not in detail
    FilenameRenameController._present_filename_preview(controller, result)
    assert controller._set_filename_rename_status.call_args.kwargs["detail"] == (
        _YEAR.message + "\n" + kept.message
    )


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_server_apply_worker_uses_viewers_catalog_only_for_known_year_notes(
    language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = Path("invented.mp3")
    writer = Mock()
    original = _YEAR.document()
    other = _YEAR.message + " Extra detail."
    writer.call.return_value = {
        "confirmation_manifests": [{}],
        "confirmation_id": "exact",
        "recovery_capacity": {"allowed": True},
        "album_years": [original, {**original, "message": other}, {"message": "Older detail."}],
    }
    manifest = Mock(requires_source_removal=False, backup_path=Path("backup/one/song.mp3"))
    manifest.managed_values.cleared = ()
    manifest.managed_values.disc_title = None
    manifest.managed_values.sort_names = None
    manifest.managed_values.song_artists = None
    manifest.managed_values.conductor = None
    manifest.companions = ()
    manifest.playlist_edits = ()
    manifest.source.path = path
    monkeypatch.setattr(server_review_apply, "deserialize_mutation_manifest", lambda _: manifest)
    monkeypatch.setattr(server_review_apply, "inspect_media", lambda _: Mock(status="ok"))
    monkeypatch.setattr(server_review_apply, "capture_source_identity", lambda _: manifest.source)
    monkeypatch.setattr(server_review_apply, "apply_change_rows", lambda *args, **kwargs: ())
    monkeypatch.setattr(server_review_apply, "mutation_path_change_kind", lambda _: "none")
    # A service worker starts in English, outside the viewer's catalog context.
    controller = Mock(_catalog=load_catalog(language))
    preview = server_review_apply.ServerReviewApply._preview(controller, writer, ((path, "one"),))
    first, *rest = preview.confirmation.problems
    assert _ALBUM in first and "1973" in first and "gets the year" not in first
    assert rest == [other, "Older detail."]
    assert preview.arguments["confirmation_id"] == "exact"
    assert original == _YEAR.document() and "gets the year" in str(original["message"])


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_rename_notes_keep_names_counts_and_unknown_details(language: str) -> None:
    from beatneat.ui.album_notes import kept_folder_note, staying_files_note, year_note

    files = ("01 {n}.cue", "Scan it.txt", "A & B", "4", "5")
    staying = [StayingFiles(Path("old {n}"), files[:count]) for count in (1, 2, 4, 5)]
    kept = [
        KeptAlbumFolder(_ALBUM, 2, 3, unscanned=1),
        KeptAlbumFolder(_ALBUM, 2, 3, unscanned=12345, others=2),
        KeptAlbumFolder(_ALBUM, 2, 3, others=1),
        KeptAlbumFolder(_ALBUM, 2, 3, others=2),
        KeptAlbumFolder(_ALBUM, 2, 500),
        KeptAlbumFolder(_ALBUM, 2, 3),
        KeptAlbumFolder(_ALBUM, 3, 3),
    ]
    years = [_YEAR, *(AlbumYear(_ALBUM, None, folders=n) for n in (2, 3, 5))]
    collisions = [
        AlbumYear(_ALBUM, None, another=_OTHER, left_out=fields)
        for fields in (("genre",), ("year",), ("year", "genre"))
    ]
    unknown = AlbumYear(_ALBUM, None, another=_OTHER, left_out=("other",))
    with using_catalog(load_catalog(language)):
        for folder in staying:
            line = staying_files_note(folder)
            assert line != folder.message and "old {n}" in line
            assert ", ".join(folder.names[:3]) in line
        for entry in kept:
            line = kept_folder_note(entry)
            assert line != entry.message and _ALBUM in line
        assert display_number(12345) in kept_folder_note(kept[1])
        for year in years:
            line = year_note(year)
            assert line != year.message and _ALBUM in line
        for collision in collisions:
            line = year_note(collision)
            assert line != collision.message and _OTHER in line
        assert len({year_note(value) for value in collisions}) == 3
        assert year_note(unknown) == unknown.message
    assert all(staying_files_note(item) == item.message for item in staying)
    assert all(kept_folder_note(item) == item.message for item in kept)
    assert all(year_note(item) == item.message for item in years + collisions)


@pytest.mark.parametrize(
    ("language", "split_words", "omitted_words"),
    [
        ("de", "3 Ordner", "Jahreszahl und Genre"),
        ("fr", "3 dossiers", "année et le genre"),
        ("es", "3 carpetas", "año y el género"),
    ],
)
def test_three_folders_and_joint_omission_match_the_current_preview(
    language: str, split_words: str, omitted_words: str
) -> None:
    from beatneat.ui import review_messages as words
    from beatneat.ui.album_notes import year_document_note, year_note

    split = AlbumYear(_ALBUM, None, folders=3)
    other = f"{_OTHER} (1969, Folk)"
    omitted = AlbumYear(_ALBUM, None, another=other, left_out=("year", "genre"))
    assert split.message == f'"{_ALBUM}" stays in three folders because the years differ.'
    assert (
        omitted.message == f'Another album is called "{other}", so the year and genre are left out.'
    )
    assert words.JOINALBUM_OMIT_BOTH.text.format(album=other) == omitted.message

    for note, name, translated in [(split, _ALBUM, split_words), (omitted, other, omitted_words)]:
        source = note.document()
        assert year_document_note(source) == year_note(note) == note.message
        with using_catalog(load_catalog(language)):
            line = year_document_note(source)
            assert line == year_note(note)
            assert name in line and translated in line
            extra = note.message + " Extra detail."
            assert year_document_note({**source, "message": extra}) == extra
            assert note.document() == source


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_rename_error_details_translate_only_complete_messages(language: str) -> None:
    from beatneat.ui import review_messages as words

    original = (
        "These 125 songs have so many long names, lyrics files or playlist lines that one "
        "Rename can't record them all. Nothing was renamed. Select fewer songs and rename "
        "them in two or more steps."
    )
    changed = "The renamed file changed before BeatNeat recorded it."
    rolled_back = f"{RENAME_ROLLED_BACK} {changed}"
    assert rolled_back == words.JOINALBUM_RESTORED.text
    controller = Mock()
    controller.preflight_job.preview_abandoned = False
    controller.preflight_job.thread = None
    with using_catalog(load_catalog(language)):
        FilenameRenameController._on_filename_preview_failed(controller, original)
        detail = controller._set_filename_rename_status.call_args.kwargs["detail"]
        assert "125" in detail and "Nothing was renamed" not in detail
        for problem in (changed, rolled_back):
            FilenameRenameController._on_filename_mutation_failed(controller, problem)
            detail = controller._set_filename_rename_status.call_args.kwargs["detail"]
            assert changed not in detail and "completed moves" not in detail
            extra = problem + " Extra detail."
            FilenameRenameController._on_filename_mutation_failed(controller, extra)
            assert controller._set_filename_rename_status.call_args.kwargs["detail"] == extra


@pytest.mark.parametrize("ask", [True, False])
def test_rename_keeps_the_notes_when_no_confirmation_is_needed(
    ask: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = Mock(_asked_again=False, _moves_folder_rest="own")
    controller._window._user_settings.write_confirmation_policy = "current"
    controller._window._user_settings.apply_changes_immediately = not ask
    controller._window.track_menu_controller.change_blocker.return_value = "Blocked safely"
    monkeypatch.setattr(rename, "preview_moves", lambda *_: {})
    monkeypatch.setattr(rename, "navidrome_reads_first", lambda *_: False)
    confirm = Mock(return_value=False)
    monkeypatch.setattr(rename, "confirm_write", confirm)
    root = Path("library")
    member = FilenameRenameMember(Mock(path=root / "before.mp3"), root / "after.mp3", root)
    staying = StayingFiles(root / "old {year}", ("list.cue",))
    kept = KeptAlbumFolder(_OTHER, 2, 3)
    preview = FilenameRenamePreview(
        FilenameRenamePlan("one", "{title}.mp3", False, Path("backup"), (member,)),
        1,
        0,
        (),
        kept_album_folders=(kept,),
        album_years=(_YEAR,),
        staying_files=(staying,),
    )
    with using_catalog(load_catalog("de")):
        FilenameRenameController._present_filename_preview(
            controller, FilenameRenamePreflight(preview, Mock(allowed=True))
        )
    assert confirm.called is ask
    line = confirm.call_args.args[1].plain_text() if ask else controller._unasked_folder_line
    assert _ALBUM in line and _OTHER in line and "list.cue" in line and "old {year}" in line
    assert all(note.message not in line for note in (_YEAR, kept, staying))
