"""Explanations of Settings > Integrations: the tranche jobs' pilot size and gate."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, level

_BOUND = (
    "Read when a tranche job is created (Running a reviewed tranche with a new document) and "
    "bound into the job (tranche details shows `settings`): a job that is paused, stopped at "
    "its gate or resumed after a restart keeps the value it started with, and tranche preview "
    "names the value its `confirmation_id` binds."
)

DETAILS: dict[str, SettingDetails] = {
    "tranche_pilot_size": SettingDetails(
        decides=(
            "How many tracks a tranche job (Running a reviewed tranche, automation only) "
            "writes and verifies first, before the rest, when its decisions document marks no "
            "item `pilot`. The pilot is taken in document order, in turn from each decision "
            "kind (candidate, values, automatic, keep, hold), so it exercises every kind the "
            "document holds. Its items are recorded, written with Full Auto and verified (the "
            "decision carried out, the written file reading back the written values, the "
            "reviewed cover embedded); then the gate decides whether the rest is written."
        ),
        options=(
            level(
                "0 (No pilot)",
                "Every item is recorded and written in the job's batches at once; there is no "
                "verification step and no gate (`gate` reports `no_pilot`).",
            ),
            level(
                "1-256 tracks",
                "Up to that many items form the pilot; a document with fewer items puts them all "
                "in it. Items the document marks `pilot: true` are the pilot whatever the value; "
                "`pilot: false` keeps an item out of it.",
            ),
        ),
        default=(
            "40 tracks: a pilot of about 40 items exercises every decision kind of a tranche of "
            "about 1,000 tracks and is small enough to check by hand before the rest is "
            "written."
        ),
        interactions=(
            _BOUND + " The gate counts the pilot's failures against Gate failures (Tranche "
            "gate failures). The pilot and the rest are written in the planned Full "
            "Auto batches (Full Auto batch, Full Auto batch), which never split an "
            "album or a recording's copies."
        ),
        when_to_change=(
            "Lower it for a small document or a well-tested kind of decision; raise it before a "
            "large tranche of a new kind (a new album-choice rule, many values decisions), so "
            "more of it is checked before the rest is written."
        ),
        safety=(
            "The pilot changes only which items are written first: every write goes through Full "
            "Auto's preview, confirmation, backups, journal and Undo exactly as a direct call."
        ),
        example=(
            "With a 40-track pilot and no pilot marked in the plan, a 200-track job checks up "
            "to 40 tracks before the remainder."
        ),
    ),
    "tranche_gate_max_failures": SettingDetails(
        decides=(
            "At 0 the first failed pilot item stops the tranche job at its gate before the rest "
            "is written; 1 to 256 accepts that many, shown in the gate's summary, and one more "
            "stops it. A pilot item fails when its decision was not recorded or not carried out "
            "(a candidate or values decision not written, a keep or hold written), the written "
            "file does not read back the written values, the reviewed cover was not embedded (or "
            "waits for a cover-only retry), its album change was deferred, its file changed since "
            "the review, or Full Auto failed on it."
        ),
        options=(
            level(
                "0 (None: any failure stops)",
                "The job stops at the first failed pilot item: status `gate_failed`, the rest "
                "neither recorded nor written. Running a reviewed tranche with `tranche_id` "
                "and `continue_after_gate: true` accepts the failures and goes on.",
            ),
            level(
                "1-256",
                "Up to that many failed pilot items are accepted (reported in the gate's summary "
                "and the receipt); one more stops the job.",
            ),
        ),
        default=(
            "0: a careful tranche process checks the pilot before the rest is written, and a "
            "failure in the pilot is a signal to look before writing more."
        ),
        interactions=(
            _BOUND + " With Pilot size 0 there is no gate. `stop_after_pilot` pauses a job after "
            "a gate that passed, for a look at the pilot before the rest."
        ),
        when_to_change=(
            "Raise it a little when a known transient failure (a Cover Art Archive outage that "
            "leaves covers for a retry) should not stop a large tranche; keep 0 otherwise."
        ),
        safety=(
            "The gate only stops a job; it never writes. Failed items stay listed with their "
            "reasons in tranche details and the receipt."
        ),
        example=(
            "If zero pilot failures are allowed, one mismatched written value pauses the job "
            "before the rest are recorded or written."
        ),
    ),
}
