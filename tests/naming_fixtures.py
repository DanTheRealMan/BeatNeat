"""A small synthetic library for the tests of file and folder names (0.9.2)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

YEAR_PATTERN = "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"


class NamedLibrary:
    """Songs with tags in folders, and the service that plans and writes them."""

    def __init__(self, service: AutomationService, root: Path) -> None:
        self.service = service
        self.root = root

    def song(
        self,
        place: str,
        *,
        title: str,
        track: int = 1,
        artist: str = "The Alders",
        album_artist: str | None = "The Alders",
        album: str | None = "Coastlines",
        year: str | None = None,
        genre: str | None = None,
        disc: str | None = None,
        scan: bool = True,
    ) -> Path:
        path = self.root / place
        path.parent.mkdir(parents=True, exist_ok=True)
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[title]))
        tags.add(TPE1(encoding=3, text=[artist]))
        tags.add(TRCK(encoding=3, text=[str(track)]))
        for frame, value in (
            (TPE2, album_artist),
            (TALB, album),
            (TDRC, year),
            (TCON, genre),
            (TPOS, disc),
        ):
            if value is not None:
                tags.add(frame(encoding=3, text=[value]))
        tags.save(path)
        with path.open("ab") as stream:
            # Each song has its own audio, so no two are copies of one another.
            stream.write(mpeg_frames(layer=3, frames=24 + len(list(self.root.rglob("*.mp3")))))
        if scan:
            self.service.scan(selected_files=[path])
        return path

    def album(self, folder: str, songs: int, **tags: Any) -> list[Path]:
        years = tags.pop("years", None)
        return [
            self.song(
                f"{folder}/{number:02d} old.mp3",
                title=f"Song {number}",
                track=number,
                **({**tags, "year": years[number - 1]} if years else tags),
            )
            for number in range(1, songs + 1)
        ]

    def approve(
        self, path: Path, *, date: str | None, keep_date: bool = False, **values: Any
    ) -> str:
        """Approve a research proposal for ``path`` that says ``date``."""

        record = self.service.get_inventory(path)
        with self.service.session_factory.begin() as session:
            (candidate, *_) = IdentificationReviewRepository(session).replace_candidates(
                path,
                (
                    CandidateProposal(
                        provider="musicbrainz",
                        provider_recording_id="12345678-1234-4234-9234-1234567890ab",
                        provider_release_id=None,
                        title=values.get("title", record["title"]),
                        artist=values.get("artist", record["artist"]),
                        album=values.get("album", record["album"]),
                        album_artist=values.get("album_artist", record["album_artist"]),
                        release_group_id=None,
                        release_date=date,
                        original_release_date=date,
                        edition=None,
                        source_url=None,
                        genre=values.get("genre"),
                        confidence_score=0.95,
                        rank=1,
                        query_summary="Synthetic candidate.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
            identifier = str(candidate.id)
        self.service.approve(path, identifier, **({"lock_date": True} if keep_date else {}))
        return identifier

    def target(self, path: Path, candidate: str) -> str:
        """Where Apply's preview says the song goes, below the library."""

        preview = self.service.preview_review_apply(path, candidate)
        return self.below(Path(preview["manifest"]["target_path"]))

    def apply(self, path: Path, candidate: str) -> dict[str, Any]:
        preview = self.service.preview_review_apply(path, candidate)
        assert preview["writable"], preview["write_refusal"]
        result = self.service.execute_review_apply(
            path,
            candidate,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert self.below(Path(result["target_path"])) == self.below(
            Path(preview["manifest"]["target_path"])
        )
        return result

    def rename(self, paths: list[Path]) -> dict[str, Any]:
        preview = self.service.preview_filename_rename(paths)
        if not preview["changes"]:
            return preview
        result = self.service.execute_filename_rename(
            paths, confirmation_id=preview["confirmation_id"]
        )
        assert {change["target"] for change in result["changes"]} == {
            change["target"] for change in preview["changes"]
        }
        return {**preview, **result}

    def below(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def folders(self) -> dict[str, int]:
        """Every folder with songs, and how many."""

        found: dict[str, int] = {}
        for path in sorted(self.root.rglob("*.mp3")):
            folder = path.parent.relative_to(self.root).as_posix()
            found[folder] = found.get(folder, 0) + 1
        return found


@contextmanager
def named_library(tmp_path: Path, **settings: Any) -> Iterator[NamedLibrary]:
    root = tmp_path / "Music"
    root.mkdir()
    (tmp_path / "backups").mkdir()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(root)
        values: Mapping[str, Any] = {
            "backup_directory": str(tmp_path / "backups"),
            "path_update_mode": "standardized",
            "naming_template": YEAR_PATTERN,
            **settings,
        }
        service.update_settings(dict(values))
        yield NamedLibrary(service, root)
    finally:
        service.close()


__all__ = ["YEAR_PATTERN", "NamedLibrary", "named_library"]
