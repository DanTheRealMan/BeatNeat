"""0.8.37 (part LA): four transaction errors are structured refusals, never a crash.

Until 0.8.37 a refused cover write (``ArtworkMutationError``), duplicate removal
(``DuplicateRecycleError``), lossless conversion (``LosslessConversionError``) or folder-art move
(``FolderArtError``) reached an HTTP client as an unhandled 500 and an MCP client as an opaque
"Error executing tool". Each is now a 409 with its own code on every route and tool, and a failed
operation run records the same. Fakes only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.duplicate_recycle import DuplicateRecycleError
from beatneat.application.folder_art import FolderArtError
from beatneat.application.lossless_conversion import LosslessConversionError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.runs import error_document
from beatneat.automation.service import AutomationService, _capability_effects
from beatneat.automation.transaction_refusals import transaction_refusal_detail

pytestmark = pytest.mark.allow_loopback

TOKEN = "transaction-refusal-test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}

CASES = [
    (
        ArtworkMutationError("Artwork mutation refuses a changed source."),
        "artwork.embed.execute",
        "artwork_write_failed",
    ),
    (
        DuplicateRecycleError("The kept copy changed; nothing was moved."),
        "library.duplicates.remove.execute",
        "duplicate_removal_refused",
    ),
    (
        LosslessConversionError("The FLAC did not decode to the same audio; nothing changed."),
        "library.convert_lossless.execute",
        "lossless_conversion_refused",
    ),
    (
        FolderArtError("The folder image changed after its preview."),
        "library.folder_art.quarantine.execute",
        "folder_art_refused",
    ),
]


@pytest.fixture(autouse=True)
def _forget_the_raised_cases() -> Iterator[None]:
    """The CASES errors live as long as this module. Raised, each kept its traceback, whose
    frames held that test's API app or MCP server: 8 of them stayed alive for the rest of an
    xdist worker's run, with their 12,000 schema validators (0.9.2, L-SPLIT-AUTOMATION)."""
    yield
    for error, _operation, _code in CASES:
        error.__traceback__ = None
        error.__context__ = None


def _service(error: Exception) -> Mock:
    service = Mock(spec=AutomationService)
    service.activity = ActivityRegistry(effects=_capability_effects())
    service.writer_readiness = None
    service.invoke.side_effect = error
    return service


@pytest.mark.parametrize(("error", "operation", "code"), CASES, ids=[case[2] for case in CASES])
def test_http_answers_a_refused_transaction_with_a_structured_409(
    error: Exception, operation: str, code: str
) -> None:
    with TestClient(create_api_app(_service(error), api_token=TOKEN)) as client:
        response = client.post(
            f"/v1/operations/{operation}",
            json={"arguments": {"confirmation_id": "c"}},
            headers=HEADERS,
        )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail == {"error": code, "message": str(error), "cause": None}


@pytest.mark.parametrize(("error", "operation", "code"), CASES, ids=[case[2] for case in CASES])
def test_mcp_reports_a_refused_transaction_as_a_typed_409(
    error: Exception, operation: str, code: str
) -> None:
    server = create_mcp_server(_service(error))

    async def exercise() -> str:
        async with Client(server) as client:
            result = await client.call_tool(
                "operation_call", {"operation": operation, "arguments": {}}
            )
            assert result.is_error is True
            return " ".join(getattr(item, "text", "") for item in result.content)

    detail = json.loads(asyncio.run(exercise()).split(": ", 1)[1])
    assert detail["status"] == 409
    assert detail["error"] == code
    assert detail["message"] == str(error)


def test_mcp_reports_a_refused_metadata_write_as_well() -> None:
    error = MetadataMutationError("The source changed after the preview.")
    error.__cause__ = OSError("sharing violation")
    server = create_mcp_server(_service(error))

    async def exercise() -> str:
        async with Client(server) as client:
            result = await client.call_tool(
                "operation_call", {"operation": "review.apply.execute", "arguments": {}}
            )
            return " ".join(getattr(item, "text", "") for item in result.content)

    detail = json.loads(asyncio.run(exercise()).split(": ", 1)[1])
    assert detail["status"] == 409
    assert detail["error"] == "metadata_mutation_failed"
    assert detail["cause"] == "sharing violation"


@pytest.mark.parametrize(("error", "operation", "code"), CASES, ids=[case[2] for case in CASES])
def test_a_failed_operation_run_records_the_refusal(
    error: Exception, operation: str, code: str
) -> None:
    document = error_document(error)
    assert document["http_status"] == 409
    assert document["detail"]["error"] == code


def test_other_errors_are_not_transaction_refusals() -> None:
    assert transaction_refusal_detail(ValueError("refused")) is None
    assert transaction_refusal_detail(RuntimeError("crash")) is None
    wrapped = ArtworkMutationError("The cover write failed and was rolled back.")
    wrapped.__cause__ = PermissionError("denied")
    assert transaction_refusal_detail(wrapped) == {
        "error": "artwork_write_failed",
        "message": "The cover write failed and was rolled back.",
        "cause": "denied",
    }
