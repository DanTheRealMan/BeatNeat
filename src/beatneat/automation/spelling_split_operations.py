"""Spelling splits between written files and Plex (0.7.93).

After a group's writes, Plex's check can find tracks whose tags differ from the Plex album or album
artist only by spelling; Plex merged each into an existing album or artist ("The Chicago Transit
Authority" / "Chicago Transit Authority", "Sérgio Mendes" / "Sergio Mendes", album artist "Nilsson"
/ "Harry Nilsson", artist "Thirty Eight Special" / "38 Special", an ellipsis and quote style, "Miss
E [ellipsis] So Addictive" / "Miss E ...So Addictive"). The rule: an artist is spelled as Plex names
it, and album titles converge to the Library's / Plex's spelling.

``library.spelling_splits.audit`` (read-only) reads Plex check data: a live ``plex.check`` of the
named ``paths`` (``source`` ``live``; ``auto`` with paths and Plex enabled), or the stored Plex
view, the latest Plex check a tranche job kept for each written file (``source`` ``stored``;
``auto`` without paths). For each file whose album, album artist or artist differs from Plex's
(the track's fields, and the title and artist of the Plex album container that holds it) it
classifies the difference (``domain/spelling_splits``): ``spelling`` (case, punctuation, quote,
ellipsis and colon styles including U+2236, diacritics, a leading "The", "&"/"and", numerals
against number words), ``name_form`` (the same act under its shorter name: "Nilsson") or
``credit_differs`` (a joint credit against one of its acts: "Jimmy Gilmer & The Fireballs" /
"The Fireballs"; reported, never rewritten). Each item proposes the Plex spelling for its
rewritable fields. A stored observation whose file value is no longer the file's current tag
(the file was written again since) is left out.

``library.spelling_splits.rewrite.preview`` binds the proposals of the named files (or all, up to
``limit``) to their current files; ``.rewrite.execute`` checks the preview again (any change
refuses) and writes each file through ``review.approve_values`` and ``review.apply`` (backup,
staged copy, verification, journal; file name and folder kept, Undo per file). A file whose
write-time spelling convergence would write another value is skipped
(``write_converges_elsewhere``); nothing else is written.

0.7.94 part B, after the contradictions audit (example: Plex's spelling was proposed for High School
Musical although the file already carried the release's colon form, Plex having followed several
unreviewed copies; and where Plex had split Miss E [ellipsis]So Addictive into two albums each half
was proposed the other half's spelling). Under ``spelling_splits_authority`` = ``release_title``
(default; ``plex_spelling`` is 0.7.93) each rewritable field has an ``authoritative`` spelling and
its ``basis``:

* an album title: the release's own title (the album of the applied MusicBrainz research
  candidates of the album's copies, :class:`ReleaseTitles`; the Library's majority breaking a tie,
  ``release_title`` / ``library_majority_tie_break``; ``release_title_tie`` proposes nothing), else
  Plex's spelling (``plex_spelling``); one album (its spelling key and album artist) gets at most
  one spelling: release titles first, else the Plex spelling most Library copies use, else none
  (``split_undecided``);
* an artist or album artist: the contradictions audit's authority order
  (:class:`ArtistSpellingAuthority`: ``name_authority``, ``preferred_spelling``, ``plain_name`` for
  an album artist), Plex's name first, then the file's, else Plex's spelling (``plex_spelling``);
* a file whose value already is the authoritative spelling is kept (the basis with ``_kept``:
  ``release_title_kept``, ``name_authority_kept`` ...) and listed under the item's ``kept``; only
  the others are proposed (the authoritative spelling, which may be neither the file's nor Plex's).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import text

from beatneat.application import move_warnings
from beatneat.application.album_spelling import LibraryAlbumSpellings
from beatneat.application.rule_conflicts import rule_conflict_document
from beatneat.automation.approved_contradiction_operations import (
    ArtistSpellingAuthority,
    ReleaseTitles,
    authoritative_title,
    write_reviewed_values,
)
from beatneat.config import UserSettings
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.artist_names import artist_spelling_key, has_lookalikes, repair_lookalikes
from beatneat.domain.spelling_splits import (
    REWRITABLE_KINDS,
    SPLIT_FIELDS,
    SPLIT_KINDS,
    classify_split,
    is_act_billing,
    spelling_differences,
    spelling_key,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAXIMUM_PATHS: Final = 5_000
SOURCES: Final = ("auto", "stored", "live")
_LIVE_CHUNK: Final = 1_000
# 0.7.94 part B: why a field's spelling is proposed or kept (``fields[field]["basis"]``).
_PROPOSING_BASES: Final = (
    "release_title",
    "library_majority_tie_break",
    "name_authority",
    "preferred_spelling",
    "plain_name",
    "plex_spelling",
)
SPLIT_BASES: Final = (
    *_PROPOSING_BASES,
    *(f"{basis}_kept" for basis in _PROPOSING_BASES if basis != "plex_spelling"),
    # 0.7.95 (rule (cg)): the file's shorter billing of the act is the release's own.
    "release_billing_kept",
    "release_title_tie",
    "split_undecided",
    # 0.7.96: a kept spelling's look-alike written in its plain form.
    "lookalike_repair",
)
_RELEASE_BASES: Final = frozenset({"release_title", "library_majority_tie_break"})


def _clean(value: object) -> str | None:
    text_value = " ".join(str(value).split()) if isinstance(value, str) else ""
    return text_value or None


def _pair(value: object) -> tuple[str | None, str | None] | None:
    if isinstance(value, Mapping):
        return _clean(value.get("file")), _clean(value.get("plex"))
    if isinstance(value, list | tuple) and len(value) == 2:
        return _clean(value[0]), _clean(value[1])
    return None


class SpellingSplitOperations:
    """``library.spelling_splits.*`` (0.7.93; see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- observations ---------------------------------------------------------------------------

    def _source(self, source: str, paths: Sequence[Path] | None) -> str:
        if source not in SOURCES:
            raise ValueError(f"source is one of {', '.join(SOURCES)}.")
        if source == "auto":
            return "live" if paths and self._service._settings().plex_enabled else "stored"
        if source == "live" and not paths:
            raise ValueError("A live Plex check names the paths to check (paths).")
        return source

    def _live(
        self,
        paths: Sequence[Path],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> tuple[list[dict[str, Any]], bool]:
        found: list[dict[str, Any]] = []
        for start in range(0, len(paths), _LIVE_CHUNK):
            if is_cancelled is not None and is_cancelled():
                return found, True
            chunk = list(paths[start : start + _LIVE_CHUNK])
            check = self._service.plex_check(chunk, verify_artwork=False, is_cancelled=is_cancelled)
            if check.get("cancelled"):
                return found, True
            for entry in cast(list[dict[str, Any]], check.get("items") or []):
                path = entry.get("path")
                if not path:
                    continue
                differences: dict[str, tuple[str | None, str | None]] = {}
                for field, value in (entry.get("differences") or {}).items():
                    pair = _pair(value)
                    if field in SPLIT_FIELDS and pair is not None:
                        differences[field] = pair
                album = entry.get("album_differences") or {}
                for container_field, field in (("title", "album"), ("artist", "album_artist")):
                    pair = _pair(album.get(container_field))
                    if pair is not None and field not in differences:
                        differences[field] = pair
                found.append(
                    {
                        "path": str(path),
                        "status": entry.get("status"),
                        "source": "live",
                        "differences": differences,
                    }
                )
            if progress is not None:
                progress(min(start + len(chunk), len(paths)), len(paths), "Plex checked")
        return found, False

    def _stored(self, paths: Sequence[Path] | None) -> list[dict[str, Any]]:
        statement = text(
            "SELECT tranche_id, current_path, detail_document, updated_at FROM tranche_job_items "
            "WHERE state = 'written' AND detail_document LIKE '%\"plex\"%'"
        )
        with self._service.session_factory() as session:
            rows = session.execute(statement).all()
        latest: dict[str, tuple[str, dict[str, Any]]] = {}
        for tranche_id, current_path, detail_document, updated_at in rows:
            try:
                detail = json.loads(str(detail_document or "{}"))
            except ValueError:
                continue
            plex = detail.get("plex") if isinstance(detail, dict) else None
            if not isinstance(plex, dict) or not plex.get("differences"):
                continue
            key = normalize_path(Path(str(current_path)))
            stamp = str(updated_at or "")
            if key in latest and latest[key][0] >= stamp:
                continue
            latest[key] = (
                stamp,
                {
                    "path": str(current_path),
                    "status": plex.get("status"),
                    "source": "stored",
                    "tranche_id": str(tranche_id),
                    "checked_at": stamp or None,
                    "differences": {
                        field: pair
                        for field, value in dict(plex["differences"]).items()
                        if field in SPLIT_FIELDS and (pair := _pair(value)) is not None
                    },
                },
            )
        observations = [entry for _stamp, entry in latest.values()]
        if paths is not None:
            wanted = {normalize_path(Path(path)) for path in paths}
            observations = [
                entry for entry in observations if normalize_path(Path(entry["path"])) in wanted
            ]
        return self._current_only(observations)

    def _current_only(self, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A stored observation describes the file at the time of its check: a field whose file
        value is no longer the file's current tag is stale and left out; a file the Library no
        longer holds is left out; a renamed file is followed to its current path."""

        kept: list[dict[str, Any]] = []
        with self._service.session_factory() as session:
            for entry in observations:
                resolved = resolve_inventory_path(session, Path(entry["path"]))
                record = (
                    None
                    if resolved is None
                    else session.get(InventoryRecordModel, resolved.inventory_record_id)
                )
                if record is None or record.status in {"unavailable", "missing"}:
                    continue
                current = {
                    "album": _clean(record.album),
                    "album_artist": _clean(record.album_artist),
                    "artist": _clean(record.artist),
                }
                differences = {
                    field: pair
                    for field, pair in entry["differences"].items()
                    if pair[0] is not None and pair[0] == current.get(field)
                }
                if differences:
                    kept.append({**entry, "path": str(record.path), "differences": differences})
        return kept

    # -- the audit ------------------------------------------------------------------------------

    def _items(
        self,
        *,
        paths: Sequence[Path] | None,
        source: str,
        settings: UserSettings,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[list[dict[str, Any]], str, bool]:
        if paths is not None and not 1 <= len(paths) <= MAXIMUM_PATHS:
            raise ValueError(f"Name between 1 and {MAXIMUM_PATHS} paths.")
        chosen = self._source(source, paths)
        cancelled = False
        if chosen == "live":
            observations, cancelled = self._live(
                list(paths or ()), is_cancelled=is_cancelled, progress=progress
            )
        else:
            observations = self._stored(paths)
        keep_billing = settings.artist_name_release_billing == "release_credit"
        record_conflicts = settings.rule_conflict_evidence == "record"
        rows: list[tuple[dict[str, Any], dict[str, dict[str, Any]]]] = []
        for entry in observations:
            fields: dict[str, dict[str, Any]] = {}
            for field in SPLIT_FIELDS:
                pair = entry["differences"].get(field)
                if pair is None:
                    continue
                file_value, plex_value = pair
                kind = classify_split(field, file_value, plex_value)
                if kind is None:
                    continue
                fields[field] = {
                    "file": file_value,
                    "plex": plex_value,
                    "kind": kind,
                    "differences": list(spelling_differences(file_value, plex_value)),
                    # 0.7.94 part B: the spelling the field takes and why.
                    "authoritative": plex_value if kind in REWRITABLE_KINDS else None,
                    "basis": "plex_spelling" if kind in REWRITABLE_KINDS else None,
                }
                if keep_billing and kind == "name_form" and is_act_billing(file_value, plex_value):
                    # 0.7.95 (rule (cg)): the file bills the act by a shorter name
                    # than Plex's artist ("Nilsson" / "Harry Nilsson"), the release's own billing:
                    # no split to rewrite; Plex keeps grouping the track under its artist.
                    fields[field]["authoritative"] = file_value
                    fields[field]["basis"] = "release_billing_kept"
                    fields[field]["release_billing"] = True
                    if record_conflicts:
                        fields[field]["rule_conflict"] = rule_conflict_document(
                            rules=("(cg)", "Plex name"),
                            winner="(cg)",
                            summary=(
                                f'"{file_value}" bills the act of Plex\'s "{plex_value}" by a '
                                "shorter name; the release's own billing stays (Act billed "
                                "shorter than Plex)"
                            ),
                        )
            if fields:
                rows.append((entry, fields))
        authority = settings.spelling_splits_authority == "release_title"
        if authority and rows:
            self._authoritative(rows)
        for _entry, fields in rows:
            for value in fields.values():
                spelled = value["authoritative"]
                if isinstance(spelled, str) and has_lookalikes(spelled):
                    # 0.7.95: a look-alike stand-in (U+2236 RATIO for a
                    # colon, U+2024 for a full stop) is never proposed; its plain form is.
                    value["authoritative"] = repair_lookalikes(spelled)
                    value["lookalikes_repaired"] = True
                    basis = str(value.get("basis") or "")
                    if basis.endswith("_kept") and value["authoritative"] != value["file"]:
                        # 0.7.96: a kept spelling with a look-alike is written in
                        # its plain form; the basis says so instead of "kept".
                        value["basis"] = "lookalike_repair"
        items: list[dict[str, Any]] = []
        for entry, fields in rows:
            misfiled = entry.get("status") == "misfiled"
            proposed: dict[str, str] = {}
            kept: list[str] = []
            for field, value in fields.items():
                if value["kind"] not in REWRITABLE_KINDS or (
                    misfiled and value["kind"] == "name_form"
                ):
                    continue
                spelled = value["authoritative"]
                if spelled is None:
                    continue
                if spelled == value["file"]:
                    kept.append(field)
                else:
                    proposed[field] = spelled
            items.append(
                {
                    "path": entry["path"],
                    "status": entry.get("status"),
                    "source": entry["source"],
                    **(
                        {"tranche_id": entry["tranche_id"], "checked_at": entry.get("checked_at")}
                        if entry["source"] == "stored"
                        else {}
                    ),
                    "fields": fields,
                    "kinds": sorted({value["kind"] for value in fields.values()}),
                    "proposed": proposed or None,
                    # 0.7.94 part B: fields already in the authoritative spelling (never written).
                    "kept": kept,
                    "credit_differs": sorted(
                        field
                        for field, value in fields.items()
                        if value["kind"] == "credit_differs"
                    ),
                }
            )
        items.sort(key=lambda item: str(item["path"]).casefold())
        return items, chosen, cancelled

    def _album_artists(self, paths: Sequence[str]) -> dict[str, str | None]:
        """The current album artist of each observed file (its normalized path)."""

        found: dict[str, str | None] = {}
        with self._service.session_factory() as session:
            for path in paths:
                resolved = resolve_inventory_path(session, Path(path))
                record = (
                    None
                    if resolved is None
                    else session.get(InventoryRecordModel, resolved.inventory_record_id)
                )
                found[normalize_path(Path(path))] = (
                    None if record is None else _clean(record.album_artist)
                )
        return found

    def _authoritative(self, rows: Sequence[tuple[dict[str, Any], dict[str, Any]]]) -> None:
        """0.7.94 part B: each rewritable field's authoritative spelling and basis (see the
        module); one spelling per album."""

        factory = self._service.session_factory
        releases = ReleaseTitles.read(factory)
        names = ArtistSpellingAuthority.read(factory, self._service._settings())
        library = LibraryAlbumSpellings.read(factory)
        album_artists = self._album_artists([str(entry["path"]) for entry, _fields in rows])
        albums: dict[tuple[str, str], tuple[str | None, list[dict[str, Any]]]] = {}
        for entry, fields in rows:
            album_artist = album_artists.get(normalize_path(Path(str(entry["path"])))) or (
                (fields.get("album_artist") or {}).get("file")
            )
            for field, value in fields.items():
                if value["kind"] not in REWRITABLE_KINDS or value.get("release_billing"):
                    continue
                file_value, plex_value = value["file"], value["plex"]
                if (
                    field == "album"
                    and has_lookalikes(f"{file_value}{plex_value}")
                    and repair_lookalikes(file_value) == repair_lookalikes(plex_value)
                ):
                    # 0.7.96 part A: two spellings that differ
                    # only by look-alike characters (a U+2236 ratio sign for a colon) are one
                    # title; its plain form is the spelling, whatever the other copies use.
                    value["authoritative"] = repair_lookalikes(file_value)
                    value["basis"] = "lookalike_repair"
                    continue
                if field == "album":
                    titles = releases.titles(
                        [file_value, plex_value], album_artist, fold=spelling_key
                    )
                    if titles:
                        value["authoritative"], value["basis"] = authoritative_title(
                            titles, library, album_artist
                        )
                    key = (spelling_key(file_value), artist_spelling_key(album_artist))
                    albums.setdefault(key, (album_artist, []))[1].append(value)
                    continue
                own = field == "album_artist"
                spelled, basis = names.spelling(plex_value, album_artist=own)
                if spelled is None:
                    spelled, basis = names.spelling(file_value, album_artist=own)
                if spelled is not None:
                    value["authoritative"], value["basis"] = spelled, basis
        for album_artist, values in albums.values():
            _one_spelling(values, library, album_artist)
        for _entry, fields in rows:
            for value in fields.values():
                basis = value["basis"]
                if (
                    value["authoritative"] is not None
                    and value["authoritative"] == value["file"]
                    and basis in _PROPOSING_BASES
                ):
                    value["basis"] = f"{basis}_kept"

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        source: str = "auto",
        limit: int = 500,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.spelling_splits.audit`` (read-only; see the module)."""

        if not 1 <= limit <= MAXIMUM_PATHS or offset < 0:
            raise ValueError(f"limit is 1-{MAXIMUM_PATHS} and offset is 0 or more.")
        items, chosen, cancelled = self._items(
            settings=self._service._settings(),
            paths=paths,
            source=source,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        kinds = dict.fromkeys(SPLIT_KINDS, 0)
        by_field = {field: dict.fromkeys(SPLIT_KINDS, 0) for field in SPLIT_FIELDS}
        bases: dict[str, int] = {}
        for item in items:
            for field, value in item["fields"].items():
                kinds[value["kind"]] += 1
                by_field[field][value["kind"]] += 1
                if value.get("basis"):
                    bases[value["basis"]] = bases.get(value["basis"], 0) + 1
        page = items[offset : offset + limit]
        rewritable = [item["path"] for item in page if item["proposed"]]
        return {
            "items": page,
            "count": len(items),
            "counts": kinds,
            "counts_by_field": by_field,
            # 0.7.94 part B: fields per basis, and the setting that chose them.
            "counts_by_basis": dict(sorted(bases.items())),
            "authority": self._service._settings().spelling_splits_authority,
            "rewritable_count": sum(bool(item["proposed"]) for item in items),
            "source": chosen,
            "truncated": offset + limit < len(items),
            "cancelled": cancelled,
            "next_step": (
                {
                    "operation": "library.spelling_splits.rewrite.preview",
                    "arguments": {"paths": rewritable, "source": chosen},
                }
                if rewritable
                else None
            ),
            "media_changed": False,
        }

    # -- the rewrite ----------------------------------------------------------------------------

    def preview_rewrite(
        self, *, paths: Sequence[Path] | None = None, source: str = "auto", limit: int = 500
    ) -> dict[str, Any]:
        """``library.spelling_splits.rewrite.preview`` (read-only): the Plex spellings of the
        named files (or every rewritable one, up to ``limit``) bound to their current files."""

        if not 1 <= limit <= MAXIMUM_PATHS:
            raise ValueError(f"limit is 1-{MAXIMUM_PATHS}.")
        settings = self._service._settings()
        items, chosen, _cancelled = self._items(paths=paths, source=source, settings=settings)
        items = [item for item in items if item["proposed"]][:limit]
        bound: list[dict[str, Any]] = []
        missing: list[str] = []
        for item in items:
            try:
                stat = Path(item["path"]).stat()
            except OSError:
                missing.append(item["path"])
                continue
            bound.append(
                {
                    "path": item["path"],
                    "proposed": item["proposed"],
                    "fields": item["fields"],
                    "size_bytes": stat.st_size,
                    "modified_time_ns": stat.st_mtime_ns,
                }
            )
        return {
            "items": bound,
            **move_warnings.preview_rewrites(settings, bound),
            "count": len(bound),
            "unavailable": missing,
            "source": chosen,
            "executable": bool(bound),
            "confirmation_id": _confirmation(bound) if bound else None,
            "media_changed": False,
            "guidance": (
                "A rewrite records a reviewer's approval of the Plex spelling and applies "
                "it with the file name and folder kept. Confirm for the same files and "
                "spelling source. Credits stay as they are."
            ),
        }

    def execute_rewrite(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path] | None = None,
        source: str = "auto",
        limit: int = 500,
        synchronize_plex: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.spelling_splits.rewrite.execute``: the preview again (any change refuses),
        then each file through ``review.approve_values`` and the Apply path."""

        preview = self.preview_rewrite(paths=paths, source=source, limit=limit)
        if not preview["items"] or preview["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The confirmation does not match the current spelling-split preview; preview again."
            )
        written: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        total = len(preview["items"])
        for index, item in enumerate(preview["items"], start=1):
            if is_cancelled is not None and is_cancelled():
                skipped.append({"path": item["path"], "reason": "cancelled"})
                continue
            if progress is not None:
                progress(index - 1, total, Path(item["path"]).name)
            proposed = cast(dict[str, str], item["proposed"])
            fields = item["fields"]
            note = (
                "Spelling split: the file's "
                + ", ".join(
                    f'{field.replace("_", " ")} "{fields[field]["file"]}"'
                    for field in sorted(proposed)
                )
                + " differs from Plex's only by spelling; the authoritative spelling is written ("
                + ", ".join(
                    f'"{proposed[field]}": {fields[field].get("basis") or "plex_spelling"}'
                    for field in sorted(proposed)
                )
                + ")."
            )
            done, refusal = write_reviewed_values(
                self._service,
                Path(item["path"]),
                dict(proposed),
                note=note,
                synchronize_plex=synchronize_plex,
                expected=proposed,
            )
            if done is not None:
                written.append(done)
            else:
                skipped.append({"path": item["path"], "reason": refusal})
        return {
            "written": written,
            "skipped": skipped,
            "counts": {"written": len(written), "skipped": len(skipped), "total": total},
            "media_changed": bool(written),
        }


def _one_spelling(
    values: Sequence[dict[str, Any]], library: LibraryAlbumSpellings, album_artist: str | None
) -> None:
    """At most one spelling for one album's fields (0.7.94 part B): a release title over Plex's
    spellings; two candidates take the one most Library copies use, else none."""

    release = {
        value["authoritative"]
        for value in values
        if value["basis"] in _RELEASE_BASES and value["authoritative"]
    }
    pool = release or {value["authoritative"] for value in values if value["authoritative"]}
    if len(pool) == 1:
        winner = next(iter(pool))
        for value in values:
            if value["authoritative"] != winner and value["basis"] != "release_title_tie":
                value["authoritative"] = winner
                value["basis"] = "release_title" if release else value["basis"]
        return
    if len(pool) > 1:
        chosen, _basis = authoritative_title(pool, library, album_artist)
        for value in values:
            value["authoritative"] = chosen
            value["basis"] = "library_majority_tie_break" if chosen else "split_undecided"


def _confirmation(items: Sequence[Mapping[str, Any]]) -> str:
    bound = [
        {
            "path": item["path"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "proposed": item["proposed"],
        }
        for item in items
    ]
    payload = json.dumps({"items": bound}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = ["MAXIMUM_PATHS", "SOURCES", "SpellingSplitOperations"]
