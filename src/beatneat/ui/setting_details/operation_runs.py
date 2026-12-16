"""Explanations of Settings > Integrations: the research lane and the operation runs' retention."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "research_lane_concurrent": SettingDetails(
        decides=(
            "Whether the automation API or MCP server runs a research operation and a media "
            "write at the same time. Research is Process To Approval, Deep Research, "
            "Identifying tracks, fingerprinting and provider retries run due (they read "
            "files, ask the providers and store evidence, never write a file); a media write "
            "is every operation that changes files (Full Auto, Apply, the duplicates removal, "
            "the repairs, Undo). The server checks each such call when it starts, on every "
            "interface (HTTP, MCP, `automation call`, and the runs of submitting a tracked "
            "run); Activity and `GET /v1/status/busy` show what each lane runs under `lanes`. "
            "The desktop's own Process To Approval beside Full Auto is not affected."
        ),
        options=(
            on(
                "A research operation runs beside a write when the files they name are different "
                "(exact paths; the folders of a folder-wide operation; an operation whose files "
                "its arguments do not name, such as an Undo by operation id, counts as all files). "
                "On the same file the later call is refused (HTTP 409 `lane_conflict` with "
                "Retry-After; a run waits `queued` and starts when the write ends). Both lanes "
                "share the process-wide provider rate limits (MusicBrainz one request per second) "
                "and the database's short write transactions.",
            ),
            off(
                "Research and media writes take turns: while one lane runs, a call of the other is "
                "refused (HTTP 409 `lane_busy`) and a run of the other waits `queued`. Several "
                "research operations still run at once.",
            ),
        ),
        default=(
            "On: Full Auto already researches its next wave beside its own writes with the same "
            "rate limiters and transactions. A long run otherwise spends its research time and "
            "its write time one after the other, and overlapping the research of the next group "
            "with the writes of this one saves about a third of the wall time in a synthetic "
            "measurement (docs/automation/servers-clients-and-runs.md, research lane)."
        ),
        interactions=(
            "Read by the server at each call (it refreshes the saved value every 30 seconds "
            "and at once after changing Settings). the writer handover counts and stops both "
            "lanes alike; Requests per second and the per-provider rates apply to both lanes "
            "together, not to each. Runs that wait for a lane are kept like any other for Run "
            "retention."
        ),
        when_to_change=(
            "Turn it off when research and writes should not share the computer or the network "
            "(a slow NAS, a provider outage during a write batch), or to keep research and "
            "writes strictly one after the other; keep it on to research the next group while "
            "this one is written."
        ),
        safety=(
            "A file is never researched while it is written: the check runs before either "
            "starts, under one lock. A write's preview binding, exact source identity, backups, "
            "journal, recovery and Undo are unchanged, and research never writes a file whatever "
            "the value."
        ),
        example=(
            "When a batch writes approved tracks, this option allows the server to research a "
            "separate set at the same time."
        ),
    ),
    "operation_run_retention_days": SettingDetails(
        decides=(
            "Past this many days a finished run's arguments, progress and items are deleted and a "
            "lookup of it answers unknown, while the journals and backups of what it wrote follow "
            "their own rules. The days count from when a run finished, whether it completed, "
            "failed, was cancelled or was interrupted. The API and MCP servers delete older runs "
            "when they start and then every hour; a paused run is kept until it is resumed or "
            "cancelled."
        ),
        options=(
            level(
                "1-3,650 days",
                "A finished run older than this is deleted with its items (runs details then "
                "answers that it is unknown); younger runs stay readable through runs details "
                "and the jobs list, also after a restart.",
            ),
            level(
                "30 days (default)",
                "Long enough to read a run's receipt after a weekend or a deploy, short enough "
                "that kept results (a Full Auto batch's result is a few megabytes) do not grow "
                "the database without end.",
            ),
        ),
        default=(
            "30 days: the same as the provider cache's default retention (Cache retention), "
            "so a run's receipt outlives the research it relied on."
        ),
        interactions=(
            "Only the runs' own records are deleted: the transactions, journals, backups and "
            "Activity records of what a run wrote are kept by their own rules (Backup "
            "retention, Retention (days)), so Undo of a run's writes never depends on this "
            "setting."
        ),
        when_to_change=(
            "Raise it to keep receipts for an audit; lower it when many large runs make the "
            "database grow."
        ),
        safety=(
            "A run that is queued, running or paused is never deleted, and deleting a finished "
            "run's record changes no file and no journal. Interrupted runs stay interrupted "
            "until deleted."
        ),
        example=(
            "With a 30-day setting you can read the result of last week's job. A paused job can "
            "still continue after 30 days."
        ),
    ),
}
