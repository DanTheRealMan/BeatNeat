"""Public input and result contract for testing credentials already stored in Settings."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

CREDENTIAL_TEST_OPERATION = "settings.credentials.test"
CREDENTIAL_TEST_INPUT_ERROR = "Choose a supported provider. Supply only the provider name."

type CredentialProvider = Literal[
    "acoustid",
    "acoustid_user",
    "discogs",
    "fanarttv",
    "theaudiodb",
    "lastfm",
    "brave",
    "github",
    "plex",
    "audd",
    "jellyfin",
    "emby",
    "navidrome",
    "lidarr",
    "claude",
    "openai_compatible",
    "openai",
    "xai",
    "gemini",
]

type CredentialTestStatus = Literal[
    "ok",
    "reachable",
    "network_disabled",
    "missing_credential",
    "invalid_configuration",
    "store_unavailable",
    "rejected",
    "expired",
    "pending",
    "forbidden",
    "rate_limited",
    "unreachable",
    "timeout",
    "unexpected_response",
    "cancelled",
]


class CredentialTestRequest(BaseModel):
    """Select a stored credential by provider."""

    model_config = ConfigDict(extra="forbid")

    provider: CredentialProvider


class CredentialTestResult(BaseModel):
    """A safe result with a plain message suitable for display."""

    provider: CredentialProvider
    status: CredentialTestStatus
    message: str
    # 0.8.67 (Navidrome): the server's own certificate has to be looked at and trusted first.
    certificate_problem: bool = False
