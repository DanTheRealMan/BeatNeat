"""Submit an exact, reviewed AcoustID linkage through the bounded HTTPS client."""

from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlencode

from beatneat import __version__
from beatneat.providers.acoustid import (
    ACOUSTID_KEY_ERROR_CODES,
    ACOUSTID_QUOTA_ERROR_CODES,
    ProviderBlockedError,
)
from beatneat.providers.acoustid_keys import (
    ACOUSTID_APPLICATION_KEY_LABEL,
    ACOUSTID_SAME_KEYS_MESSAGE,
    ACOUSTID_USER_KEY_LABEL,
    acoustid_keys_match,
    resolve_application_key,
)
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialResolver,
)
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
)

ACOUSTID_SUBMIT_URL = "https://api.acoustid.org/v2/submit"


@dataclass(frozen=True, slots=True)
class AcoustIdSubmission:
    """The three track values disclosed in the exact preview."""

    fingerprint: str = field(repr=False)
    duration: int
    mbid: str

    def fields(self) -> dict[str, str | int]:
        return {"fingerprint": self.fingerprint, "duration": self.duration, "mbid": self.mbid}


@dataclass(frozen=True, slots=True, repr=False)
class SubmissionCredentials:
    client: str
    user: str


@dataclass(frozen=True, slots=True)
class SubmissionOutcome:
    status: Literal["queued", "rejected", "unknown"]
    submission_id: int | None = None


class AcoustIdContributionGateway:
    """Send a single request without retry, redirects, query strings or response caching."""

    def __init__(self, http: JsonHttpClient, credentials: CredentialResolver) -> None:
        self._http = http
        self._credentials = credentials

    def credentials(self, client_reference: str | None) -> SubmissionCredentials:
        try:
            client = resolve_application_key(self._credentials, client_reference)
            user = self._credentials.resolve(ACOUSTID_USER_KEY_REFERENCE)
        except CredentialResolutionError:
            raise ProviderBlockedError("AcoustID credential store is unavailable.") from None
        if client is None or not client.strip() or len(client) > 256:
            raise ProviderBlockedError(
                f"Store the {ACOUSTID_APPLICATION_KEY_LABEL} in Settings first."
            )
        if user is None or not user.strip() or len(user) > 256:
            raise ProviderBlockedError(f"Store your {ACOUSTID_USER_KEY_LABEL} in Settings first.")
        # 0.8.61: the same key in both rows is refused before anything is sent (AcoustID would
        # answer "invalid API key"); the keys are compared as hashes, never shown.
        if acoustid_keys_match(client, user):
            raise ProviderBlockedError(ACOUSTID_SAME_KEYS_MESSAGE)
        return SubmissionCredentials(client=client, user=user)

    def submit(
        self, submission: AcoustIdSubmission, credentials: SubmissionCredentials
    ) -> SubmissionOutcome:
        form = {
            **submission.fields(),
            "client": credentials.client,
            "user": credentials.user,
        }
        try:
            response = self._http.request_json(
                HttpRequest(
                    method="POST",
                    url=ACOUSTID_SUBMIT_URL,
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/x-www-form-urlencoded",
                        "User-Agent": f"BeatNeat/{__version__}",
                    },
                    body=urlencode(form).encode("ascii"),
                    timeout=15,
                )
            )
        except ProviderHttpError as error:
            if error.status in {400, 401, 403, 429} and error.provider_reason in {
                "credential_rejected",
                "rate_limited",
                "request_rejected",
            }:
                return SubmissionOutcome("rejected")
            return SubmissionOutcome("unknown")
        except ProviderResponseError:
            return SubmissionOutcome("unknown")
        if response.get("status") == "error":
            document = response.get("error")
            code = document.get("code") if isinstance(document, dict) else None
            if type(code) is int and code in ACOUSTID_KEY_ERROR_CODES | ACOUSTID_QUOTA_ERROR_CODES:
                return SubmissionOutcome("rejected")
        if response.get("status") != "ok":
            return SubmissionOutcome("unknown")
        submissions = response.get("submissions")
        if not isinstance(submissions, list) or len(submissions) != 1:
            return SubmissionOutcome("unknown")
        receipt = submissions[0]
        if not isinstance(receipt, dict) or receipt.get("status") not in ("pending", "imported"):
            return SubmissionOutcome("unknown")
        submission_id = receipt.get("id")
        if type(submission_id) is not int or not 0 < submission_id <= 2**63 - 1:
            return SubmissionOutcome("unknown")
        return SubmissionOutcome("queued", submission_id)
