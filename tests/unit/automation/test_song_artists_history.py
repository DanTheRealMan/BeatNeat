"""Changing a guest removes only a proved list and keeps that song's original for Undo."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_song_artist_plan import IDS, NAMES, duet_seed
from tests.unit.automation.test_release_apply_changes import _second_proposal
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.audio import song_artists as artist_tags
from beatneat.audio.song_artists import read_song_artists
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize(
    "case,status",
    [
        ("proved", "cleared"),
        ("names", "protected"),
        ("ids", "protected"),
        ("Artists", "unsafe"),
        ("artists", "unsafe"),
        ("id3v23", "cleared"),
        ("joined", "unsafe"),
    ],
)
def test_later_solo_approval_names_the_old_list_and_can_only_clear_a_proven_one(
    tmp_path, monkeypatch, case, status
):
    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
        assert read_song_artists(path).names == NAMES
        tags = ID3(path)
        assert tags["TXXX:ARTISTS"].text == list(NAMES)
        expected = ("Local", "Spelling") if case == "names" else NAMES
        if case == "names":
            tags["TXXX:ARTISTS"].text = list(expected)
        elif case == "ids":
            tags["TXXX:MusicBrainz Artist Id"].text = list(IDS[::-1])
        elif case in {"Artists", "artists"}:
            frame = tags.pop("TXXX:ARTISTS")
            frame.desc = case
            tags.add(frame)
        if case == "joined":
            expected = ("; ".join(NAMES),)
            tags["TXXX:ARTISTS"].text = list(expected)
        if case in {"id3v23", "joined"}:
            tags.update_to_v23()
            tags.save(path, v2_version=3, v23_sep=None)
        elif case != "proved":
            tags.save(path, v2_version=4)
        before = path.read_bytes()
        proposal = _second_proposal(service, path, monkeypatch)
        service.approve(path, proposal.candidate_id)
        service.update_settings({"backup_strategy": "database_history"})
        preview = _preview(service, proposal)
        (row,) = preview["song_artists"]
        assert row["status"] == status, row
        assert row["before"] == list(expected)
        clear = case in {"proved", "id3v23"}
        assert bool(row["previous_decision"]) is clear
        assert preview["backup_retained"] is clear
        result = _confirm(service, proposal, preview)
        assert result["backup_retained"] is clear
        written = Path(result["target_path"])
        assert read_song_artists(written).names == (() if clear else expected)
        if case in {"Artists", "artists"}:
            assert ID3(written)[f"TXXX:{case}"].text == list(expected)
        if case in {"id3v23", "joined"}:
            assert ID3(written, translate=False).version[1] == 3
        if clear:
            service.undo_review_apply(result["operation_id"])
            assert path.read_bytes() == before


def research_duet(service, path, monkeypatch, *, reverse, spelling=None):
    original = uat_seed._SyntheticMusicBrainz.recording

    def recording(self, *args, **kwargs):
        song = original(self, *args, **kwargs)
        if spelling:
            return replace(
                song,
                releases=(
                    replace(
                        song.releases[0],
                        artist_credit=NAMES[0],
                        artist_credit_names=(NAMES[0],),
                        artist_identities=song.artist_identities[:1],
                    ),
                ),
                artist_credit=NAMES[0] + " feat. " + spelling,
                artist_identities=(
                    song.artist_identities[0],
                    replace(song.artist_identities[1], credited_name=spelling),
                ),
            )
        if not reverse:
            return song
        return replace(
            song,
            artist_credit=" feat. ".join(reversed(NAMES)),
            artist_identities=song.artist_identities[::-1],
        )

    monkeypatch.setattr(uat_seed._SyntheticMusicBrainz, "recording", recording)
    service.scan(selected_files=[path])
    FingerprintService(
        service.session_factory, uat_seed._SyntheticFingerprintAdapter(path)
    ).fingerprint_file(path)
    outcome = IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        featured_artist_policy="include_featured",
        now=lambda: datetime.now(UTC),
    ).identify(path)
    assert outcome.disposition == "review_required", outcome.summary
    return SimpleNamespace(
        source_path=path, candidate_id=service._review_queue_item(path).top_candidate_id
    )


@pytest.mark.parametrize("spelling", [None, "The Owls"])
def test_downgraded_proven_list_can_only_be_removed_on_a_new_credit(
    tmp_path, monkeypatch, spelling
):
    from tests.unit.automation import test_sort_guest_changes as guests

    # This fixture usually adds a v2.4-only mood which prevents a version change.
    original_writer = guests._song

    def without_mood(path, *args, **kwargs):
        original_writer(path, *args, **kwargs)
        tags = ID3(path)
        tags.delall("TMOO")
        tags.save(path, v2_version=4)

    monkeypatch.setattr(guests, "_song", without_mood)
    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
        assert ID3(path, translate=False).version[1] == 4
        service.update_settings({"fill_missing_song_artists": False, "tag_editor_enabled": True})
        track = {
            "inventory_id": service.get_inventory(path)["id"],
            "path": str(path),
            "actions": [{"action": "set", "field": "genre", "value": "Folk"}],
        }
        with monkeypatch.context() as earlier:
            # Since 0.9.9 the list keeps ID3v2.4. Files saved by 0.9.5 to 0.9.8 are still v2.3.
            earlier.setattr(artist_tags, "holds_separate_names", lambda _tags: False)
            preview = service.invoke("library.tags.preview", {"tracks": [track]})
            service.invoke("library.tags.apply", {"confirmation_id": preview["confirmation_id"]})
        original = path.read_bytes()
        before = read_song_artists(path)
        assert before.native == "id3v23" and before.names == NAMES and before.artist_ids == IDS
        service.update_settings(
            {"fill_missing_song_artists": True, "backup_strategy": "database_history"}
        )
        proposal = research_duet(service, path, monkeypatch, reverse=True, spelling=spelling)
        service.approve(path, proposal.candidate_id)
        plan = _preview(service, proposal)
        (row,) = plan["song_artists"]
        assert row["reason"] == (
            "The old list was removed. This file's tag version can't hold a new one."
        )
        assert row["status"] == "cleared" and row["previous_decision"]
        assert row["before"] == list(NAMES) and row["after"] == []
        assert plan["writable"] and plan["backup_retained"]
        result = _confirm(service, proposal, plan)
        written = Path(result["target_path"])
        stored = read_song_artists(written)
        assert stored.native == "id3v23" and stored.names == ()
        assert stored.artist_ids == (IDS if spelling else IDS[::-1])
        assert "TXXX:ARTISTS" not in ID3(written)
        service.undo_review_apply(result["operation_id"])
        assert path.read_bytes() == original


def test_reordering_the_same_two_artists_replaces_the_list_and_keeps_undo(tmp_path, monkeypatch):
    seed = duet_seed(tmp_path, monkeypatch, fmt="flac")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
        assert read_song_artists(path).names == NAMES
        before = path.read_bytes()
        proposal = research_duet(service, path, monkeypatch, reverse=True)
        service.approve(path, proposal.candidate_id)
        service.update_settings({"backup_strategy": "database_history"})
        preview = _preview(service, proposal)
        (row,) = preview["song_artists"]
        assert row["before"] == list(NAMES) and row["after"] == list(reversed(NAMES)), row
        assert row["previous_ids"] == list(IDS) and row["artist_ids"] == list(reversed(IDS))
        result = _confirm(service, proposal, preview)
        assert result["backup_retained"]
        stored = read_song_artists(Path(result["target_path"]))
        assert (stored.names, stored.artist_ids) == (NAMES[::-1], IDS[::-1])
        service.undo_review_apply(result["operation_id"])
        assert path.read_bytes() == before


@pytest.mark.parametrize("case", ["keep_album", "changed_album", "kept_artist", "new_spelling"])
def test_previous_proof_follows_the_song_not_its_album_or_last_choice(tmp_path, monkeypatch, case):
    from mutagen.id3 import TALB

    seed = duet_seed(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
        )
        service.approve(seed.source_path, seed.candidate_id)
        path = Path(_confirm(service, seed, _preview(service, seed))["target_path"])
        assert read_song_artists(path).names == NAMES
        if case == "changed_album":
            tags = ID3(path)
            tags.add(TALB(encoding=1, text=["My own album"]))
            tags.save(path, v2_version=4)
        if case == "kept_artist":
            with monkeypatch.context() as change:
                interim = _second_proposal(service, path, change)
                service.approve(path, interim.candidate_id, lock_artist=True)
                preview = _preview(service, interim)
                (row,) = preview["song_artists"]
                assert row["reason"] == "You kept the artist, so the list stays as it is."
                assert row["before"] == row["after"] == list(NAMES)
                path = Path(_confirm(service, interim, preview)["target_path"])
            assert read_song_artists(path).names == NAMES
        before = path.read_bytes()
        spelling = "The Owls" if case == "new_spelling" else None
        proposal = research_duet(service, path, monkeypatch, reverse=True, spelling=spelling)
        service.approve(path, proposal.candidate_id, lock_album=case == "keep_album")
        preview = _preview(service, proposal)
        (row,) = preview["song_artists"]
        expected = (NAMES[0], spelling) if spelling else NAMES[::-1]
        if case == "keep_album":
            expected = ()
        assert row["before"] == list(NAMES)
        assert row["after"] == list(expected), row
        result = _confirm(service, proposal, preview)
        stored = read_song_artists(Path(result["target_path"]))
        assert stored.names == expected
        assert stored.artist_ids == tuple(row["artist_ids"])
        if case != "keep_album":
            assert stored.artist_ids == (IDS if spelling else IDS[::-1])
        service.undo_review_apply(result["operation_id"])
        assert path.read_bytes() == before
