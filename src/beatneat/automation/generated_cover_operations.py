"""``artwork.generated.render``: a generated text cover drawn for a reviewer (0.7.92).

A generated text cover's address is its own specification, ``mp3gen:text-cover/v1/<base64url
JSON>`` (``providers/generated_cover``): the writer's ``generated`` image client draws it instead
of downloading anything, so no reviewer tool can fetch it. This read-only operation draws it
with that same client (the same renderer, the same 1,000 px size, the same bytes the writer
fetches and a pin's SHA-256 names) and returns the PNG: base64 bytes with their size, SHA-256 and
perceptual hash, what the writer embeds of it under the current ``artwork_max_dimension``, the
pin target a reviewer passes to Full Auto's ``artwork_choices`` or ``artwork.cover_only``, and,
when the caller names an ``output_path``, the PNG saved there.

Nothing in the library or the database changes; the only file written is the one the caller
names (validated like a settings profile export: an absolute ``.png`` path in an existing folder,
no link, an existing file only with ``replace_existing``; written to a temporary name and moved
into place).
"""

from __future__ import annotations

import base64
import hashlib
import os
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Final

from PIL import Image

from beatneat.application import exact_files
from beatneat.automation.reviewed_cover_evidence import cover_fingerprint
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.providers.generated_cover import (
    GENERATED_PROVIDER,
    GENERATED_SIZE,
    GeneratedCoverError,
    GeneratedCoverImageClient,
    GeneratedCoverSpec,
)

_MAX_IMAGE_BYTES: Final = 25_000_000
_MAX_PATH_LENGTH: Final = 32_767
_SPEC_FIELDS: Final = frozenset({"album", "artist", "year"})


def generated_cover_spec(url: object, spec: object) -> GeneratedCoverSpec:
    """The cover a caller names: its ``mp3gen:`` address or its spec (album, artist, year)."""

    if (url is None) == (spec is None):
        raise ValueError(
            "Name the generated cover by its url (mp3gen:text-cover/v1/...) or by its spec "
            "({album, artist, year}), not both."
        )
    if url is not None:
        if not isinstance(url, str) or not url.startswith("mp3gen:"):
            raise ValueError(
                "Choose the address of a generated text cover from the representative-cover "
                "results. For a cover hosted online, use artwork search or the image provider."
            )
        try:
            return GeneratedCoverSpec.from_url(url)
        except GeneratedCoverError as exc:
            raise ValueError(f"url is not a valid generated text cover address: {exc}") from None
    if not isinstance(spec, Mapping):
        raise ValueError("spec is an object: {album, artist, year}.")
    unknown = sorted(set(spec) - _SPEC_FIELDS)
    if unknown:
        raise ValueError(f"spec takes album, artist and year only (not {', '.join(unknown)}).")
    album, artist, year = spec.get("album"), spec.get("artist", ""), spec.get("year")
    if not isinstance(album, str) or (artist is not None and not isinstance(artist, str)):
        raise ValueError("spec names its album (text) and optionally its artist (text).")
    if year is not None and not isinstance(year, str | int):
        raise ValueError("spec's year is four digits.")
    try:
        return GeneratedCoverSpec(
            album=album,
            artist=artist or "",
            year=None if year is None else str(year),
        )
    except GeneratedCoverError as exc:
        raise ValueError(str(exc)) from None


@dataclass(frozen=True, slots=True)
class _Output:
    path: Path
    previous: exact_files.Content | None = None


def _output_target(value: object, *, replace_existing: bool) -> _Output:
    """The caller's ``output_path``, validated (see the module)."""

    if not isinstance(value, str | Path) or not str(value) or str(value) != str(value).strip():
        raise ValueError("output_path must be the absolute path of a .png file.")
    text = str(value)
    if len(text) > _MAX_PATH_LENGTH or "\x00" in text:
        raise ValueError("output_path is too long or contains a NUL character.")
    target = Path(text).expanduser()
    if not target.is_absolute():
        raise ValueError(f"output_path must be absolute: {text}")
    if target.suffix.casefold() != ".png":
        raise ValueError(f"output_path must name a .png file: {target.name}")
    parent = target.parent
    if not parent.is_dir() or parent.is_symlink():
        raise ValueError(f"The folder of output_path does not exist: {parent}")
    if target.is_symlink():
        raise ValueError("output_path must not be a symbolic link.")
    if target.exists():
        if not replace_existing:
            raise ValueError(
                f"output_path already exists: {target} (pass replace_existing to replace it)."
            )
        if not target.is_file():
            raise ValueError(f"output_path is not a file: {target}")
        with exact_files.hold(target) as old:
            return _Output(target, old.data)
    return _Output(target)


def _save(output: _Output, data: bytes) -> None:
    target = output.path
    temporary = target.with_name(
        bounded_operation_name(
            stem=target.name, token=uuid.uuid4().hex, marker="tmp", parent=target.parent
        )
    )
    proof = len(data), hashlib.sha256(data).hexdigest()
    created = None
    try:
        with temporary.open("xb") as handle:
            created = os.fstat(handle.fileno())
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if output.previous is None:
            exact_files.move(temporary, target, proof, approved=created)
        else:
            exact_files.replace(
                temporary,
                target,
                current=output.previous,
                incoming=proof,
            )
        with exact_files.hold(target, proof):
            pass
    except OSError as exc:
        if created is not None:
            with suppress(OSError):
                exact_files.retire(temporary, proof, approved=created)
        raise ValueError(
            f'Check "{target}" before exporting the cover again. The save could not be verified.'
        ) from exc


def render_generated_cover_document(
    *,
    url: object = None,
    spec: object = None,
    output_path: object = None,
    replace_existing: bool = False,
    include_data: bool = True,
    maximum_dimension: int,
    embedded_artwork: Any,
) -> dict[str, Any]:
    """The named generated cover, drawn as the writer draws it (``artwork.generated.render``).

    ``embedded_artwork`` is the writer's ``_embedded_artwork`` (what it embeds of an image for a
    file under ``maximum_dimension``), so the result says what an MP3 would carry.
    """

    cover = generated_cover_spec(url, spec)
    target = (
        None
        if output_path is None
        else _output_target(output_path, replace_existing=bool(replace_existing))
    )
    address = cover.url()
    # The writer's own client: the same renderer and size, so the same bytes it would embed.
    image = GeneratedCoverImageClient().fetch(address, maximum_bytes=_MAX_IMAGE_BYTES)
    data = image.data
    sha256 = hashlib.sha256(data).hexdigest()
    fingerprint = cover_fingerprint(data)
    perceptual_hash = None if fingerprint is None else fingerprint.perceptual_hash
    embedded = embedded_artwork(
        data, image.content_type, maximum_dimension, source_path=Path("cover.mp3")
    )
    with Image.open(BytesIO(embedded.data)) as decoded:
        embedded_width, embedded_height = decoded.size
    result: dict[str, Any] = {
        "url": address,
        "spec": cover.document(),
        "provider_key": GENERATED_PROVIDER,
        "image_id": cover.image_id(),
        "representative": True,
        "representative_kind": "generated_text_cover",
        "content_type": image.content_type,
        "width": image.width,
        "height": image.height,
        "drawn_size": GENERATED_SIZE,
        "byte_count": len(data),
        "sha256": sha256,
        "perceptual_hash": perceptual_hash,
        "embedded": {
            "content_type": embedded.mime_type,
            "width": embedded_width,
            "height": embedded_height,
            "byte_count": len(embedded.data),
            "sha256": hashlib.sha256(embedded.data).hexdigest(),
            "maximum_dimension": maximum_dimension,
            "same_bytes": embedded.data == data,
        },
        # What a reviewer pins (Full Auto's artwork_choices, artwork.cover_only).
        "pin_target": {
            "provider_key": GENERATED_PROVIDER,
            "image_id": cover.image_id(),
            "image_url": address,
            "sha256": sha256,
            "perceptual_hash": perceptual_hash,
            "representative_kind": "generated_text_cover",
        },
        "media_changed": False,
    }
    if include_data:
        result["png_base64"] = base64.b64encode(data).decode("ascii")
    if target is not None:
        _save(target, data)
        result["output_path"] = str(target.path)
    return result


__all__ = ["generated_cover_spec", "render_generated_cover_document"]
