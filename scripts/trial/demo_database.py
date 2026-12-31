"""Fill the trial's database: scan the demo library, look it up in the made-up MusicBrainz, and
leave behind what earlier versions of BeatNeat got wrong, so every tool has something to find.

Runs only inside the trial's walls (``isolation.active``), over the trial's own folders, through
BeatNeat's own services. The four "earlier version" writes use the real, journaled Apply with one
later fix taken out, as the tests of those repairs do.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import traceback
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, cast

from scripts.trial import (
    answers,
    audio_faults,
    demo_keys,
    demo_music,
    isolation,
    servers,
    workshop,
)
from scripts.trial.demo_library import make_backup, make_file, make_library, picture
from scripts.trial.demo_music import Song

MUSIC: Final = "Music"
BACKUP: Final = "Backup drive"
LOG: Final = "demo-library.txt"


def music_folder(data: Path) -> Path:
    return data / "home" / MUSIC


def backup_folder(data: Path) -> Path:
    """The library's copy on a made-up backup drive, with the same folders."""

    return data / "home" / BACKUP


def sounds_folder(data: Path) -> Path:
    return data / "temp" / "sounds"


def recovery_folder(data: Path) -> Path:
    return data / "Recovery"


def base_settings(data: Path) -> dict[str, Any]:
    """Offline, on the trial's own folders. The servers' addresses are added at each start."""

    return {
        "backup_directory": str(recovery_folder(data)),
        "backup_strategy": "full_file",
        "path_update_mode": "keep_current",
        "embed_artwork": True,
        "update_check_schedule": "on_request",
        "online_lookup_enabled": True,
        "acoustid_enabled": True,
        "musicbrainz_enabled": True,
        "acoustid_credential_ref": demo_keys.reference(demo_keys.ACOUSTID),
        "artist_names_alphabet": True,
        # A match made a minute ago may be checked again too.
        "musicbrainz_recheck_age": "every_match",
        "genre_restore_mirror_roots": [f"{music_folder(data)}={backup_folder(data)}"],
    }


@contextmanager
def replaced(*changes: tuple[Any, str, Any]) -> Iterator[None]:
    """Replace attributes for the length of the block."""

    kept = [(target, name, getattr(target, name)) for target, name, _value in changes]
    for target, name, value in changes:
        setattr(target, name, value)
    try:
        yield
    finally:
        for target, name, value in kept:
            setattr(target, name, value)


class Seeder:
    def __init__(self, data: Path, progress: Callable[[str], None] = print) -> None:
        isolation.active()  # never outside the trial
        self.data = data
        self.music = music_folder(data)
        self.progress = progress
        self.service: Any = None
        self.candidates: dict[str, str] = {}
        self.former: dict[str, str] = {}  # a renamed or removed file: where it is now, if anywhere

    # -- the plain part ------------------------------------------------------------------------

    def open(self) -> None:
        from beatneat.automation.service import AutomationService
        from beatneat.config import AppPaths, UserSettings
        from beatneat.db.settings_repository import UserSettingsRepository
        from beatneat.db.ui_state_repository import FirstStartRepository

        recovery_folder(self.data).mkdir(parents=True, exist_ok=True)
        servers.folder_of(self.data).mkdir(parents=True, exist_ok=True)
        answers.install(servers.folder_of(self.data))
        self.service = AutomationService.open(AppPaths.from_platform())
        with self.service.session_factory.begin() as session:
            UserSettingsRepository(session).save(UserSettings(**base_settings(self.data)))
            # The demo library is set up: "Set up BeatNeat" would stand over the first window.
            FirstStartRepository(session).finish()

    def path(self, song: Song) -> Path:
        return self.music / song.path

    def scan(self) -> None:
        result = self.service.scan(roots=[self.music])
        self.progress(f"{result['files_seen']} files scanned")

    def fingerprint(self, *, index: bool = True) -> None:
        """The songs' real fingerprints (fpcalc), and which made-up recording each one is."""

        from beatneat.application.fingerprint_service import FingerprintService
        from beatneat.audio.fingerprint import ChromaprintAdapter

        reader = ChromaprintAdapter()
        prints = FingerprintService(self.service.session_factory, reader) if index else None
        known: dict[str, str] = {}
        research: set[str] = set()
        for song in workshop.ALL_FILES:
            if song.kind or song.note == "damaged":
                continue
            result = (
                prints.fingerprint_file(self.path(song))
                if prints
                else reader.fingerprint(self.path(song))
            )
            if song.note == "research":
                research.add(result.fingerprint)
            elif song.known is not None:
                album = demo_music.BY_KEY[song.known[0]]
                known[result.fingerprint] = album.recording_id(song.known[1])
        if research.intersection(known):
            raise ValueError("A research example shares a fingerprint with a known recording.")
        path = servers.folder_of(self.data) / answers.FINGERPRINTS
        path.write_text(json.dumps(known), encoding="utf-8", newline="\n")
        self.progress(f"{len(known)} songs known to the made-up AcoustID")

    def identify(self, songs: Iterable[Song]) -> None:
        from beatneat.application.provider_runtime import create_identification_service

        lookup = create_identification_service(
            self.service.session_factory, self.service._settings()
        )
        for song in songs:
            path = self.path(song)
            lookup.identify(path)
            found = self.service.list_candidates(path)["items"]
            if found:
                self.candidates[song.path] = str(found[0]["id"])

    @contextmanager
    def settings(self, **values: Any) -> Iterator[None]:
        """Other settings for the length of the block."""

        kept = base_settings(self.data)
        self.service.update_settings(values)
        try:
            yield
        finally:
            self.service.update_settings({name: kept[name] for name in values})

    # -- what earlier versions did ---------------------------------------------------------------

    def noted(self, note: str) -> list[Song]:
        return [song for song in demo_music.FILES if song.note == note]

    def approve(self, songs: Iterable[Song]) -> list[dict[str, str]]:
        chosen = []
        for song in songs:
            candidate = self.candidates[song.path]
            self.service.approve(self.path(song), candidate)
            chosen.append({"path": str(self.path(song)), "candidate_id": candidate})
        return chosen

    def apply(self, songs: Iterable[Song]) -> None:
        for selection in self.approve(songs):
            path, candidate = Path(selection["path"]), selection["candidate_id"]
            preview = self.service.preview_review_apply(path, candidate)
            self.service.execute_review_apply(
                path,
                candidate,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
            )

    def without_backup(self, songs: Iterable[Song], *changes: tuple[Any, str, Any]) -> None:
        """Apply as an earlier version did, which kept only the database's history."""

        import beatneat.automation.service as service_module
        from beatneat.audio import tag_preservation

        with (
            self.settings(backup_strategy="database_history"),
            replaced(
                (tag_preservation, "require_preserved", lambda *_a, **_k: None),
                (service_module, "apply_write_refusal", lambda *_a, **_k: None),
                *changes,
            ),
        ):
            self.apply(songs)

    def old_release_ids(self) -> None:
        """Moved to another album, with the former album's MusicBrainz release still in the file."""

        import beatneat.automation.service as service_module
        from beatneat.domain.release_identity import MusicBrainzIdentifiers, ReleaseIdentityPlan

        def unmanaged(*_args: Any, **_kwargs: Any) -> ReleaseIdentityPlan:
            return ReleaseIdentityPlan(
                rule="not_managed",
                tags=None,
                reason="an earlier version",
                current=MusicBrainzIdentifiers(),
            )

        self.without_backup(
            self.noted("release ids"),
            (service_module, "plan_write_release_identity", unmanaged),
        )

    def old_credits(self) -> None:
        """Written with the first producer and label only, and no engineer or mix."""

        from beatneat.audio import id3_writer

        write_frames = id3_writer._replace_managed_frames

        def lossy(tags: Any, values: Any) -> None:
            write_frames(tags, values)
            for frame in tags.getall("TIPL"):
                people = [person for role, person in frame.people if role == "producer"]
                frame.people = [["producer", "; ".join(people)]]
            for frame in tags.getall("TPUB"):
                frame.text = frame.text[:1]

        self.without_backup(
            self.noted("credits"),
            (id3_writer, "_replace_managed_frames", lossy),
            (id3_writer, "_verify_involved_people", lambda *_a, **_k: None),
        )

    def old_comments(self) -> None:
        """The old-style tag's comment, copied into the new one by the write."""

        from mutagen.id3 import ID3

        from beatneat.audio import id3_writer

        def merged(path: Path) -> Any:
            return cast(Any, ID3)(path, translate=False)

        self.without_backup(self.noted("comment"), (id3_writer, "_load_tags_for_rewrite", merged))

    def lost_approvals(self) -> None:
        """A bulk Apply that stopped at its last song and put the others back, their approvals
        used up."""

        from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
        from beatneat.application.metadata_mutation import (
            MetadataMutationError,
            MetadataMutationExecutor,
        )

        chosen = self.approve(self.noted("put back"))
        preview = self.service.preview_bulk_review_apply(chosen)
        write, bulk = MetadataMutationExecutor.apply, BulkMetadataMutationExecutor.apply
        calls = 0

        def refuse(executor: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == len(chosen):
                raise MetadataMutationError("The writer refused the file.")
            return write(executor, **kwargs)

        def put_back(executor: Any, **kwargs: Any) -> Any:
            kwargs["when_stopped"] = "put_back"
            return bulk(executor, **kwargs)

        with replaced(
            (BulkMetadataMutationExecutor, "apply", put_back),
            (MetadataMutationExecutor, "apply", refuse),
            (BulkMetadataMutationExecutor, "_restore_review_checkpoint", lambda *_a: False),
        ):
            try:
                self.service.execute_bulk_review_apply(
                    chosen,
                    confirmation_id=str(preview["confirmation_id"]),
                    source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                    synchronize_plex=False,
                )
            except Exception as stopped:
                if "Bulk Apply stopped" not in str(stopped):
                    raise
            else:
                raise RuntimeError("The bulk Apply was meant to stop.")

    # -- what already ran ------------------------------------------------------------------------

    def in_folders(self, *folders: str) -> list[Song]:
        return [song for song in demo_music.FILES if song.folder in folders]

    def run_job(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """A long job as the window runs it, waited for."""

        run = self.service.submit_operation_run(operation, arguments, transport="desktop")
        for _turn in range(600):
            run = self.service.get_operation_run(str(run["run_id"]), wait_seconds=1.0)
            if run["status"] not in ("queued", "running"):
                break
        if run["status"] != "completed":
            raise RuntimeError(f"{operation} ended as {run['status']}: {run.get('error')}")
        return cast("dict[str, Any]", run)

    def old_rename(self) -> None:
        """An album renamed to the naming settings, of which Kodi and JRiver know nothing yet."""

        paths = [self.path(song) for song in self.in_folders(RENAMED)]
        with self.settings(path_update_mode="standardized"):
            preview = self.service.preview_filename_rename(paths)
            self.service.execute_filename_rename(
                paths, confirmation_id=str(preview["confirmation_id"])
            )
        for change in preview["changes"]:
            before, now = (
                Path(change[name]).relative_to(self.music).as_posix()
                for name in ("source", "target")
            )
            self.former[before] = now

    def old_removal(self) -> None:
        """A second copy of an album, removed from Duplicates. Undo brings it back."""

        kept, removed = (
            [self.path(song) for song in self.in_folders(folder)]
            for folder in (KEPT, demo_music.REMOVED)
        )
        choice = {"paths": [str(path) for path in (*kept, *removed)], "synchronize_plex": False}
        preview = self.service.invoke("library.duplicates.remove.preview", choice)
        self.service.invoke(
            "library.duplicates.remove.execute",
            {**choice, "confirmation_id": preview["confirmation_id"]},
        )
        left = [path.name for path in removed if path.exists()]
        if left or not all(path.exists() for path in kept):
            raise RuntimeError(f"The second copy was not removed: {left}")
        for path in removed:
            self.former[path.relative_to(self.music).as_posix()] = ""

    def old_matches(self) -> None:
        """Songs matched before MusicBrainz corrected two of them, checked against it now."""

        self.apply(self.in_folders(MATCHED))
        self.run_job("library.musicbrainz_recheck.start", {"scope": {"library": True}})

    def waiting_cover(self) -> None:
        """Songs approved in Review with a cover that still waits for Apply. Kodi can have it
        beside the songs."""

        from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
        from beatneat.application.saved_covers import keep_picture, save_approved_cover
        from beatneat.providers.artwork import validate_artwork_bytes
        from beatneat.providers.coverartarchive import CoverArtImage

        songs = self.in_folders(COVER_WAITING)
        release = demo_music.made_up_id("cover", songs[0].album)
        address = f"https://coverartarchive.org/release/{release}/1.jpg"
        image = CoverArtImage(
            image_id=1,
            image_url=address,
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        )
        payload = validate_artwork_bytes(
            url=address, data=picture(songs[0].album), content_type="image/jpeg"
        )
        store = reviewed_cover_store_for(self.service.paths.data_dir)
        keep_picture(store, image, payload)
        for chosen in self.approve(songs):
            with self.service.session_factory.begin() as session:
                save_approved_cover(
                    session,
                    path=Path(chosen["path"]),
                    candidate_id=chosen["candidate_id"],
                    image=image,
                    payload=payload,
                )

    # -- the workshop ----------------------------------------------------------------------------

    def checked_earlier(self) -> None:
        """Three healthy songs an earlier version called damaged, to be checked again."""

        from datetime import UTC, datetime

        from beatneat.db.repositories import InventoryRepository
        from beatneat.domain import audit_currency

        findings = [
            {
                "code": audit_currency.MP4_STRUCTURE_CODE,
                "severity": "fail",
                "summary": "The MP4 container is truncated.",
            }
        ]
        for song in self.in_folders(CHECKED_EARLIER):
            with self.service.session_factory.begin() as session:
                repository = InventoryRepository(session)
                record = repository.get_by_path(self.path(song))
                if record is None or not repository.save_audio_integrity_if_current(
                    inventory_record_id=record.id,
                    expected_size_bytes=record.size_bytes,
                    expected_modified_time_ns=record.modified_time_ns,
                    state="fail",
                    summary="Fail · 1 audit finding(s)",
                    findings_document=json.dumps(findings),
                    audit_version=audit_currency.V6_AUDIT_VERSION,
                    checked_at=datetime(2025, 11, 1, tzinfo=UTC),
                ):
                    raise RuntimeError(f"No older check could be saved for {song.name}.")

    def remembered(self) -> None:
        """Every file as it is now, remembered for Files that changed by themselves."""

        self.run_job("library.changed_files.run", {"remember": True, "speed": "fast"})

    def overnight(self) -> None:
        """What then happened to some files while BeatNeat was closed."""

        from mutagen.id3 import ID3

        def spoil(path: Path) -> None:
            """Other bytes of the same size and with the same date: a failing disk."""

            before = path.stat()
            path.write_bytes(audio_faults.scratched(path.read_bytes()))
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        def file(folder: str, words: str) -> Path:
            return self.path(workshop.song(folder, words))

        spoil(file(workshop.OVERNIGHT, "Other bytes"))
        half = file(workshop.OVERNIGHT, "Half of it")
        half.write_bytes(half.read_bytes()[: half.stat().st_size // 2])
        other = workshop.song(workshop.OVERNIGHT, "Other sound")
        assert other.music is not None
        make_file(
            self.music,
            replace(other, sound="saved over", music=replace(other.music, name="", bpm=150)),
            sounds_folder(self.data),
        )
        title = cast(Any, ID3)(file(workshop.OVERNIGHT, "Title changed"))
        title["TIT2"].text = ["Renamed by another program"]
        title.save(v2_version=3)

        spoil(file(workshop.SAFE, "Scratched"))
        poorer = replace(workshop.song(workshop.SAFE, "Better"), codec="mp3 poor")
        make_file(self.music, poorer, sounds_folder(self.data))
        file(workshop.SAFE, "Empty").write_bytes(b"")
        file(workshop.SAFE, "Gone").unlink()
        for song in workshop.SONGS:
            if song.folder == workshop.LOST:
                self.path(song).unlink()
        self.scan()

    def first_start(self) -> None:
        """Make local answers without creating a single inventory row or a scan root."""
        from beatneat.config import AppPaths, UserSettings
        from beatneat.db.engine import create_database, create_session_factory
        from beatneat.db.settings_repository import UserSettingsRepository
        from beatneat.db.ui_state_repository import FirstStartRepository

        engine = create_database(AppPaths.from_platform().database_path)
        try:
            with create_session_factory(engine).begin() as session:
                UserSettingsRepository(session).save(
                    UserSettings(
                        update_check_schedule="on_request",
                        backup_directory=str(recovery_folder(self.data)),
                        acoustid_credential_ref=demo_keys.reference(demo_keys.ACOUSTID),
                    )
                )
                FirstStartRepository(session).expect()
        finally:
            engine.dispose()
        servers.folder_of(self.data).mkdir(parents=True, exist_ok=True)
        self.fingerprint(index=False)
        servers.Servers(self.music, servers.folder_of(self.data)).set_up({})

    def seed(self) -> None:
        self.open()
        try:
            self.scan()
            self.fingerprint()
            special = [s for s in demo_music.FILES if s.note in EARLIER or s.note == "research"]
            with answers.before_corrections():
                self.identify([*special, *self.in_folders(MATCHED, *IDENTIFIED)])
            for step in (
                self.old_release_ids,
                self.old_credits,
                self.old_comments,
                self.lost_approvals,
                self.old_rename,
                self.old_removal,
                self.old_matches,
                self.waiting_cover,
                self.checked_earlier,
                self.remembered,
                self.overnight,
            ):
                step()
                self.progress(" ".join(str(step.__doc__).split()))
        finally:
            self.service.close()
        servers.Servers(self.music, servers.folder_of(self.data)).set_up(self.former)
        self.progress("Made-up Plex, Jellyfin, Kodi and JRiver filled")


EARLIER: Final = ("release ids", "credits", "comment", "put back")
RENAMED: Final = "Copper Kettle Club/Second Pot"
KEPT: Final = "Marlow Finchley/Paper Lanterns"
CHECKED_EARLIER: Final = "The Brass Tortoise/Slow Parade"
MATCHED: Final = "The Velvet Anchors/Undertow"
# Looked up and waiting in Review (the first also tells the artist's name in another alphabet).
COVER_WAITING: Final = "Old player/Juniper Vale - Glasshouse"
# Both spellings need file-by-file evidence. The last album has no genre of its own.
IDENTIFIED: Final = (
    "Vera Luneva/Winter Garden",
    "Vera Luneva/Paper Boats",
    COVER_WAITING,
    "Saltmarsh Choir/Evensong for Gulls",
)


def main() -> int:
    """Make the demo library and fill the database, in the trial's empty data folder."""

    data = isolation.active().data
    with (data / "logs" / LOG).open("w", encoding="utf-8", buffering=1) as log:
        try:
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                make_library(music_folder(data), sounds_folder(data))
                make_backup(music_folder(data), backup_folder(data), sounds_folder(data))
                if "--empty" in sys.argv:
                    Seeder(data).first_start()
                else:
                    Seeder(data).seed()
                shutil.rmtree(sounds_folder(data))
        except Exception:
            traceback.print_exc(file=log)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
