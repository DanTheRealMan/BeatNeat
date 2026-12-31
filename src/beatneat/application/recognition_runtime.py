"""Desktop composition for the AudD pilot and its fixed HTTPS destination."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from beatneat.application.lookup_consent import saved_consent
from beatneat.application.recognition_preflight import (
    RecognitionPilot,
    RecognitionPricing,
    RecognitionRefused,
)
from beatneat.audio.recognition_excerpt import (
    RecognitionExcerpt,
    decode_recognition_snapshot,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.filesystem.executables import find_executable
from beatneat.providers.audd_prepaid import AUDD_PREPAID_KEY_REFERENCE, AudDPrepaidClient
from beatneat.providers.credentials import SecureCredentialResolver


def desktop_recognition_pilot(
    sessions: SessionFactory, *, cache_dir: Path, writer_allowed: Callable[[], bool]
) -> RecognitionPilot:
    """Build worker-only application functions for a locally auditioned excerpt."""

    def settings() -> UserSettings:
        with sessions() as session:
            return UserSettingsRepository(session).load()

    def pricing() -> RecognitionPricing:
        current = settings()
        return RecognitionPricing.from_settings(
            invoice_microunits=current.commercial_recognition_invoice_microunits,
            limit_microunits=current.commercial_recognition_spending_limit_microunits,
        )

    def decode(data: bytes, suffix: str, start_ms: int, length_ms: int) -> RecognitionExcerpt:
        executable = find_executable(settings().ffmpeg_executable)
        if executable is None:
            raise RecognitionRefused("Set a working ffmpeg executable in Settings for audition.")
        return decode_recognition_snapshot(executable, cache_dir, data, suffix, start_ms, length_ms)

    # Kept as long as the window: the saved settings alone say yes or no (AudD is off in these).
    client = AudDPrepaidClient(
        consent=saved_consent(sessions, UserSettings(online_lookup_enabled=True))
    )
    credentials = SecureCredentialResolver()
    return RecognitionPilot(
        sessions,
        consent_enabled=lambda: settings().commercial_recognition == "on",
        network_enabled=lambda: settings().online_lookup_enabled,
        writer_allowed=writer_allowed,
        pricing=pricing,
        decoder=decode,
        make_submission=lambda clip: client.prepare(
            clip, lambda: credentials.resolve(AUDD_PREPAID_KEY_REFERENCE)
        ),
    )
