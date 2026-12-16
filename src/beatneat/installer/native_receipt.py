"""The native installer's retained-program record, separate from library data."""

from __future__ import annotations

import json
import re
import stat
from dataclasses import dataclass
from pathlib import Path


def plain_file(path: Path, limit: int) -> bytes:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or info.st_size > limit
    ):
        raise ValueError(f"Setup cannot verify the file at {path}.")
    with path.open("rb") as file:
        data = file.read(limit + 1)
    if len(data) != info.st_size:
        raise ValueError(f"The file at {path} changed during verification.")
    return data


@dataclass(frozen=True, slots=True)
class NativeReceipt:
    root: Path
    old: Path
    scope: str
    nonce: str
    sign_in: bool
    files: dict[str, str]
    sign_in_hash: str

    @property
    def held(self) -> Path:
        return self.old.with_name(f"{self.old.name}.previous-{self.nonce}")

    @classmethod
    def read(cls, root: Path) -> NativeReceipt | None:
        source = root / ".beatneat-previous.json"
        try:
            data = plain_file(source, 2 * 1024 * 1024)
        except FileNotFoundError:
            return None
        record = json.loads(data)
        if not isinstance(record, dict):
            raise ValueError(f"Setup could not read {source}.")
        old, nonce, files = record.get("Old"), record.get("Nonce"), record.get("Files")
        if (
            record.get("Version") != 1
            or record.get("Scope") not in ("User", "Machine")
            or not isinstance(record.get("SignIn"), bool)
            or not isinstance(record.get("New"), str)
            or Path(record["New"]) != root
            or not isinstance(old, str)
            or not Path(old).is_absolute()
            or not Path(old).name
            or ".." in Path(old).parts
            or not isinstance(nonce, str)
            or not re.fullmatch("[a-f0-9]{32}", nonce)
            or not isinstance(files, dict)
            or "MP3 Cleaner.exe" not in files
            or any(
                not isinstance(value, str)
                or (value != "" if name.endswith("/") else not re.fullmatch("[a-f0-9]{64}", value))
                for name, value in files.items()
            )
        ):
            raise ValueError(f"Setup cannot verify the previous program recorded at {source}.")
        return cls(
            root,
            Path(old),
            record["Scope"],
            nonce,
            record["SignIn"],
            files,
            str(record.get("SignInHash", "")),
        )
