"""Browser Apply settings stay local and revocation survives missed settings polls."""

import pytest

from beatneat.config import UserSettings
from beatneat.db.settings_repository import load_browser_review_authorization

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def test_apply_is_off_by_default_and_waits_for_windows_hello() -> None:
    settings = UserSettings()
    assert settings.browser_review_apply_enabled is False
    assert settings.browser_review_apply_verification == "hello"
    assert settings.browser_review_apply_preview_minutes == 30
    assert settings.browser_review_apply_verified_minutes == 15


def test_turning_apply_off_revokes_existing_authority_even_if_turning_it_back_on(
    review: Review,
) -> None:
    service = review.service
    review.settings(browser_review_apply_enabled=True)

    def revision() -> int:
        with service.session_factory() as db:
            return load_browser_review_authorization(db)

    previous = revision()
    review.settings(browser_review_apply_enabled=False)
    review.settings(browser_review_apply_enabled=True)
    assert revision() > previous
    previous = revision()
    review.settings(browser_review_apply_verification="desktop")
    assert revision() > previous


def test_unverified_apply_requires_desktop_risk_confirmation(review: Review) -> None:
    with pytest.raises(ValueError, match="desktop"):
        review.service.update_settings({"browser_review_apply_verification": "no_check"})
    assert review.service._settings().browser_review_apply_verification == "hello"
