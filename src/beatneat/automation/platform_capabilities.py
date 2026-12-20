"""Static platform limits for the shared capability response."""

from __future__ import annotations

from dataclasses import dataclass

from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available


@dataclass(frozen=True, slots=True)
class _PlatformFacts:
    family: str
    validation: str
    credential_backends: tuple[str, ...]
    trash_requirement: str


_PLATFORMS = {
    "win32": _PlatformFacts(
        family="windows",
        validation="desktop_validated",
        credential_backends=("Windows Credential Manager",),
        trash_requirement="The Windows Recycle Bin must be available on the source volume.",
    ),
    "linux": _PlatformFacts(
        family="linux",
        validation="ci_tested",
        credential_backends=("Secret Service", "KWallet"),
        trash_requirement="An available Trash backend and a writable Trash location are required.",
    ),
    "darwin": _PlatformFacts(
        family="macos",
        validation="native_validation_pending",
        credential_backends=("macOS Keychain",),
        trash_requirement="The current macOS user and volume must support the system Trash.",
    ),
}
_OTHER_PLATFORM = _PlatformFacts(
    family="other",
    validation="unverified",
    credential_backends=(),
    trash_requirement="An available Trash backend and a writable Trash location are required.",
)

_HEADLESS_LIMITS = {
    "desktop": "The headless image has no desktop launcher or display session.",
    "playback": "The headless image has no audio output or registered media player.",
    "native_trash": "The headless image cannot use the host's native Trash or Recycle Bin.",
}


def platform_capabilities(
    platform: str, *, container_profile: str | None = None
) -> dict[str, object]:
    """Describe platform support without querying a credential store, device or volume."""

    facts = _PLATFORMS.get(platform, _OTHER_PLATFORM)
    windows = facts.family == "windows"
    headless = facts.family == "linux" and container_profile == "headless"
    # These limits describe the guards in filesystem_safety and duplicate_recycle. Exact
    # transaction checks still decide whether the individual file or destination is safe.
    features: dict[str, dict[str, object]] = {
        "desktop": {
            "status": "conditional",
            "reason": "Requires PySide6, a Qt display plugin and a display session.",
        },
        "playback": {
            "status": "conditional",
            "reason": (
                "Built-in playback requires Qt Multimedia and an audio output. "
                "External playback requires an associated audio player."
            ),
        },
        "credential_store": {
            "status": "conditional",
            "reason": "Keyring references require an installed, accessible credential backend.",
            "typical_backends": list(facts.credential_backends),
        },
        "native_trash": {
            "status": "conditional",
            "reason": facts.trash_requirement,
        },
        "network_share_detection": {
            "status": "conditional" if windows else "unavailable",
            "reason": "Recoverable removal detects Windows UNC shares and mapped drives.",
        },
        "handle_verified_removal": {
            "status": "conditional" if windows else "unavailable",
            "reason": (
                "This safeguard requires Windows file handles and a filesystem that "
                "supports removal by handle."
            ),
        },
        "no_replace_promotion": {
            "status": "conditional",
            "reason": (
                "Operations that publish a staged file by hard link require hard-link "
                "support and write access on the destination volume."
            ),
        },
        "fpcalc": {
            "status": "conditional",
            "reason": "Chromaprint fingerprinting requires a working fpcalc executable.",
        },
        "ffmpeg": {
            "status": "conditional",
            "reason": "Operations using FFmpeg require a working configured FFmpeg executable.",
        },
    }
    features["mood_analysis"] = (
        {"status": "conditional", "reason": "Enable the tool and select the verified local model."}
        if mood_addon_available()
        else {"status": "unavailable", "reason": ADDON_REQUIRED}
    )
    if headless:
        for name, reason in _HEADLESS_LIMITS.items():
            features[name] = {"status": "unavailable", "reason": reason}
        features["credential_store"] = {
            "status": "unavailable",
            "reason": "The default headless image uses a null keyring backend.",
            "typical_backends": [],
        }
    return {
        "family": "docker" if headless else facts.family,
        "validation": "container_validated" if headless else facts.validation,
        "features": features,
    }
