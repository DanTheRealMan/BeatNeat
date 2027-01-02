"""Preview a single waiting pair. Only the Inbox run performs the work."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.inbox_copies import CopyStaysError
from beatneat.application.inbox_rules import InboxRules, missing_choice, rules_now
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation import inbox_run as run
from beatneat.automation.inbox_comparison import read_comparison
from beatneat.automation.overnight_measure_operations import may_write
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.models import AppSettingModel
from beatneat.domain.inbox import ArrivedSong, inbox_key
from beatneat.ui import messages_inbox_run as m

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type Doc = dict[str, Any]
_RESULTS = {"new": "replace", "old": "leave", "both": "both"}
_TAGS = {"old": m.ANSWER_OLD_TAGS, "new": m.ANSWER_NEW_TAGS, "new_fill_gaps": m.ANSWER_GAPS}


def _identity(path: Path) -> Doc:
    seen = run._copy_identity(path)
    return {
        "path": str(path),
        "size": seen.size_bytes,
        "modified": seen.modified_time_ns,
        "sha256": seen.sha256_hex,
    }


def artwork_of(song: run.Track) -> tuple[EmbeddedArtwork, ArtworkProvenance]:
    choice = song.copy_choice
    old = Path(choice["library_path"])
    cover = read_media_embedded_front_cover(old)
    if not cover or hashlib.sha256(cover.data).hexdigest() != choice["cover_from_old"]:
        raise run.Wait("changed")
    from beatneat.providers.local_artwork import embedded_artwork_url

    url = embedded_artwork_url(old)
    return EmbeddedArtwork(cover.data, cover.mime_type), ArtworkProvenance(
        "local",
        "Local",
        "front",
        song.candidate_id or f"inbox:{song.intent}",
        url,
        url,
        choice["cover_from_old"],
    )


def _cover(song: run.Track, tags: str) -> str:
    from beatneat.automation.service import _cover_dimensions

    old = read_media_embedded_front_cover(Path(song.copy_choice["library_path"]))
    new = read_media_embedded_front_cover(song.path)

    def area(data: bytes) -> int:
        size = _cover_dimensions(data)
        if not size:
            raise run.Wait("cover")
        return size[0] * size[1]

    if old and (
        not new
        or area(old.data) > area(new.data)
        or (tags == "old" and area(old.data) == area(new.data))
    ):
        if "cover" in song.locks:
            raise run.Wait("locked")
        song.copy_choice["cover_from_old"] = hashlib.sha256(old.data).hexdigest()
        return m.ANSWER_OLD_ART()
    return m.ANSWER_NEW_ART() if new else m.ANSWER_NO_ART()


def _scope(ctx: run.Context) -> None:
    # A one-song confirmation must still see the other songs of the delivery.
    with ctx.service.session_factory() as session:
        rows = InboxRepository(session).of_run(ctx.song.run_id)
        siblings = []
        for row in rows:
            if row.path.parent != ctx.song.path.parent or row.id == ctx.song.line:
                continue
            other = run.Track.read(run._load(session, inbox_key("song", row.path, row.run_id)))
            if other and other.original == str(row.path):
                siblings.append(other)
    run._album_scope(replace(ctx, tracks=[ctx.song, *siblings]))


def can_continue(ctx: run.Context) -> bool:
    """Never re-authorize a different pair or an old plan after a stop."""
    song = ctx.song
    answer = song.copy_answer
    try:
        if (
            not ctx.grant
            or ctx.grant.id != answer["grant"]
            or answer["rules"] != ctx.rules
            or answer["line"] != song.line
            or answer["run"] != song.run_id
            or answer["incoming"]["path"] != song.original
            or song.copy_choice != answer["choice"]
            or _identity(Path(song.compare_path)) != answer["library"]
            or _identity(song.path)["sha256"] != song.digest
        ):
            return False
        run._decision(ctx)
        if song.copy_choice["result"] != "both":
            fresh = replace(song, copy_choice={}, fields=dict(song.fields))
            check = replace(ctx, tracks=[fresh], recordings={}, whole={}, albums={}, members={})
            _scope(check)
            run._compare(check, keep=answer["keep"], tags=answer["tags"])
            if (
                fresh.compare_paths != song.compare_paths
                or fresh.copy_choice.get("result") != _RESULTS[answer["keep"]]
            ):
                return False
        return True
    except (KeyError, run.Wait, ValueError, OSError, RuntimeError):
        return False


def _explain(reason: str) -> str:
    specific = {
        "permission": m.ANSWER_APPLY,
        "server": m.ANSWER_SERVER,
        "several_copies": m.ANSWER_MORE,
        "recovery_full": m.INBOX_RUN_SPACE,
    }
    return (
        specific.get(reason)
        or m.COPY_QUESTIONS.get(reason)
        or m.REASONS.get(reason)
        or m.ANSWER_TROUBLE
    )()


def _places(
    keep: str, new: Path, old: Path, target: str, same_name: bool
) -> tuple[list[str], list[str]]:
    """Keep the short steps and their full paths in the order the files will move."""
    if keep == "old":
        return [m.ANSWER_LEAVE(old=old.name), m.ANSWER_RECOVERY(file=new.name)], [
            str(old),
            str(new),
        ]
    place = Path(target)
    move = m.ANSWER_REPLACE(
        new=new.name, folder=place.parent.name or str(place.parent), target=place.name
    )
    paths = f"{new}\n{target}"
    if keep == "both":
        return [move, m.ANSWER_BOTH()], [paths, str(old)]
    recovery = m.ANSWER_RECOVERY(file=old.name)
    if same_name:
        return [recovery, move], [str(old), paths]
    return [move, recovery], [paths, str(old)]


def _plan(
    service: AutomationService,
    row: ArrivedSong,
    keep: str,
    tags: str,
    permit: WriterPermit,
    created: int,
) -> tuple[run.Context, Doc]:
    rules = InboxRules(service.session_factory)
    folder = next((f for f in rules.folders() if f.path == row.folder), None)
    if not folder or not row.run_id:
        raise run.Wait("changed")
    if missing := missing_choice(folder.choices):
        raise run.Wait(missing)
    grant = rules.grant(folder.path)
    with service.session_factory() as session:
        saved = session.get(AppSettingModel, inbox_key("song", row.path, row.run_id))
        if not saved:
            raise run.Wait("changed")
        version = saved.updated_at.isoformat()
        song = run.Track.read(json.loads(saved.value))
        current = rules_now(folder.path, session)
        if (
            not song
            or not run._valid(song, row, folder)
            or song.line != row.id
            or song.pending
            or (
                song.state != "waits"
                or song.reason != "copy"
                or song.path != row.path
                or not song.compare_path
                or "file" in song.done
                or tuple(song.order) != run.step_names()
            )
        ):
            raise run.Wait("changed")
        if run._too_many(session, folder):
            raise run.Wait("daily_limit")
    if not grant or folder.permission != "given":
        raise run.Wait("permission")
    if song.rules != current or grant.id != song.grant_id:
        raise run.Wait("changed")
    clock = run._clock(service, folder.path)
    if clock.get("paused") or clock.get("reason") in run._STOPPED:
        raise run.Wait(clock.get("reason") or "person")
    ctx = run.Context(service, folder, grant, permit, datetime.now(UTC), [song], rules=current)
    incoming = _identity(song.path)
    if (incoming["sha256"], incoming["size"], incoming["modified"]) != (
        song.digest,
        song.size,
        song.modified,
    ):
        raise run.Wait("changed")
    old = Path(song.compare_path)
    previous = song.compare_paths or [str(old)]
    _scope(ctx)
    try:
        run._compare(ctx, keep=keep, tags=tags)
    except run.Wait as why:
        if why.reason == "copy" and song.question:
            raise run.Wait(song.question) from why
        raise
    if song.compare_paths != previous or song.copy_choice.get("result") != _RESULTS[keep]:
        raise run.Wait("changed")
    library = _identity(old)
    if library["sha256"] != song.copy_choice["digest"]:
        raise run.Wait("changed")
    settings = service._settings()
    if keep != "both" and (
        (settings.plex_enabled and settings.plex_sync_mode != "automatic")
        or service.media_server_operations.enabled()
    ):
        raise run.Wait("server")
    if keep != "old" and not folder.choices.move:
        raise run.Wait("destination")
    ctx.check_files()
    decision = run._decision(ctx)
    run._copies(service).check_removal(decision, song.path)
    details = []
    if keep == "new":
        details.extend([_TAGS[tags](), _cover(song, tags)])
    if keep != "old" and (song.fields or song.copy_choice.get("cover_from_old")):
        if "write" in song.done:
            raise run.Wait("review")
        run._write(ctx)
    plan = run._file(ctx, answering=True)
    target = "" if keep == "old" else str(plan.members[0].target_path)
    same_name = bool(target and plan.waits_for_copy)
    places, hints = _places(keep, song.path, old, target, same_name)
    if keep != "both":
        stays, goes = (song.path, old) if keep == "new" else (old, song.path)
        gone = run._copies(service).leaves_stars(stays, goes, wanted_or_not=True)
        details.append((m.ANSWER_STARS_GO if gone else m.ANSWER_CARRY)())
    effects = "\n".join([*places, *details, m.ANSWER_BACKUP()])
    song.copy_choice["answered"] = True
    answer = {
        "line": row.id,
        "run": row.run_id,
        "version": version,
        "grant": grant.id,
        "rules": current,
        "keep": keep,
        "tags": tags,
        "incoming": incoming,
        "library": library,
        "target": target,
        "same_name": same_name,
        "choice": song.copy_choice.copy(),
        "created": created,
        "move": plan.plan_id if target else "",
        "fields": song.fields.copy(),
    }
    # The arrival version changes in the same transaction that consumes the answer.
    # No preview record, file or pending write is created by looking.
    digest = hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()
    token = f"{row.id}.{keep}.{tags}.{created}.{digest}"
    song.intent = ""
    song.copy_answer = answer
    return ctx, {
        "status": "ready",
        "effects": effects,
        "path_hints": hints,
        "incoming": incoming,
        "library": library,
        "target": target,
        "confirmation_id": token,
    }


def preview(service: AutomationService, song: Path, keep: str, tags: str) -> Doc:
    if keep not in _RESULTS or tags not in _TAGS:
        raise ValueError(m.ANSWER_STALE())
    with service.session_factory() as session:
        row = InboxRepository(session).copy_question(song)
    if not row or row.path != song:
        return {"status": "stale", "effects": m.ANSWER_STALE()}
    try:
        ctx, shown = _plan(
            service, row, keep, tags, WriterPermit(service), int(datetime.now(UTC).timestamp())
        )
        shown["comparison"] = read_comparison(
            service, song, Path(ctx.song.compare_path), ctx.song.question
        )
        return shown
    except (run.Wait, CopyStaysError) as reason:
        if reason.reason in run._STOPPED:
            return {"status": "blocked", "effects": _explain(reason.reason), "resume": True}
        if isinstance(reason, run.Wait) and reason.reason in {
            "library_short",
            "delivery_short",
            "album_folder",
            "album_uncertain",
        }:
            return {
                "status": "blocked",
                "effects": run.album_message(reason.reason, reason.album),
                "blocked_choice": keep,
            }
        return {"status": "blocked", "effects": _explain(reason.reason)}
    except (OSError, RuntimeError, ValueError):
        return {"status": "blocked", "effects": m.ANSWER_TROUBLE()}


def execute(
    service: AutomationService,
    confirmation_id: str,
    actor: str,
    *,
    checkpoint: run.Checkpoint | None = None,
) -> Doc:
    stale = {"status": "stale", "message": m.ANSWER_STALE()}
    if not may_write(service) or not (permit := WriterPermit.admit(service)):
        return {"status": "not_writer"}
    try:
        number, keep, tags, stamp, _digest = confirmation_id.split(".")
        line, created = int(number), int(stamp)
        if (
            keep not in _RESULTS
            or tags not in _TAGS
            or not 0 < line < 2**63
            or not 0 <= int(datetime.now(UTC).timestamp()) - created <= 600
        ):
            return stale
    except ValueError:
        return stale
    with service.operation_runs.fenced(permit):
        with service.session_factory() as session:
            row = InboxRepository(session).copy_question(line)
        if not row:
            return stale
        with run._LOCK:
            if row.folder in run._BUSY:
                return {"status": "busy"}
            run._BUSY.add(row.folder)
        try:
            try:
                ctx, shown = _plan(service, row, keep, tags, permit, created)
            except (run.Wait, OSError, RuntimeError, ValueError):
                return stale
            if shown["confirmation_id"] != confirmation_id:
                return stale
            song = ctx.song
            song.copy_answer.update(when=ctx.now.isoformat(), by=actor, digest=_digest)
            song.state, song.reason, song.step = "working", "", "compare"
            song.done["compare"] = {}
            ctx.checkpoint = checkpoint
            ctx.save(intent=True, answering=True)
            if checkpoint:
                checkpoint(0, 1, "compare")
            run._run(ctx, run.steps(), "")
            return {"status": song.state, "message": run._message(song.reason)}
        except run.Stop as stopped:
            return {"status": "waits", "message": _explain(stopped.reason)}
        finally:
            with run._LOCK:
                run._BUSY.discard(row.folder)
