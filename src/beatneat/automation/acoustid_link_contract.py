"""Public arguments for the host-local AcoustID approval session."""

from typing import Final

from pydantic import BaseModel, ConfigDict, Field

ACOUSTID_LINK_START: Final = "settings.acoustid.link.start"
ACOUSTID_LINK_POLL: Final = "settings.acoustid.link.poll"
ACOUSTID_LINK_CANCEL: Final = "settings.acoustid.link.cancel"
ACOUSTID_LINK_OPERATIONS: Final = frozenset(
    {ACOUSTID_LINK_START, ACOUSTID_LINK_POLL, ACOUSTID_LINK_CANCEL}
)
ACOUSTID_LINK_STORE_EFFECT: Final = "stores an approved key in the system credential store"
ACOUSTID_LINK_INPUT_ERROR: Final = (
    "Start the AcoustID link without arguments. For a check or cancellation, "
    "supply only the link ID returned by this application."
)


class AcoustIdLinkStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class AcoustIdLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    link_id: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")


def validate_acoustid_link_request(operation: str, values: object) -> None:
    """Reject malformed approval requests without including their input in an error."""
    try:
        if operation == ACOUSTID_LINK_START:
            AcoustIdLinkStartRequest.model_validate({} if values is None else values)
        else:
            AcoustIdLinkRequest.model_validate(values)
    except ValueError:
        raise ValueError(ACOUSTID_LINK_INPUT_ERROR) from None
