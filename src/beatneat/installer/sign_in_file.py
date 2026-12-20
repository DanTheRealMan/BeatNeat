"""Small, bounded sign-in images shared by guided setup and the installed app."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from beatneat.installer.layout import move_without_replace
from beatneat.installer.native_receipt import plain_file
from beatneat.installer.system import ShortcutSpec, SystemActions, shortcut_sidecar

_LIMIT = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Image:
    data: bytes
    mode: int

    def json(self) -> dict[str, str | int]:
        return {"bytes": base64.b64encode(self.data).decode("ascii"), "mode": self.mode}

    @classmethod
    def read(cls, path: Path) -> Image | None:
        if any(parent.is_symlink() or parent.is_junction() for parent in path.parents):
            raise OSError("The sign-in folder is redirected.")
        try:
            data = plain_file(path, _LIMIT)
            return cls(data, stat.S_IMODE(path.stat().st_mode))
        except FileNotFoundError:
            return None
        except ValueError as exc:
            raise OSError("The sign-in file is not a regular setup entry.") from exc

    @classmethod
    def parse(cls, raw: object) -> Image | None:
        if raw is None:
            return None
        if not isinstance(raw, dict) or not isinstance(raw.get("bytes"), str):
            raise OSError("The saved sign-in image is invalid.")
        data = base64.b64decode(raw["bytes"], validate=True)
        mode = raw.get("mode")
        if not data or len(data) > _LIMIT or not isinstance(mode, int) or not 0 <= mode <= 0o777:
            raise OSError("The saved sign-in image is invalid.")
        return cls(data, mode)


def fingerprint(*images: Image | None) -> str:
    parts = [i.json() if i else None for i in images]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("ascii")).hexdigest()


def publish(path: Path, expected: Image | None, desired: Image | None) -> None:
    """Publish only into a vacant name. Never unlink another writer's replacement."""
    # Windows derives executable mode bits from the extension. Keep them
    # during both moves so a .cmd still verifies after it has been renamed.
    suffix = ".tmp.cmd" if os.name == "nt" and path.suffix == ".cmd" else ".tmp"
    if Image.read(path) != expected:
        raise OSError("The sign-in entry changed. Review it in setup.")
    if expected == desired:
        return
    if expected is not None:
        holding = path.with_name(f".{uuid4().hex}{suffix}")
        move_without_replace(path, holding)
        try:
            if Image.read(holding) != expected:
                raise OSError("The sign-in entry changed during the move.")
        except Exception:
            move_without_replace(holding, path)
            raise
        holding.unlink()
    if desired is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        stage = path.with_name(f".{uuid4().hex}{suffix}")
        handle = stage.open("xb")
        try:
            with handle as stream:
                stream.write(desired.data)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                stage.chmod(desired.mode)
            if Image.read(stage) != desired:
                raise OSError("Could not verify the new sign-in entry.")
            move_without_replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)


def prepared(
    system: SystemActions, spec: ShortcutSpec, *, sandbox: Path | None = None
) -> tuple[Image, Image | None]:
    """Generate the exact bytes away from Startup before journaling intent."""
    path = Path(spec.path)
    with TemporaryDirectory(dir=sandbox) as folder:
        staged = Path(folder) / path.name
        system.create_shortcut(replace(spec, path=str(staged)))
        before = Image.read(staged)
        check = system.read_shortcut(staged)
        if (
            not before
            or not check
            or (check.target, check.arguments) != (spec.target, spec.arguments)
            or Image.read(staged) != before
        ):
            raise OSError("Setup could not verify the new sign-in command.")
        if staged.suffix == ".lnk":
            return before, None
        # The text description carries the intended final path.
        sidecar = shortcut_sidecar(staged)
        sidecar.write_text(json.dumps(spec.to_json(), indent=2), encoding="utf-8")
        return before, Image.read(sidecar)
