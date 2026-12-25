"""The audio tools over the trial's workshop songs: each check, one change and its Undo, asked of
BeatNeat itself without a window.

Started by ``tests/integration/test_trial_copy.py`` behind the trial's walls, never by hand, over
a throwaway trial. The answers go to ``logs/audio-tools.json``. After every Undo the songs must be
byte for byte what they were.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sys
import traceback
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.trial import answers, isolation, lock, servers, window, workshop


class AudioTools:
    def __init__(self, service: Any, music: Path) -> None:
        self.service = service
        self.music = music
        self.operations = {item["name"] for item in self.ask("system.capabilities")["operations"]}

    # -- asking ----------------------------------------------------------------------------------

    def ask(self, operation: str, **arguments: Any) -> dict[str, Any]:
        result: dict[str, Any] = self.service.invoke(operation, arguments)
        return result

    def job(self, operation: str, **arguments: Any) -> dict[str, Any]:
        run = self.service.submit_operation_run(operation, arguments, transport="desktop")
        while run["status"] in ("queued", "running"):
            run = self.service.get_operation_run(str(run["run_id"]), wait_seconds=1.0)
        if run["status"] != "completed":
            raise RuntimeError(f"{operation} ended as {run['status']}: {run.get('error')}")
        found: dict[str, Any] = {**run["result"], "job": str(run["run_id"])}
        return found

    def undo(self, done: dict[str, Any]) -> None:
        """Undo as the answer of a change names it."""

        answer = self.ask(done["undo"]["operation"], **done["undo"]["arguments"])
        if answer.get("failed_count") or answer.get("not_started_count"):
            raise RuntimeError(f"Not all was undone: {answer}")

    def songs(self, folder: str, *suffixes: str) -> list[str]:
        return [
            str(path)
            for path in sorted((self.music / folder).rglob("*"))
            if path.is_file() and (not suffixes or path.suffix in suffixes)
        ]

    def everything(self) -> dict[str, str]:
        return {
            path.relative_to(self.music).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(self.music.rglob("*"))
            if path.is_file()
        }

    def changed_since(self, before: dict[str, str]) -> list[str]:
        now = self.everything()
        return sorted(
            name.rsplit("/", 1)[-1]
            for name in before.keys() | now.keys()
            if before.get(name) != now.get(name)
        )

    # -- the tools -------------------------------------------------------------------------------

    def repairs(self) -> dict[str, Any]:
        if "audio.repair_files.preview" in self.operations:
            return self._repair_files()
        found: dict[str, Any] = {}
        for name, suffix in (
            ("repair_duration_header", ".mp3"),
            ("rebuild_flac", ".flac"),
            ("repair_mp4_container", ".m4a"),
        ):
            before, paths = self.everything(), self.songs(workshop.REPAIRS, suffix)
            preview = self.ask(f"audio.{name}.preview", paths=paths)
            ready = [item["path"] for item in preview["items"] if item["status"] == "ready"]
            done = self.job(
                f"audio.{name}.execute", paths=paths, confirmation_id=preview["confirmation_id"]
            )
            written = self.changed_since(before)
            self.undo(done)
            found[name] = {
                "ready": names(ready),
                "changed": written,
                "after_undo": self.changed_since(before),
            }
        before, paths = self.everything(), self.songs(workshop.REPAIRS, ".mp3")
        preview = self.ask("audio.repair_truncated_frames.preview", paths=paths)
        ready = [item["path"] for item in preview["items"] if item.get("repairable")]
        done = self.ask(
            "audio.repair_truncated_frames.execute", paths=ready, preview_id=preview["preview_id"]
        )
        written = self.changed_since(before)
        for item in done["items"]:
            self.ask("audio.repair.undo", operation_id=item["operation_id"])
        found["repair_truncated_frames"] = {
            "ready": names(ready),
            "changed": written,
            "after_undo": self.changed_since(before),
        }
        return found

    def _repair_files(self) -> dict[str, Any]:
        before, paths = self.everything(), self.songs(workshop.REPAIRS)
        preview = self.ask("audio.repair_files.preview", paths=paths)
        asking = [item["path"] for item in preview["items"] if item["status"] == "needs_choice"]
        chosen = {"paths": paths, "accept_possible_loss": asking}
        preview = self.ask("audio.repair_files.preview", **chosen)
        done = self.job(
            "audio.repair_files.execute", **chosen, confirmation_id=preview["confirmation_id"]
        )
        written = self.changed_since(before)
        self.undo(done)
        return {
            "repair_files": {
                "asked": names(asking),
                "ready": {
                    Path(item["path"]).name: [
                        step["kind"] for step in item["repairs"] if step["status"] == "ready"
                    ]
                    for item in preview["items"]
                    if item["status"] == "ready"
                },
                "changed": written,
                "after_undo": self.changed_since(before),
            }
        }

    def integrity(self) -> dict[str, Any]:
        audit = self.ask(
            "library.integrity_audit",
            paths=[*self.songs(workshop.REPAIRS), *self.songs(workshop.SAFE)],
        )
        before = self.ask("library.integrity_recheck.run", count_only=True)["outdated"]
        self.job("library.integrity_recheck.run")
        after = self.ask("library.integrity_recheck.run", count_only=True)["outdated"]
        return {
            "states": {Path(item["path"]).name: item["state"] for item in audit["results"]},
            "to_check_again": [before, after],
        }

    def leveling(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for method in ("tags", "mp3"):
            before = self.everything()
            request = {
                "scope": {"folder": str(self.music / workshop.LOUDNESS)},
                "method": method,
                "missing_only": False,
            }
            measured = self.job("library.leveling.measure", request=request)
            preview = self.ask("library.leveling.preview", measurement_run_id=measured["job"])
            done = self.job("library.leveling.execute", confirmation_id=preview["confirmation_id"])
            written = self.changed_since(before)
            for item in done["items"]:
                if item.get("operation_id"):
                    self.ask("library.leveling.undo", operation_id=item["operation_id"])
            found[method] = {
                "gains": {
                    Path(item["source"]).name: item["track_gain_db"]
                    for item in preview["items"]
                    if item["status"] == "ready"
                },
                "changed": written,
                "after_undo": self.changed_since(before),
            }
        return found

    def trim(self) -> dict[str, Any]:
        self.job("audio.trim.find")
        rows = self.ask("audio.trim.findings")["items"]
        before = self.everything()
        requests = [row["request"] for row in rows if row["confidence"] in ("sure", "likely")]
        preview = self.ask("audio.trim.preview", requests=requests)
        done = self.job(
            "audio.trim.execute", requests=requests, confirmation_id=preview["confirmation_id"]
        )
        written = self.changed_since(before)
        self.undo(done)
        return {
            "found": {Path(row["path"]).name: row["confidence"] for row in rows},
            "changed": written,
            "after_undo": self.changed_since(before),
        }

    def tempo_key(self) -> dict[str, Any]:
        scope = {"folder": str(self.music / workshop.CLOCKWORK)}
        run = self.job("library.tempo_key.batch.measure", scope=scope)["job"]
        rows = self.ask("library.tempo_key.batch.results", run_id=run, limit=256)["items"]
        paths = [row["path"] for row in rows if row["tag_comparison"]["proposed"]]
        return {
            "measured": {
                Path(row["path"]).name: [
                    row["tag_comparison"]["proposed"].get("bpm"),
                    row["tag_comparison"]["proposed"].get("initial_key"),
                ]
                for row in rows
            },
            **self._write_measured("library.tempo_key.batch", run, paths),
        }

    def mood(self) -> dict[str, Any]:
        everywhere = self.job("library.mood.batch.measure", scope={"library": True})["job"]
        rows = self.ask("library.mood.batch.results", run_id=everywhere, limit=256)["items"]
        clockwork = {row["path"]: row for row in rows if workshop.CLOCKWORK in posix(row["path"])}
        found: dict[str, Any] = {
            "statuses": Counter(row["status"] for row in rows),
            "moods": Counter(row["mood"] for row in rows if row.get("mood")),
            "clockwork": {Path(path).name: row.get("mood") for path, row in clockwork.items()},
        }
        paths = [path for path, row in clockwork.items() if row["tag_comparison"]["proposed"]]
        if "library.mood.batch.preview" in self.operations:
            return found | self._write_measured("library.mood.batch", everywhere, paths)
        before = self.everything()
        preview = self.ask("library.mood.preview", path=paths[0])
        done = self.ask(
            "library.mood.execute", path=paths[0], confirmation_id=preview["confirmation_id"]
        )
        written = self.changed_since(before)
        self.ask("review.undo", operation_id=done["operation_id"])
        return found | {"changed": written, "after_undo": self.changed_since(before)}

    def _write_measured(self, operation: str, run: str, paths: list[str]) -> dict[str, Any]:
        before = self.everything()
        preview = self.ask(f"{operation}.preview", run_id=run, paths=paths)
        done = self.job(f"{operation}.execute", confirmation_id=preview["confirmation_id"])
        written = self.changed_since(before)
        for item in done["items"]:
            if item.get("operation_id"):
                self.ask("review.undo", operation_id=item["operation_id"])
        return {"changed": written, "after_undo": self.changed_since(before)}

    def look_alikes(self) -> dict[str, Any]:
        groups = self.ask("duplicates.groups.list")["items"]
        mine = [
            group
            for group in groups
            if any(workshop.COPIES in posix(member["path"]) for member in group["members"])
        ]
        before = self.everything()
        group = mine[0]
        digest = group["fingerprint_digest"]
        poorest = next(
            member["path"] for member in group["members"] if "(old)" in Path(member["path"]).name
        )
        preview = self.ask("duplicates.recycle.preview", fingerprint_digest=digest, path=poorest)
        done = self.ask(
            "duplicates.recycle.execute",
            fingerprint_digest=digest,
            path=poorest,
            confirmation_id=preview["confirmation_id"],
        )
        written = self.changed_since(before)
        self.ask("duplicates.restore", operation_id=done["operation_id"])
        best = {
            row["inventory_record_id"]
            for one in mine
            for row in one["keep_assessments"]
            if row["recommended"]
        }
        return {
            "groups": len(groups),
            "best": names(
                member["path"]
                for one in mine
                for member in one["members"]
                if member["inventory_record_id"] in best
            ),
            "copies": [
                names(member["path"] for member in one["members"])
                for one in sorted(mine, key=lambda one: str(one["members"][0]["path"]))
            ],
            "changed": written,
            "after_undo": self.changed_since(before),
        }

    def changed_files(self) -> dict[str, Any]:
        self.job("library.changed_files.run", speed="fast")

        def shown(outcome: str) -> dict[str, dict[str, Any]]:
            answer = self.ask("library.changed_files.results", outcome=outcome)
            return {Path(item["path"]).name: item for item in answer["items"]}

        looks = shown("needs_look")
        found: dict[str, Any] = {
            "needs_look": {name: item["result"] for name, item in looks.items()},
            "saved_since": {name: item["result"] for name, item in shown("saved_since").items()},
        }
        one = next(name for name in looks if "Other bytes" in name)
        agreed = self.job(
            "library.changed_files.run", selected=[looks[one]["accept"]], give_up=True
        )["job"]
        found["accepted"] = sorted(looks.keys() - shown("needs_look").keys())
        if "library.changed_files.undo.preview" in self.operations:
            preview = self.ask("library.changed_files.undo.preview", run_id=agreed)
            self.job(
                "library.changed_files.undo.execute",
                run_id=agreed,
                confirmation_id=preview["confirmation_id"],
            )
            found["listed_after_undo"] = sorted(shown("needs_look"))
        return found

    def backup_compare(self) -> dict[str, Any]:
        def rows(**options: Any) -> dict[str, list[str]]:
            found: dict[str, list[str]] = {}
            for row in self.ask("library.backup_compare.audit", **options)["rows"]:
                found.setdefault(row["class"], []).append(
                    f"{Path(row['library_path']).name}: {row['kind']}"
                )
            return {name: sorted(texts) for name, texts in found.items()}

        quick = self.ask("library.backup_compare.audit")
        back = [row["restore_operation_id"] for row in quick["rows"] if row["restore_operation_id"]]
        before = self.everything()
        preview = self.ask("library.recovery.restore.preview", operation_ids=back)
        done = self.job(
            "library.recovery.restore.execute",
            operation_ids=back,
            confirmation_id=preview["confirmation_id"],
        )
        found = {
            "by_size": rows(),
            "unchanged": quick["counts"]["unchanged"],
            "brought_back": self.changed_since(before),
        }
        if "library.recovery.restore.undo.preview" in self.operations:
            preview = self.ask(
                "library.recovery.restore.undo.preview",
                restore_run_id=done["undo"]["restore_run_id"],
            )
            self.job(
                "library.recovery.restore.undo.execute",
                restore_run_id=done["undo"]["restore_run_id"],
                confirmation_id=preview["confirmation_id"],
            )
            found["changed_after_undo"] = self.changed_since(before)
        return found

    def replace_from_backup(self) -> dict[str, Any]:
        before = self.everything()
        paths = [
            str(self.music / workshop.song(workshop.SAFE, "Scratched").path),
            str(self.music / "Mixed bag/Damaged/Scratched record.flac"),
            str(self.music / "Mixed bag/Damaged/Broken tape.mp3"),
        ]
        preview = self.ask("audio.replace_from_backup.preview", paths=paths)
        done = self.job(
            "audio.replace_from_backup.execute",
            paths=paths,
            confirmation_id=preview["confirmation_id"],
        )
        written = self.changed_since(before)
        self.undo(done)
        return {"changed": written, "after_undo": self.changed_since(before)}

    def convert(self) -> dict[str, Any]:
        before = self.everything()
        request = {
            "scope": {"folder": str(self.music / workshop.FORMATS)},
            "target": "mp3",
            "mp3_preset": "v0",
            "location": "replace",
        }
        plan = self.ask("library.convert_formats.plan", request=request)
        preview = self.ask("library.convert_formats.preview", request=request)
        done = self.job(
            "library.convert_formats.execute", confirmation_id=preview["confirmation_id"]
        )
        written = self.changed_since(before)
        for item in done["items"]:
            self.ask("library.convert_formats.undo", operation_id=item["id"])
        return {
            "planned": plan["potential_count"],
            "changed": written,
            "after_undo": self.changed_since(before),
        }

    TOOLS = (
        repairs,
        integrity,
        leveling,
        trim,
        tempo_key,
        mood,
        look_alikes,
        convert,
        replace_from_backup,
        changed_files,
        backup_compare,
    )


def names(paths: Any) -> list[str]:
    return sorted(Path(str(path)).name for path in paths)


def posix(path: str) -> str:
    return Path(path).as_posix()


def main() -> int:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    data = isolation.active().data
    answers.install(servers.folder_of(data))
    found: dict[str, Any] = {}
    log = (data / "logs" / "audio-tools.txt").open("w", encoding="utf-8", buffering=1)
    with (
        log,
        contextlib.redirect_stdout(log),
        contextlib.redirect_stderr(log),
        lock.held(data),
        window.made_up_servers(data) as ports,
    ):
        window.connect_settings(data, ports)
        service = AutomationService.open(AppPaths.from_platform())
        try:
            tools = AudioTools(service, data / "home" / "Music")
            for tool in AudioTools.TOOLS:
                try:
                    found[tool.__name__] = tool(tools)
                except Exception:
                    traceback.print_exc()
                    found[tool.__name__] = {"error": traceback.format_exc(limit=-3)}
        finally:
            service.close()
    text = json.dumps(found, default=str, ensure_ascii=False, indent=1)
    (data / "logs" / "audio-tools.json").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
