"""Explanations of Settings > Updates and diagnostics: Review's view preferences.

Review shows each proposal's essentials first (what changes and why); the evidence behind it
opens in a drawer on demand, or stays open with "Always show evidence" (0.8.5). Hovering a row of
the queue shows the proposal's gist in a short card (0.8.x, unreleased).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "review_evidence_drawer": SettingDetails(
        decides=(
            "Kept closed, the drawer leaves the proposal the full width so most are approved with "
            "A and E shows the releases and covers only when needed; kept open, they stay beside "
            "every proposal. Review shows each proposal's essentials first: the song, what would "
            "change (now and after) and one line saying why. The evidence behind the proposal "
            "sits in a drawer on the right: the match and its confidence, the releases and "
            "candidates (where you can choose another one), the statements for and against it, "
            "the covers, and the decisions you can record for the track. With On demand the "
            "drawer stays closed until you press E, click Evidence or click See the evidence; "
            "with Always it is open whenever Review shows a proposal. The drawer's own Always "
            "show evidence box is the same setting and saves it at once. Only the desktop "
            "application reads it."
        ),
        options=(
            choice(
                "on_demand",
                "When I open it · Recommended",
                "The drawer is closed when Review opens. E, the Evidence button and See the "
                "evidence open it; E or Close closes it again. The proposal gets the full width, "
                "so deciding stays quick.",
            ),
            choice(
                "always",
                "Always show evidence",
                "The drawer is open whenever Review opens and stays beside the proposal. You can "
                "still close it with E for the rest of the session.",
            ),
        ),
        default=(
            "When I open it: most proposals are decided from what changes and why, and the "
            "evidence is one key away when a proposal needs a closer look."
        ),
        example=(
            "You review 40 compilation tracks. With When I open it, you approve most with A and "
            "press E only for the two whose album looks wrong. With Always show evidence, the "
            "releases and candidates of every track are beside it as you go."
        ),
        interactions=(
            "Text size and Row height change how much of the drawer fits; the drawer keeps its "
            "width when you drag its edge. The evidence itself (the statements, the candidates, "
            "the covers) is the same either way."
        ),
        when_to_change=(
            "Choose Always show evidence if you check the releases or covers of most proposals, "
            "or keep When I open it to decide quickly with the keyboard."
        ),
        safety=(
            "It only decides whether a panel is shown. It never changes a proposal, a decision, "
            "a tag or a file, and nothing is written without the write confirmation."
        ),
    ),
    "review_why_pane_start": SettingDetails(
        decides="How the Why this proposal area below the proposal starts when you open the app.",
        options=(
            choice(
                "collapsed", "Collapsed · Recommended", "Show the title and any figures that fit."
            ),
            choice("expanded", "Expanded", "Open the explanation and its evidence."),
            choice(
                "last", "As last left", "Restore the fold from your last session on this computer."
            ),
        ),
        default="Collapsed gives the proposal more room. The title opens the explanation.",
        example="Focus the title and press Space or Enter to show or hide the explanation.",
        interactions=(
            "Why this proposal sits in the proposal card under its header: expanded, it makes "
            "the card longer and the card scrolls. Compact Song match and Album "
            "choice use the expanded meter values. Under calibrated routing they follow the "
            "selected confidence threshold."
        ),
        when_to_change=(
            "Choose Expanded for frequent evidence checks or As last left for continuity."
        ),
        safety="This preference affects only the Review layout.",
    ),
    "review_album_agreement": SettingDetails(
        decides=(
            "Of 12 selected tracks, at least 7 must name the album at More than half, 8 at Two "
            "thirds, 9 at Three quarters and all 12 at All tracks, and a 6-6 tie never qualifies."
        ),
        options=(
            choice(
                "more_than_half",
                "More than half",
                "At least 7 of 12 tracks must name the album. A 6-6 tie does not qualify.",
            ),
            choice(
                "two_thirds",
                "Two thirds",
                "At least 8 of 12 tracks must name the album.",
            ),
            choice(
                "three_quarters",
                "Three quarters",
                "At least 9 of 12 tracks must name the album.",
            ),
            choice(
                "all_tracks",
                "All tracks",
                "All 12 of 12 tracks must name the album.",
            ),
        ),
        default="More than half. Equal groups cannot qualify for the special action.",
        interactions=(
            "Tracks still need enough confidence and must be ready for a decision. If no album "
            "reaches the chosen count, Review explains why no proposal qualifies."
        ),
        when_to_change="Choose a higher cutoff to require stronger agreement before approval.",
        safety="Normal selection and per-track decisions stay available. Approval writes no media.",
        example="With Two thirds, 8 of 12 can qualify. With seven, the action stays unavailable.",
    ),
    "review_album_mode": SettingDetails(
        decides=(
            "Whether you can open Album mode from one selected track in Review. It brings "
            "together tracks with the same current album and album artist in one physical "
            "folder, including disc subfolders such as Disc 2. Separate folders stay separate."
        ),
        options=(
            choice("off", "Off", "Use regular track Review."),
            choice("on", "On", "Use Review album to see and approve the agreeing proposals."),
        ),
        default="Off. Review opens individual track proposals when you select a row.",
        example=(
            "Three tracks propose the same correction and one proposes a different album. "
            "Album mode lists all four and leaves the differing proposal for individual Review."
        ),
        interactions=(
            "The track artist is the fallback when the album artist is empty. "
            "Albums above 256 tracks use regular track Review."
        ),
        when_to_change="Turn it on to check several proposals from one album together.",
        safety=(
            "Approval records decisions only. Apply requires a separate exact preview and "
            "confirmation. Every included file gets a verified backup for one Undo, subject "
            "to normal backup retention."
        ),
    ),
    "review_k_key": SettingDetails(
        decides=(
            "What the K key does in Review. Review decides with three keys: A approves, K "
            "keeps the file as it is and S skips for now; J and P move to the next and the "
            "previous proposal. Earlier versions used K for the previous proposal; choose that "
            "to keep the older keys. Only the desktop application reads it."
        ),
        options=(
            choice(
                "keep",
                "Keep as is · Recommended",
                "K keeps the selected file as it is: its tags stay, the proposal leaves Review "
                "and nothing is written. P moves to the previous proposal.",
            ),
            choice(
                "previous",
                "Previous proposal",
                "K moves to the previous proposal, as in earlier versions. Keep as is stays on "
                "its button and in the bulk bar; P moves to the previous proposal too.",
            ),
        ),
        default="Keep as is: the same three keys as the buttons, A, K and S.",
        example=(
            "With Keep as is, select a proposal and press K: the track keeps its tags and "
            "waits under Kept."
        ),
        interactions=(
            "A key never acts while you type in a text field, and never writes a file: Apply "
            "always opens its confirmation first. Duplicates' Step through uses the same keys "
            "for the same actions: with Previous proposal, K opens the previous group there "
            "too; with Keep as is, K does nothing in Step through, which has no keep as is."
        ),
        when_to_change="Choose Previous proposal if your fingers expect J and K to move.",
        safety=(
            "Keep as is records a decision only. Activity lists every keep; the track's tags "
            "and files are never changed by it."
        ),
    ),
    "review_start_state": SettingDetails(
        decides=(
            "The state Review shows when the window opens: the state segment at the top of "
            "Review lists To decide, Approved, Applied, Kept and Skipped. To decide lists the "
            "proposals that wait for your decision; Every state lists every proposal, approved "
            "and applied ones too. Choosing a state in the segment, or choosing the chosen one "
            "again for every state, works the same either way. Only the desktop application "
            "reads it."
        ),
        options=(
            choice(
                "decide",
                "To decide · Recommended",
                "Review opens with To decide chosen: the list holds what waits for you; an "
                "approved proposal moves to Approved once you change the view.",
            ),
            choice(
                "all",
                "Every state",
                "Review opens with no state chosen: the list holds every proposal, approved and "
                "applied ones too, as in earlier versions.",
            ),
        ),
        default="To decide: the proposals that wait for your decision.",
        example=(
            "With To decide, approve a proposal: it stays where it is, now Approved, until you "
            "change the state, a filter or the search, and To decide's count drops at once."
        ),
        interactions=(
            "The filters rail, the search box and the counts work in every state. Library's "
            "Applied count and a track shown in Review from Library choose the state they need."
        ),
        when_to_change="Choose Every state to see approved and applied proposals beside the rest.",
        safety="This preference affects only what Review lists; it never writes a file.",
    ),
    "review_row_hover": SettingDetails(
        decides=(
            "What hovering a row of Review's proposal queue shows. The card is a short summary "
            "of the proposal built from the same account as the Why this proposal area: the "
            "state and the file name, the verdict in one or two sentences, the Song match and "
            "Album choice meters, only the values that change (the old value struck through, "
            "then the new one; an album that is already right says so), up to two reasons to "
            "check before approving, and a line counting the sources that agree, disagree or "
            "were used and the rules checked. A damaged file shows its damage first. The card "
            "appears after about a second beside the pointer, follows the pointer along the "
            "row, stays open while the pointer is on it, and closes when the pointer leaves the "
            "row and the card, when the queue scrolls, or with Esc. With several rows "
            "selected, hovering one of them summarises the selection instead. Only the desktop "
            "application reads it."
        ),
        options=(
            choice(
                "card",
                "Show a card · Recommended",
                "The card described above. It is built for the hovered row only, off the "
                "user interface, and remembered for the next hover, so the queue scrolls and "
                "paints as fast as without it.",
            ),
            choice(
                "short_text",
                "Show the path and verdict",
                "A plain tooltip with the file's full path and the proposal's verdict "
                "sentence, nothing else.",
            ),
            choice(
                "off",
                "Show nothing",
                "Hovering a row shows nothing. Select the row to read Why this proposal in "
                "the proposal card.",
            ),
        ),
        default=(
            "Show a card: it answers what the proposal is, how sure BeatNeat is, what "
            "changes and what to check, without selecting the row; the full account stays in "
            "Why this proposal."
        ),
        example=(
            "You move the pointer down a queue of 300 compilation tracks. After a second "
            "on one row, the card says it goes on the song's original album, dated 1958, that "
            "the album and the date change, and that the proposed album came out more than a "
            "year after the file's own release. You approve the rows whose card raises nothing "
            "and open the others."
        ),
        interactions=(
            "Theme and Text size style the card; it is at most about 420 pixels wide and "
            "never taller than the window. The keyboard path is Why this proposal, which "
            "shows the same account in full, and the evidence drawer (Review evidence)."
        ),
        when_to_change=(
            "Choose Show the path and verdict if you prefer a plain tooltip, or Show nothing if "
            "anything appearing under the pointer distracts you."
        ),
        safety=(
            "It only decides what a hover shows. The card never changes a proposal, a decision, "
            "a tag or a file, names rules only in plain words (no internal identifiers or "
            "versions), and cannot take the keyboard focus."
        ),
    ),
    # 0.8.37 (part LE): the fixed 30 s pause of 0.8.36 made a setting.
    "review_queue_reread_seconds": SettingDetails(
        decides=(
            "When Review reads its whole queue again after changes. A change in Review (an "
            "approval, an Apply, a removal, a cover written) reads the rows of the files it "
            "changed at once and patches them into the queue, so Review stays usable. What a "
            "change touched beyond the files it named (another track of the album, a "
            "sibling's proposal, an album's cover) shows when the whole queue is read again: "
            "once no further change came for this many seconds. Each new change starts the "
            "wait again, so busy work reads the whole queue once per pause, not once per "
            "change. Only the desktop application reads it."
        ),
        options=(
            level(
                "5-29 seconds",
                "The whole queue follows soon after each pause; on a large queue (a read takes "
                "minutes at 200,000 rows) the reads compete with your work more often.",
            ),
            level(
                "30 seconds · Recommended",
                "The default: the pause Review used before it was a setting.",
            ),
            level(
                "31-600 seconds",
                "Fewer whole-queue reads during long sessions of decisions; rows beyond the "
                "changed files may stay as they were for longer (their own rows are always "
                "current).",
            ),
        ),
        default=(
            "30 seconds: long enough that a run of approvals or Applies reads the whole queue "
            "once at its end, short enough that the queue is complete again soon after."
        ),
        example=(
            "You approve 40 tracks of an album one after another, a few seconds apart. Each "
            "approval's row updates at once; 30 seconds after the last one, Review reads the "
            "whole queue and the album's other tracks show their new state."
        ),
        interactions=(
            "Review holds new decisions and writes only while a read of the whole queue it "
            "asked for runs, never while it waits; the rows of the changed files are read "
            "regardless of this setting."
        ),
        when_to_change=(
            "Raise it on a very large library if the whole-queue reads slow the window during "
            "long sessions; lower it on a small one if you want sibling rows current sooner."
        ),
        safety=(
            "It only decides when the queue is read. It never changes a proposal, a decision, "
            "a tag or a file, and a stale row can never be approved or written: every write "
            "checks its file again."
        ),
    ),
}
