"""Windows Hello can grant consent only when the OS reports Verified."""

import pytest

from beatneat.ui import windows_hello


@pytest.mark.parametrize(
    ("native_result", "expected"),
    [
        (0, True),
        (1, False),
        (2, False),
        (3, False),
        (4, False),
        (5, False),
        (6, False),
        (99, False),
    ],
)
def test_only_verified_is_accepted(
    monkeypatch: pytest.MonkeyPatch, native_result: int, expected: bool
) -> None:
    monkeypatch.setattr(windows_hello, "supported", lambda: True)
    monkeypatch.setattr(windows_hello, "_verify", lambda *_: native_result)
    assert windows_hello.verify(25, "Verify this Apply.") is expected


def test_unavailable_or_failed_verification_keeps_unarmed(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(*_args: object) -> int:
        raise OSError("The interop class is unavailable.")

    monkeypatch.setattr(windows_hello, "supported", lambda: True)
    monkeypatch.setattr(windows_hello, "_verify", unavailable)
    assert windows_hello.verify(25, "Verify this Apply.") is False
    assert windows_hello.verify(0, "Verify this Apply.") is False

    monkeypatch.setattr(windows_hello, "supported", lambda: False)
    assert windows_hello.verify(25, "Verify this Apply.") is False
