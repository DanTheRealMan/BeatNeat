"""Settings informationals for the AudD prepaid pilot."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

AUDD_PREPAID_INFORMATIONAL = SettingDetails(
    decides="Whether the Library track menu offers AudD prepaid recognition.",
    options=(
        choice("off", "Off", "Use the existing identification sources."),
        choice(
            "on",
            "Offer in the Library menu",
            "Offer an audition and an approval for one AudD lookup on an unidentified track.",
        ),
    ),
    default=(
        "Off. Enabling the pilot makes individual excerpt review available. "
        "Each submission requires its own approval."
    ),
    interactions=(
        "Network privacy must allow online lookups. You supply and separately fund a prepaid "
        "account. The preview shows the exact excerpt and its quoted charge. Choose Test "
        "beside the prepaid key to check its balance without spending a recognition credit."
    ),
    when_to_change="Enable this if you want to approve individual excerpts for paid recognition.",
    safety=(
        "AudD may use de-identified, aggregated customer content to improve its service. "
        "The prepaid recognition endpoint's precise retention period is unconfirmed. "
        "Each track and exact source digest can use one attempt for an excerpt of up to 10 "
        "seconds. Library details and Review show the saved result as unconfirmed AudD evidence."
    ),
    example=(
        "For an unidentified track, audition an excerpt, check its charge and approve it if you "
        "have permission to share those exact bytes."
    ),
)


DETAILS = {
    "commercial_recognition": AUDD_PREPAID_INFORMATIONAL,
    "commercial_recognition_invoice_microunits": SettingDetails(
        decides="Which USD amount the AudD preview and spending limit count for one lookup.",
        options=(
            level("Published quote", "Use the dated AudD price recorded in the review."),
            level("Invoice price", "Use the exact dollar amount per prepaid credit you paid."),
        ),
        default="Published quote. The November 27, 2026 quote is US$0.005 before tax per lookup.",
        interactions="The preview names the source. The overall limit must cover the amount.",
        when_to_change="Use the unit price on your invoice when it differs.",
        safety=(
            "Changing this quote requires confirmation in desktop Settings. Each excerpt "
            "still needs its own approval."
        ),
        example="An invoice with US$5.60 for 1,000 credits gives US$0.0056 per lookup.",
    ),
    "commercial_recognition_spending_limit_microunits": SettingDetails(
        decides="The total for all AudD recognition attempts so far. The limit does not reset.",
        options=(
            level("US$0.00", "Hold all paid lookups. The preview explains the refusal."),
            level("A positive limit", "Allow a lookup only if its full quote fits the remainder."),
        ),
        default="US$0.00. A lookup needs a spending limit that covers its charge.",
        interactions="Confirmed and uncertain charges count toward the limit.",
        when_to_change="Choose a limit after you separately decide how much prepaid credit to use.",
        safety=(
            "Desktop Settings names the new limit, current quote and available lookup count "
            "before you confirm. Each excerpt needs separate approval."
        ),
        example="A one-cent limit covers two quotes of US$0.005 when no other charges are held.",
    ),
}
