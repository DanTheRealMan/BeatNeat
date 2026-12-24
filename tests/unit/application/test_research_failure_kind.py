"""A wrapped network error is still a network failure, so the completion pass retries it."""

import errno

import pytest
from mutagen import MutagenError

from beatneat.application.identification_service import _failure_kind


def _wrapped(outer: BaseException, inner: BaseException) -> BaseException:
    outer.__cause__ = inner
    return outer


@pytest.mark.parametrize(
    "error",
    [
        MutagenError("[WinError 64] The specified network name is no longer available"),
        RuntimeError("[WinError 1231] The network location cannot be reached"),
        _wrapped(
            RuntimeError("Reading the tags failed."), OSError(errno.ENETUNREACH, "Unreachable")
        ),
        _wrapped(MutagenError("Unreadable."), ConnectionResetError(errno.ECONNRESET, "Reset")),
        OSError("The specified network name is no longer available"),
        ConnectionResetError("Interrupted."),
    ],
    ids=["mutagen-text", "runtime-text", "runtime-cause", "mutagen-cause", "oserror", "reset"],
)
def test_a_transient_error_anywhere_in_the_chain_is_a_network_failure(
    error: BaseException,
) -> None:
    assert _failure_kind(error) == "network_failure"


@pytest.mark.parametrize(
    "error",
    [
        MutagenError("Not a valid MPEG frame."),
        RuntimeError("Malformed field named IncompleteRead"),
        ValueError("Bad value."),
        FileNotFoundError(2, "No such file"),
    ],
)
def test_other_errors_stay_answers(error: BaseException) -> None:
    assert _failure_kind(error) == "answer"
