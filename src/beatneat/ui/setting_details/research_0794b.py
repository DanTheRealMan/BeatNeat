"""Explanations of the research completion pass and the provider outage handling (Settings >
Providers), and of the fingerprint identity check and the fingerprint alignment window (Settings >
Library).

Research can leave rows without a candidate for transient reasons: MusicBrainz HTTP 503 answers
open the shared circuit breaker, and nothing comes back to the deferred rows. A file can carry
another act's recording under wrong tags (Tool "Schism", Blue Oyster Cult "Reaper"), and twins of
one recording can differ in their lead-in by up to 50 seconds.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_RESEARCH_SAFE = (
    "Research only proposes: nothing is written without a reviewer's approval or a proven Full "
    "Auto route, through the preview, a verified backup and Undo. Provider requests stay within "
    "each provider's rate (MusicBrainz's one request a second) and the HTTPS-only, bounded "
    "network policy."
)
_BREAKER = (
    "The shared circuit breaker (one per provider and process, its cooldown kept across a "
    "restart) stops parallel research lanes from paying for the same outage: after the "
    "threshold's consecutive retryable failures every request fails at once until the cooldown "
    "ends, then one probe request decides whether it closes."
)

DETAILS: dict[str, SettingDetails] = {
    "deep_research_complete_deferred": SettingDetails(
        decides=(
            "Rows left without a candidate by a briefly unavailable provider, an exhausted safety "
            "budget, a network failure or a stale, missing or flagged fingerprint can get one more "
            "pass in the same call. The safety budget is the per-track one, and a flagged "
            "fingerprint is a stored one the identity check marked for a refresh. The pass first "
            "fingerprints the stale and missing ones (and fingerprints a flagged one again: when "
            "the fresh fingerprint is the stored one, that row is not researched again), then "
            "waits until the shared circuit breakers of the providers research asks are closed (at "
            "most Deferred research wait) and researches each deferred row once more through the "
            "same lanes. Without the pass a reviewer has to find the evidence for such rows by "
            "hand."
        ),
        options=(
            choice(
                "retry_once",
                "Research them once more · Recommended",
                "The call's result adds `completion`: `completed_after_deferral` (rows that "
                "got an answer the second time), `still_deferred` (each with its reason), "
                "`fingerprinted`, `fingerprint_unchanged` and `waited_seconds`; a retried "
                "item keeps its first outcome in `deferred_first`. The `complete_deferred` "
                "argument of Deep Research overrides the setting per call.",
            ),
            choice(
                "off",
                "Leave them for a later pass",
                "The deferred rows stay as they ended (no `completion` block); Listing "
                "deferred research lists them for a later Deep Research call on their paths.",
            ),
        ),
        default=(
            "Research them once more: most transient failures then get a candidate inside the "
            "same call, before the rows reach Review."
        ),
        interactions=(
            "Deferred research wait bounds the wait for the breakers; Research outage wait is "
            "each track's own wait during research; MusicBrainz HTTP 503 decides whether 503 "
            "answers open the breaker at once. A row is researched again at most once per call; "
            "cancelling or pausing the run ends the pass, and the rows not yet retried keep their "
            "first outcome."
        ),
        when_to_change=(
            "Choose Leave them for a later pass when a call must return as soon as its tracks "
            "were tried, during a long provider outage for example."
        ),
        safety=_RESEARCH_SAFE,
        example=(
            "If one track was deferred during a brief network failure, this option can retry it "
            "once before the Deep Research operation finishes."
        ),
    ),
    "deep_research_completion_wait_seconds": SettingDetails(
        decides=(
            "How long the research completion pass (Complete deferred research) waits for the "
            "shared circuit breakers of the providers research asks (MusicBrainz or its mirror, "
            "Wikidata, Apple, Deezer, Discogs) to close before it researches a call's deferred "
            "rows. When the wait ends with a breaker still open, nothing is researched into it: "
            "the rows are reported as `still_deferred`, the open breakers named."
        ),
        options=(
            level(
                "0-1,800 seconds",
                "0 does not wait: the deferred rows are researched at once when the breakers "
                "are closed, else reported `still_deferred`. Longer waits let a longer outage "
                "pass inside the same call, which then takes longer.",
            ),
            level(
                "600 seconds (default)",
                "Ten minutes: two to three breaker cooldowns of an ordinary MusicBrainz 503 burst.",
            ),
        ),
        default=(
            "600 seconds: ten minutes ride out an ordinary MusicBrainz 503 burst without holding "
            "a call open much longer."
        ),
        interactions=(
            "Used only with Complete deferred research on Research them once more. " + _BREAKER
        ),
        when_to_change=(
            "Shorten it for interactive calls; lengthen it for unattended tranche research during "
            "known outages."
        ),
        safety=_RESEARCH_SAFE,
        example=(
            "With a 60-second wait, deferred research can continue if the provider becomes "
            "available during that minute."
        ),
    ),
    "deep_research_outage_wait_seconds": SettingDetails(
        decides=(
            "Once a track has spent this much time in provider outages, its remaining provider "
            "jobs are deferred and it ends without a candidate, while 0 defers at the first "
            "outage. Each wait (at most three) lasts the MusicBrainz breaker's remaining cooldown "
            "plus a second, at most 150 seconds or a third of a longer total. The wait keeps the "
            "stall watchdog alive and is not charged to the track's active-time budget; the "
            "wall-clock ceiling still ends every track."
        ),
        options=(
            level(
                "0-1,800 seconds",
                "0 defers at the first outage; longer waits finish more tracks during an outage "
                "while a chunk takes longer.",
            ),
            level("180 seconds (default)", "Three bounded waits, 180 s in all."),
        ),
        default=(
            "180 seconds: three bounded waits ride out a short outage without stalling a chunk "
            "for long; Complete deferred research retries what is left."
        ),
        interactions=(
            "Complete deferred research retries what this wait leaves deferred. " + _BREAKER
        ),
        when_to_change=(
            "Lengthen it when outages are long and tracks should finish in their first pass."
        ),
        safety=_RESEARCH_SAFE,
        example=(
            "With a three-minute wait, a track's remaining lookups can be deferred after three "
            "minutes spent waiting for provider recovery."
        ),
    ),
    "musicbrainz_503_backoff": SettingDetails(
        decides=(
            "What an HTTP 503 answer from musicbrainz.org does. MusicBrainz answers 503 when a "
            "client exceeds its rate or the service is busy: a signal to slow down. Counting "
            "every 503 toward the shared circuit breaker opens it after two answers (the default "
            "threshold) and blocks every research lane while the service is only busy."
        ),
        options=(
            choice(
                "slow_down",
                "Slow down, then recover · Recommended",
                "A 503 halves the shared MusicBrainz request rate for 60 seconds (a 503 "
                "inside that window halves it again, down to an eighth), then the rate climbs "
                "back by a tenth every 10 seconds to MusicBrainz requests per second, never "
                "above it. The request is retried (its retry policy, Deep Research's outage "
                "wait) and a 503 counts toward the breaker only inside the slowed window.",
            ),
            choice(
                "breaker",
                "Count toward the circuit breaker",
                "Every 503 counts toward the shared breaker at once.",
            ),
        ),
        default=(
            "Slow down, then recover: it keeps the tool within MusicBrainz's terms while "
            "research continues at a lower rate."
        ),
        interactions=(
            "A self-hosted mirror (MusicBrainz mirror) is slowed the same way from its own "
            "rate. Other statuses (429, 502, 504, network errors) and other providers keep "
            "the breaker rules. Activity shows the state (`provider_limiters`, `slow_down`: "
            "the current rate, the end of the window, the 503 answers seen). " + _BREAKER
        ),
        when_to_change="Choose Count toward the circuit breaker to stop at the first 503 burst.",
        safety=_RESEARCH_SAFE,
        example=(
            "If public MusicBrainz reports it is busy, the default halves its request rate for "
            "a minute and then raises it again."
        ),
    ),
    "breaker_failure_threshold": SettingDetails(
        decides=(
            "Each attempt ending in a network error, HTTP 429 or 5xx counts and a success resets "
            "the count; at the threshold, requests to that provider fail at once until its "
            "cooldown ends. Under MusicBrainz HTTP 503 = Slow down, a MusicBrainz 503 counts only "
            'inside its slowed window. The Tuning opportunities section lists it under "Circuit '
            'breaker".'
        ),
        options=(
            level(
                "1-10 failures",
                "Lower: lanes stop sooner during an outage. Higher: short bursts of errors do not "
                "stop research, at the cost of more failed requests in a real outage.",
            ),
            level("2 failures (default)", "Two consecutive failures open the breaker."),
        ),
        default=(
            "2 failures: a real outage stops the lanes quickly, while a single failed attempt "
            "does not."
        ),
        interactions=(
            "Applies to every provider's shared breaker (MusicBrainz, Discogs, Wikidata, Apple, "
            "Deezer, Cover Art Archive...), those already in use included: a change reaches them "
            "when the next provider client is built or an automation call loads the settings. "
            + _BREAKER
        ),
        when_to_change="Raise it when brief provider hiccups open the breaker too often.",
        safety=_RESEARCH_SAFE,
        example=(
            "With a threshold of two, two consecutive retryable failures for the same provider "
            "start a cooldown."
        ),
    ),
    "breaker_max_cooldown_seconds": SettingDetails(
        decides=(
            "The longest cooldown of a provider's shared circuit breaker. The first opening of an "
            "outage cools down 45 seconds; each further opening (a failed probe) doubles it up to "
            "this limit. A cooldown already running longer than a new limit is shortened to it."
        ),
        options=(
            level(
                "60-1,800 seconds",
                "Shorter: probes come back sooner after a long outage. Longer: fewer requests to "
                "a provider that stays down.",
            ),
            level("300 seconds (default)", "Five minutes at most between probes."),
        ),
        default=(
            "300 seconds: a provider that stays down is probed at least every five minutes, so "
            "research resumes soon after it recovers."
        ),
        interactions=(
            "Research outage wait and Deferred research wait decide how long research waits for "
            "a cooldown. " + _BREAKER
        ),
        when_to_change="Lengthen it for providers known to stay down for long periods.",
        safety=_RESEARCH_SAFE,
        example=(
            "With a 90-second maximum, repeated failed probes can extend the first 45-second "
            "cooldown to at most 90 seconds."
        ),
    ),
    "identity_fingerprint_conflict": SettingDetails(
        decides=(
            "What Deep Research does when the file's stored AcoustID top match (a score of 0.90 "
            "or more) names a recording of another act with another title than the file's tags "
            "(folded comparison): the file carries another act's recording under wrong tags, as "
            'files tagged as Tool\'s "Schism" or Blue Oyster Cult\'s "Reaper" can. A file fpcalc '
            "cannot read is marked unfingerprintable instead of being researched silently by its "
            "tags; a stored fingerprint that no approved copy of the AcoustID match's song "
            "confirms is flagged for a fresh fingerprint (the research completion pass refreshes "
            "it)."
        ),
        options=(
            choice(
                "hold_for_listen",
                "Hold it for a listen · Recommended",
                "Research looks up the fingerprint's identity first and the tags' second; every "
                "proposal is marked `identity_conflict_fingerprint` (with both identities in its "
                "evidence) and Full Auto holds the whole track for a listen on every route; an "
                "unreadable file is marked unfingerprintable and held too.",
            ),
            choice(
                "fingerprint_identity",
                "Research the fingerprint's identity first",
                "Research looks up the fingerprint's identity first and offers the tags' second; "
                "the evidence names the conflict but no hold is added.",
            ),
            choice(
                "tags",
                "Follow the tags",
                "Research follows the tags; nothing is compared or marked.",
            ),
        ),
        default=(
            "Hold it for a listen: a file whose audio is another act's recording would otherwise "
            "be written with its wrong tags' song, and a listener confirms which recording it is."
        ),
        interactions=(
            "Needs the AcoustID matches stored by Identification on the current fingerprint; "
            "the machine-renamed file-name rule (Machine-renamed file name) and the embedded "
            "identity check (Tagger's identity against the file name) still apply. The "
            "duration-mismatch hold covers damaged or joined files."
        ),
        when_to_change=(
            "Choose Research the fingerprint's identity first to trust AcoustID without holding, "
            "or Follow the tags for a library whose tags were checked by hand."
        ),
        safety=(
            "The check only adds markers, evidence and a research cue; an identity hold blocks "
            "Full Auto's write of the track until a reviewer decides. " + _RESEARCH_SAFE
        ),
        # The default also holds the identity-risk case of rule code (ci) (the example's
        # chart-folder file).
        example=(
            'A file tagged Blue Oyster Cult "(Don\'t Fear) The Reaper" whose AcoustID top match '
            "is another act's song is held for a listen (`identity_conflict_fingerprint`); an "
            "approved chart-folder file whose match links no MusicBrainz recording and whose "
            "audio is 0.30 or more from every copy of the titled song is held too "
            "(`identity_risk_fingerprint`)."
        ),
    ),
    "fingerprint_alignment_max_seconds": SettingDetails(
        decides=(
            "How far apart two copies' Chromaprint fingerprints are aligned when the twin and "
            "hold checks compare them (approved library copies, the twins' decisions, the "
            "near-match mix rule's close match, Soundtrack mix close to the album version): a "
            "coarse pass every second over this many seconds either way on a sub-sampled "
            "fingerprint, then the fine alignment around the best offsets. Copies of one "
            "recording with a longer lead-in (silence, an intro, a radio jingle) match only "
            "once aligned; lead-in differences of up to 50 seconds occur between real copies, "
            "which a window of about 10 seconds misses."
        ),
        options=(
            level(
                "10-90 seconds",
                "Wider: twins with longer lead-in differences are found, at more CPU per "
                "comparison (bounded; scores are cached). Narrower: faster, but only twins with "
                "short lead-in differences are found.",
            ),
            level(
                "60 seconds (default)",
                "Covers lead-in differences of up to 50 s with a margin.",
            ),
        ),
        default=(
            "60 seconds: wide enough for the lead-in differences found between real copies (up "
            "to 50 s), at a bounded CPU cost per comparison."
        ),
        interactions=(
            "The match threshold (a bit error of 0.15 over at least 30 seconds of overlap) is "
            "unchanged; the evidence reports the offset (`alignment_seconds`) and the unaligned "
            "score. A changed value changes the research stamp, so unsettled research runs "
            "again."
        ),
        when_to_change="Lower it if fingerprint comparisons are slow on a very large library.",
        safety=(
            "A wider window never weakens the match threshold: a false match still needs 30 "
            "seconds of nearly identical audio. " + _RESEARCH_SAFE
        ),
        example=(
            "With a 60-second search range, the check can compare a copy whose music begins "
            "eight seconds after the start of the other file."
        ),
    ),
}
