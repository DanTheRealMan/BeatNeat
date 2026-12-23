"""Explanations of the storage-outage and recovery-usage settings: how long a run waits for storage
that stopped answering before it pauses, and whether the server resumes such a run when the
storage answers again (Settings > Integrations, below Runs a drain paused); and how each write's
recovery capacity check measures the recovery folder (Settings > Safety, below the recovery
limits).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "source_outage_wait_seconds": SettingDetails(
        decides=(
            "How long a long-running job waits for storage that stopped answering before it "
            "pauses. A tranche job (Running a reviewed tranche) that meets a transient "
            "network error (`[WinError 1231] The network location cannot be reached`, "
            "WinError 53, 64, 67, 121 and the like, a path temporarily unavailable) or a file "
            "whose volume does not answer (a mapped drive's root or a share that cannot be "
            "listed) checks the volumes four times with growing pauses over this many seconds "
            "(and the recovery folder's volume). When they answer it reads the affected files "
            "again (a rescan of rows a read failure marked, a new integrity audit of rows it "
            "failed) and retries them; when they do not, it pauses at the item boundary with "
            "`stop_reason` `source_unreachable` and the items not finished stay `recorded`. "
            "No item is failed, skipped as missing or called `source_recovery_required` for "
            "an outage. Scans and integrity audits record nothing for a file whose volume "
            "does not answer, and the recovery folder's measurement retries network errors."
        ),
        options=(
            level(
                "0-1,800 seconds",
                "0: one check, then the job pauses at once (the server resumes it when the "
                "volumes answer, Runs paused by an outage). Longer waits ride out longer "
                "outages inside the run, the job holding its lane meanwhile.",
            ),
            level(
                "120 seconds (default)",
                "Checks at once and after about 17, 51 and 120 seconds: a NAS that restarts "
                "or a network blip of a minute or two is ridden out without a pause.",
            ),
        ),
        default=(
            "120 seconds: a NAS that restarts or a network that drops usually answers again "
            "within minutes, so a wait of about two minutes covers most outages, and a longer "
            "one ends in a pause the server resumes on its own."
        ),
        example=(
            "A tranche job is writing the remaining tracks of its selection when M: stops "
            "answering: Full Auto reports `[WinError 1231] The network location cannot be "
            "reached` for one track and `source_recovery_required` for the next. With 120 "
            "seconds the job checks M:\\ at once and after about 17, 51 and 120 seconds; M: "
            "answers after 40 seconds, the two files are rescanned and audited again and "
            "written in the next round. Had M: stayed silent, the run would have paused "
            "(`source_unreachable`) with every unwritten item `recorded`, and resumed when M: "
            "answered. Without the check such items would fail and their sources would be "
            "called unrecoverable although they were fine minutes later."
        ),
        interactions=(
            "Runs paused by an outage decides whether the server resumes the paused run. A "
            "Full Auto refusal storage could explain (`source_recovery_required`, a missing "
            "or inaccessible transaction source) is retried once after the re-check even when "
            "the volume answered all along; refused again, the refusal stands. A real "
            "recovery-capacity limit is never retried."
        ),
        when_to_change=(
            "Raise it when the storage often needs several minutes to come back and pauses are "
            "unwelcome; set 0 to pause at once and let the server resume the run."
        ),
        safety=(
            "Waiting never writes: the job stops between items, a written track keeps its "
            "receipt and is never written twice (its frozen hash tells an earlier attempt), and "
            "every retried write goes through its preview, backup, verification and journal."
        ),
    ),
    "operation_runs_resume_after_outage": SettingDetails(
        decides=(
            "What a background automation server does with an operation run that paused "
            "because its storage stopped answering (`stop_reason` `source_unreachable`: a "
            "tranche job whose volumes did not answer within Unreachable storage wait). Every "
            "30 seconds the server checks the volumes each such run waited for "
            "(`unreachable.roots` in its result); Activity reports the last pass under `runs` "
            "`outage_resume`."
        ),
        options=(
            choice(
                "automatic",
                "Continue them when the storage answers · Recommended",
                "A paused run whose every volume answers again is resumed as Continue without "
                "arguments would resume it (the same arguments, admitted to its lane like a "
                "submit), once, while the server accepts writes; the job continues where it "
                "stopped.",
            ),
            choice(
                "manual",
                "Leave them paused for Continue",
                "The run stays paused until someone resumes it (`automation runs resume "
                "<run_id>`, Continue); `outage_resume` lists it with the reason `manual`.",
            ),
        ),
        default=(
            "Continue them when the storage answers: the paused run goes on by itself once the "
            "storage is back, so nobody has to build a retry selection by hand."
        ),
        example=(
            "M: stops answering (`[WinError 1231] The network location cannot be reached`) at "
            "21:40 during a tranche job; after its two-minute wait the run pauses "
            "(`source_unreachable`, `unreachable.roots` [`M:\\`]). At 21:55 M: answers; within "
            "30 seconds the server resumes the run as segment 2 and the items still `recorded` "
            "are written. With Leave them paused the run waits for `automation runs resume "
            "<run_id>`."
        ),
        interactions=(
            "Unreachable storage wait decides when a run pauses. Runs a drain paused covers "
            "deploys; an operator's pause or cancel and interrupted runs are never resumed by "
            "this setting. A run that needs a new preview's confirmation stays paused "
            "(`needs_confirmation`)."
        ),
        when_to_change=(
            "Choose Leave them paused when someone should look at the storage (or the job) "
            "before it goes on, for example when outages repeat."
        ),
        safety=(
            "The server resumes only while it accepts writes (never read-only, recovering or "
            "draining), each run once (the resume claims the paused run in the database), and "
            "a resumed run never writes an item twice."
        ),
    ),
    # Recovery usage without a walk of the whole recovery folder for every check.
    "recovery_usage_check": SettingDetails(
        decides=(
            "How a write's recovery capacity check learns how full the recovery folder is. Full "
            "Auto checks the capacity two to four times per written file (the backup a write keeps "
            "must fit under Maximum recovery files and Maximum recovery space); each check needs "
            "the folder's file count and size, which only a walk of the whole folder gives. Every "
            "allowed write reserves its own backup, so the tool's own writes are always counted "
            "between walks; the figures' age is counted from the end of the walk. It governs the "
            "desktop's writes (Review's Apply, the cover writes) as well as the automation "
            "service's (earlier versions walked the whole folder before every desktop Apply)."
        ),
        options=(
            choice(
                "background_refresh",
                "Refresh in the background · Recommended",
                "A check answers from the last walk plus everything allowed since it began. Once "
                "the figures are older than Recovery usage refresh, a background walk refreshes "
                "them and, meanwhile, a check is answered from the old figures only while the "
                "write stays Recovery usage headroom below every limit. The folder is walked "
                "first (and the write waits) when there are no figures yet, near a limit, past "
                "the hard maximum age (four refresh intervals, at least 60 minutes) and before "
                "every refusal. The desktop's checks before a write never walk the folder "
                "themselves: figures up to a day old answer within the headroom while a "
                "background walk refreshes them, and without figures or near a limit they wait "
                "for that walk, whose Cancel ends the wait, not the walk. The figures are kept "
                "in the library's database: after a restart, an update or a take-over of "
                "writing, a check answers from them (only within the headroom) while the folder "
                "is counted again in the background, and a preview on the automation server "
                "says when it waits for that count.",
            ),
            choice(
                "walk_when_stale",
                "Walk the folder when the figures are stale",
                "The figures last 120 seconds from the end of their walk; an older check walks "
                "the folder and waits for it.",
            ),
            choice(
                "walk_every_check",
                "Walk the folder for every check",
                "No reuse: every check walks the folder (for audits and tests; slow on a large "
                "network folder).",
            ),
        ),
        default=(
            "Refresh in the background: a recovery folder of tens of thousands of files on a NAS "
            "can take longer to walk than the 120 s that stale figures last, so with a walk per "
            "stale check every check walks, and concurrent tranche jobs sit idle most of the "
            "time and together write fewer tracks an hour than one job alone."
        ),
        example=(
            "Six tranche jobs write at once against a 1 TiB limit with 276 GB used. With Refresh "
            "in the background no write waits for a walk: the checks answer from the last walk "
            "plus the backups allowed since, a background walk refreshes the figures every 15 "
            "minutes, and only a write that would come within 10% of a limit (or be refused) "
            "walks the folder first. With Walk the folder when the figures are stale every write "
            "waits about two minutes for a walk whenever the figures run out."
        ),
        interactions=(
            "Recovery usage refresh and Recovery usage headroom shape the background refresh. "
            "The limits themselves (Recovery capacity limit, Maximum recovery files, Maximum "
            "recovery space, Recovery limit sizing) are unchanged; free disk space is read "
            "live at every check. Activity reports the figures' age, whether a walk runs and "
            "the last background walk (`recovery_usage`)."
        ),
        when_to_change=(
            "Choose Walk the folder when the figures are stale if other programs write into the "
            "recovery folder; Walk the folder for every check for an audit of the limits."
        ),
        safety=(
            "The limits are never passed by the tool's own writes: every allowed write reserves "
            "its backup and a reservation is kept until a walk that began after it has finished; a "
            "refusal is always decided by a fresh walk. Writes by other programs into the "
            "recovery folder (a restore from the Windows Recycle Bin, a copy by another tool) are "
            "unseen for at most the refresh interval and bounded by the headroom and the hard "
            "maximum age: with Refresh in the background a write in that window can pass Maximum "
            "recovery files or Maximum recovery space by what they added (a soft overshoot of the "
            "cap, never of the disk's free space, which every check reads live). Walk the folder "
            "for every check counts them at once. Figures kept from before a restart answer only "
            "within the headroom until the folder has been counted again, and every write's "
            "backup is stored with them before the write starts. Machine-local: never exported "
            "in a settings profile."
        ),
    ),
    "recovery_usage_refresh_minutes": SettingDetails(
        decides=(
            "At the default 15 minutes, a large folder is walked once a quarter of an hour, about "
            "two minutes each on a NAS, rather than several times a minute under concurrent "
            "writes. Younger figures answer a check directly (within the limits, counting every "
            "backup allowed since the walk began); older ones, up to the hard maximum age (four "
            "intervals, at least 60 minutes), only with Recovery usage headroom."
        ),
        options=(
            level(
                "1-120 minutes",
                "Shorter: the figures follow other programs' changes to the folder sooner, at "
                "the cost of more walks of the NAS. Longer: fewer walks.",
            ),
            level(
                "15 minutes (default)",
                "One walk of a large folder (about two minutes on a NAS) every quarter of an "
                "hour instead of several a minute.",
            ),
        ),
        default=(
            "15 minutes: under concurrent writes the walks drop from several a minute to one per "
            "quarter of an hour, and other programs' changes to the folder still show within "
            "that quarter of an hour."
        ),
        example=(
            "A walk ends at 10:00 with 40,000 files and 276 GB. Checks until 10:15 answer from "
            "those figures plus the backups allowed since 09:58, when the walk began; the first "
            "check after 10:15 starts a background walk and is answered with headroom; the walk "
            "ends at 10:17 and its figures answer until 10:32."
        ),
        interactions=(
            "Read by the checks only with Recovery usage check on Refresh in the background "
            "(Recovery usage check); Recovery usage headroom decides what stale figures may "
            "allow. It is also how long Settings > Backups and recovery > Backups and Undo > "
            "Current backup usage keeps a figure (counted from the end of its walk, while no "
            "write was recorded) before a visit walks the folder again."
        ),
        when_to_change=(
            "Lower it when other programs add to the recovery folder; raise it for a very large "
            "folder on a slow share."
        ),
        safety=(
            "A refusal and a check near a limit always walk first; every backup the tool allows "
            "is reserved and counted. Machine-local."
        ),
    ),
    "recovery_usage_headroom_percent": SettingDetails(
        decides=(
            "At the default 10 % and a 1 TiB space limit, figures older than the refresh interval "
            "still allow writes up to about 922 GiB at once, counting every backup allowed since "
            "the walk. The walk's figures plus those backups and this write must stay this share "
            "below Maximum recovery files and Maximum recovery space, each where the limit mode "
            "enforces it. Closer to a limit the check walks the folder first and the exact "
            "figures decide."
        ),
        options=(
            level(
                "1-50 %",
                "Higher: more margin for other programs' writes the old figures cannot show, and "
                "more checks that walk first near a limit. Lower: fewer walks, less margin.",
            ),
            level(
                "10 % (default)",
                "With a 1 TiB limit, stale figures allow writes up to about 922 GiB; beyond that "
                "the folder is walked first.",
            ),
        ),
        default=(
            "10 %: a tenth of each limit is margin enough for other programs' writes the stale "
            "figures cannot show, and a folder well below its limits (276 GB of 1 TiB, say) "
            "never waits for a walk."
        ),
        example=(
            "Maximum recovery space 1 TiB, figures 20 minutes old (refresh 15): 910 GiB used plus "
            "the backups allowed since plus this write is 912 GiB, under 90% of the limit (921.6 "
            "GiB): allowed at once. At 925 GiB the check walks the folder first and the exact "
            "figures decide."
        ),
        interactions=(
            "Read only with Recovery usage check on Refresh in the background; the recovery limits "
            "and Recovery limit sizing decide the limits it is measured against."
        ),
        when_to_change=(
            "Raise it when other programs write into the recovery folder; lower it only when the "
            "folder is the tool's alone and walks are slow."
        ),
        safety=(
            "Only stale figures need it; a refusal is always decided by a fresh walk. "
            "Machine-local."
        ),
    ),
}
