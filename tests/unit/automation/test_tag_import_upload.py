"""The CSV preview accepts caller-supplied bytes only."""

from __future__ import annotations

from base64 import b64encode
from pathlib import Path

import pytest
from pydantic import ValidationError

from beatneat.application.tag_import import (
    TAG_IMPORT_MAX_BYTES,
    TagImportError,
    read_tag_import_file,
)
from beatneat.automation.tag_import import TagImportPreviewRequest

_REQUEST = {
    "encoding": "utf-8-sig",
    "identity_column": "Track",
    "identity_kind": "id",
    "field_columns": {"Title": "title"},
}


def test_upload_decodes_bytes_and_does_not_display_the_csv_in_model_repr() -> None:
    data = b"Track,Title\n1,Example\r\n"
    encoded = b64encode(data).decode("ascii")
    request = TagImportPreviewRequest.model_validate({**_REQUEST, "csv_base64": encoded})
    assert request.data() == data
    assert encoded not in repr(request)
    assert request.columns().field_columns == {"Title": "title"}


def test_invalid_base64_and_host_file_arguments_are_refused_without_echoing_them() -> None:
    invalid = "example+bad@base64"
    request = TagImportPreviewRequest.model_validate({**_REQUEST, "csv_base64": invalid})
    with pytest.raises(TagImportError, match="base64") as error:
        request.data()
    assert invalid not in str(error.value)
    with pytest.raises(ValidationError, match="Extra inputs"):
        TagImportPreviewRequest.model_validate(
            {**_REQUEST, "csv_base64": "YQ==", "csv_path": "private.txt"}
        )


def test_path_read_has_the_same_byte_limit_as_an_inline_upload(tmp_path: Path) -> None:
    path = tmp_path / "tags.csv"
    sample = b"track,title\n1,Song"
    path.write_bytes(sample)
    assert read_tag_import_file(path) == sample
    with path.open("wb") as handle:
        handle.truncate(TAG_IMPORT_MAX_BYTES + 1)
    with pytest.raises(TagImportError, match="too large"):
        read_tag_import_file(path)
