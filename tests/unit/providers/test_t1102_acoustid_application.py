"""Only a valid installed application identifier can stand in for an absent override."""

from pathlib import Path

import pytest

from beatneat.providers import acoustid_keys
from beatneat.providers.acoustid import ProviderBlockedError, resolve_acoustid_client_key
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE, CredentialResolutionError

_SYNTHETIC = b"A1b2C3d4E5"
_OVERRIDE = "keyring:test/custom"


class Store:
    def __init__(self, saved=None, *, user="synthetic-user"):
        self.saved = saved
        self.user = user
        self.calls = []

    def resolve(self, reference):
        self.calls.append(reference)
        if reference == ACOUSTID_USER_KEY_REFERENCE:
            return self.user
        assert reference == _OVERRIDE
        if isinstance(self.saved, Exception):
            raise self.saved
        return self.saved


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_only_use_the_packaged_application_when_no_override(packaged_acoustid: Path, ending):
    packaged_acoustid.write_bytes(_SYNTHETIC + ending)
    assert acoustid_keys.packaged_application_key_state() == "built_in"
    assert acoustid_keys.application_key_configured(None)
    store = Store("older-format-user-override")
    assert resolve_acoustid_client_key(store, None) == _SYNTHETIC.decode()
    assert store.calls == []
    assert acoustid_keys.matches_packaged_application_key(_SYNTHETIC.decode())
    assert not acoustid_keys.matches_packaged_application_key("synthetic-other")
    assert resolve_acoustid_client_key(store, _OVERRIDE) == "older-format-user-override"
    assert store.calls == [_OVERRIDE]
    assert acoustid_keys.acoustid_stored_keys_match(Store(user=_SYNTHETIC.decode()), None)


@pytest.mark.parametrize("saved", [None, "", "   ", CredentialResolutionError()])
def test_never_fall_back_on_an_unavailable_explicit_setting(packaged_acoustid, saved):
    packaged_acoustid.write_bytes(_SYNTHETIC)
    store = Store(saved)
    with pytest.raises(ProviderBlockedError):
        resolve_acoustid_client_key(store, _OVERRIDE)
    assert store.calls == [_OVERRIDE]
    with pytest.raises(ProviderBlockedError):
        resolve_acoustid_client_key(store, ACOUSTID_USER_KEY_REFERENCE)
    assert store.calls == [_OVERRIDE]


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b" ",
        b"\n",
        b"123456789",
        b"12345678901",
        b"123456789+",
        b"123456789_",
        b"123456789\x00",
        b"\xef\xbb\xbf" + _SYNTHETIC,
        b"\xff" * 10,
        b" " + _SYNTHETIC,
        _SYNTHETIC + b" ",
        _SYNTHETIC + b"\r",
        _SYNTHETIC + b"\n\n",
        _SYNTHETIC + b"\r\nX",
        _SYNTHETIC + b"\n" + _SYNTHETIC,
        _SYNTHETIC + b"Z" * 65536,
    ],
    ids=lambda value: "oversized" if len(value) > 100 else repr(value),
)
def test_invalid_contents_cannot_enter_a_request_or_diagnostic(packaged_acoustid, content, caplog):
    packaged_acoustid.write_bytes(content)
    assert acoustid_keys.packaged_application_key_state() == ("invalid" if content else "empty")
    assert not acoustid_keys.application_key_configured(None)
    assert acoustid_keys.application_key_configured(_OVERRIDE)
    store = Store("synthetic-explicit")
    with pytest.raises(ProviderBlockedError, match="not configured") as blocked:
        resolve_acoustid_client_key(store, None)
    assert not store.calls
    assert _SYNTHETIC.decode() not in str(blocked.value) + caplog.text
    assert resolve_acoustid_client_key(store, _OVERRIDE) == "synthetic-explicit"


def test_missing_and_non_file_paths_are_invalid(packaged_acoustid):
    packaged_acoustid.unlink()
    assert acoustid_keys.packaged_application_key_state() == "invalid"
    packaged_acoustid.mkdir()
    assert acoustid_keys.packaged_application_key_state() == "invalid"


def test_invalid_install_is_reported_without_its_contents(packaged_acoustid, monkeypatch):
    packaged_acoustid.write_bytes(_SYNTHETIC)

    def denied(*args, **kwargs):
        raise PermissionError(_SYNTHETIC.decode())

    with monkeypatch.context() as local:
        local.setattr(Path, "open", denied)
        state = acoustid_keys.packaged_application_key_state()
    assert state == "invalid"


@pytest.mark.parametrize("code", [4, 6, 17, None])
def test_repair_guidance_for_installed_builds_mentions_available_controls(packaged_acoustid, code):
    packaged_acoustid.write_bytes(_SYNTHETIC)
    for text in (
        acoustid_keys.acoustid_rejection_problem(code),
        acoustid_keys.acoustid_rejection_next_step(code),
        acoustid_keys.acoustid_rejection_setting(code),
    ):
        assert ("Connect account" if code == 6 else "Use my own key") in text
        assert _SYNTHETIC.decode() not in text


def test_short_caption_explains_when_registration_is_optional():
    caption = acoustid_keys.ACOUSTID_APPLICATION_KEY_DESCRIPTION
    assert len(caption) <= 90 and "Built in" in caption and "no registration" in caption
    assert "register" in caption and "acoustid.org" in caption
