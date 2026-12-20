"""Explanation of the field write policies (Settings > Tags and names > Field write policies).

0.8.37 (part RP): per managed field, what a proposal may do with it (``domain/field_policies``):
Propose changes (the default, today's behaviour), Fill only if empty, Strong evidence only or
Never change; and whether the policies cover a value the reviewer types.
"""

from __future__ import annotations

from dataclasses import dataclass

from beatneat.ui.setting_details.model import SettingDetails, choice

_WHERE = (
    "The policy is applied where proposals are built, so Review shows the field as "
    '"kept by your field policy" with the file\'s value, and every route keeps it: single '
    "and bulk approvals, Approve "
    "All, Full Auto, tranche jobs, reviewer decisions and the automation interfaces. The Apply "
    "preview refuses a write that would change the field against the policy (`field_policy`), "
    "for example an approval made before the policy was chosen; approve it again to keep the "
    "field. The automatic rewrites (the genre repair, the artist-name unification, the credits "
    "and release-ID repairs) leave out a file whose write would change the field under Never "
    "change, or change a value the file has under Fill only if empty."
)
_SAME = (
    "The same value in another letter case, with other spacing or with look-alike punctuation "
    "repaired counts as unchanged, as Keep current does."
)
_SAFETY = (
    "A policy only keeps values: it never writes one research did not propose, never removes a "
    "value and never weakens Review, the exact preview, the backup or Undo. Every kept field is "
    "named in Review, in Full Auto's plan (`fields.lock`) and in a refused write's reason."
)


@dataclass(frozen=True, slots=True)
class _Example:
    song: str
    current: str
    proposed: str
    empty: str
    weak: str


def _policy(
    name: str, label: str, example: _Example, *, release: bool, extra: str, opening: str
) -> SettingDetails:
    strong = (
        "a certain recording match and a certain release match (the release confidence of a "
        "proven original album)"
        if release
        else "a certain recording match (a fingerprint or catalog identity research is sure of)"
    )
    return SettingDetails(
        decides=(f"{opening} {_WHERE} {_SAME}" + (f" {extra}" if extra else "")),
        options=(
            choice(
                "propose",
                "Propose changes · Recommended",
                f"Research proposes a new {label.lower()} and every route writes it as before. "
                f"Example: {example.song}: {example.current} becomes {example.proposed}.",
            ),
            choice(
                "fill_if_empty",
                "Fill only if empty",
                f"A {label.lower()} is written only where the file has none; a value the file has "
                f"is kept. Example: {example.empty}",
            ),
            choice(
                "strong_evidence_only",
                "Strong evidence only",
                f"The {label.lower()} changes only with strong evidence: {strong}; a value you "
                f"type yourself counts as strong. Example: {example.weak}",
            ),
            choice(
                "never_change",
                "Never change",
                f"The file's {label.lower()} is kept, whatever is proposed. Example: "
                f"{example.song} keeps {example.current}.",
            ),
        ),
        default=(
            "Propose changes: today's behaviour, so nothing changes until you choose a policy for "
            "a field you curate yourself."
        ),
        example=(
            f"{example.song}: with Never change on {label}, Review shows {example.current} "
            f'"kept by your field policy" beside research\'s {example.proposed}, and Approve '
            "writes the other fields."
        ),
        interactions=(
            "Field write policies: a value you type (Field policies: values you type). "
            + (
                "An album a policy keeps keeps its date too (the proposed date is the other "
                "album's). "
                if name == "album"
                else "An album change whose date a policy keeps is held: the track waits for "
                "Review (Full Auto's hold `field_policy_hold`, Approve All leaves it), never a "
                "half-written album; keep the album by hand to write the other fields. "
                if name == "date"
                else ""
            )
            + "Settings' rule-conflict check (the settings conflict check) names the rules a "
            "policy overrides."
        ),
        when_to_change=(
            f"Choose a policy when you curate the {label.lower()} by hand or in another program "
            "and do not want to choose Keep current on every proposal."
        ),
        safety=_SAFETY,
    )


def _analyzed_policy(label: str, before: str, measured: str, short: str) -> SettingDetails:
    return SettingDetails(
        decides=(
            f"Under the default Fill only if empty, a track tagged {before} keeps it while one "
            f"with an empty tag can receive the measured {measured}; Never change keeps every "
            f"file's {short}."
        ),
        options=(
            choice(
                "propose",
                "Propose changes",
                f"Offer the measured {label} when the file's value would change.",
            ),
            choice(
                "fill_if_empty",
                "Fill only if empty · Recommended",
                f"Offer a measured {label} only for a file whose tag is empty.",
            ),
            choice(
                "strong_evidence_only",
                "Strong evidence only",
                f"Offer a change when the local analyzer is confident in its {label} measurement.",
            ),
            choice(
                "never_change",
                "Never change",
                f"Keep the file's {label} in every audio-analysis write.",
            ),
        ),
        default=(
            "Fill only if empty. This keeps existing tags while allowing a confirmed write "
            "to fill gaps in the library."
        ),
        example=(
            f"With Fill only if empty, a track tagged {before} keeps that value. A track with "
            f"an empty tag can receive the measured {measured}."
        ),
        interactions=(
            "The BPM and initial key policies are independent. Strong evidence uses the local "
            "analyzer's confidence decision for this field."
        ),
        when_to_change=(
            "Choose Strong evidence only to require a confident measurement, or Never change "
            "to keep the tag in every file."
        ),
        safety=(
            "A change needs a usable measurement and a confirmed write preview. The write keeps "
            "a verified backup and supports Undo."
        ),
    )


DETAILS: dict[str, SettingDetails] = {
    "field_policy_bpm": _analyzed_policy("BPM", "118 BPM", "120 BPM", "BPM"),
    "field_policy_initial_key": _analyzed_policy("initial key", "A minor", "C major", "key"),
    "field_policy_title": _policy(
        "title",
        "Title",
        _Example(
            'The Beatles "Hey Jude"',
            '"Hey Jude (Remastered 2015)"',
            '"Hey Jude"',
            "an untitled clip gets the title its fingerprint names; a titled file keeps its own.",
            'a title from a likely (not certain) match, "Strangers in Paradise" for "Stranger in '
            'Paradise", is kept.',
        ),
        release=False,
        extra="",
        opening=(
            'Never change keeps "Hey Jude (Remastered 2015)" where research proposes "Hey '
            'Jude", Fill only if empty titles only an untitled file, and Strong evidence only '
            "needs a certain recording match."
        ),
    ),
    "field_policy_artist": _policy(
        "artist",
        "Artist",
        _Example(
            '"Takin\' Care of Business"',
            '"Bachman Turner Overdrive"',
            "the Plex spelling with an en dash",
            "a file without an artist tag gets the identified act; a tagged file keeps its "
            "spelling.",
            "a credit from a likely match is kept; a certain fingerprint match is written.",
        ),
        release=False,
        extra=(
            "The artist-name unification and the Plex spelling are rules: under Never change or "
            "Fill only if empty they leave the file's artist as it is."
        ),
        opening=(
            'Never change keeps "Bachman Turner Overdrive" where research proposes the Plex '
            "spelling with an en dash, Fill only if empty fills only a missing artist, and Strong "
            "evidence only needs a certain recording match."
        ),
    ),
    "field_policy_album": _policy(
        "album",
        "Album",
        _Example(
            'Chicago "If You Leave Me Now"',
            '"Greatest Hits"',
            '"Chicago X" (1976)',
            "a file without an album gets research's album and its date; Chicago keeps "
            '"Greatest Hits" and its date.',
            'a proposed album whose release match is only likely (a reissue), "Chicago X '
            '(Expanded)", is kept with its date.',
        ),
        release=True,
        extra="",
        opening=(
            'Never change keeps "Greatest Hits" on Chicago\'s "If You Leave Me Now" where '
            'research proposes "Chicago X", Strong evidence only needs certain recording and '
            "release matches, and a kept album keeps its date."
        ),
    ),
    "field_policy_date": _policy(
        "date",
        "Date",
        _Example(
            'Chicago "If You Leave Me Now"',
            '"1989"',
            '"1976-06-14"',
            "a file without a date gets research's; a dated file keeps its date.",
            "a date from a likely release match is kept, and an album change with it is held.",
        ),
        release=True,
        extra="",
        opening=(
            'Never change keeps "1989" on Chicago\'s "If You Leave Me Now" where research '
            'proposes "1976-06-14", and an album change whose date a policy keeps is held for '
            "Review, never half-written."
        ),
    ),
    "field_policy_genre": _policy(
        "genre",
        "Genre",
        _Example(
            'Fleetwood Mac "Dreams"',
            '"Soft Rock"',
            '"Rock"',
            'a junk genre such as "BadMusic" counts as no genre, so "Rock" is written; "Soft '
            'Rock" is kept.',
            "a genre from a likely release match is kept.",
        ),
        release=True,
        extra=(
            "A junk genre (Junk genres) counts as no genre for Fill only if empty; under "
            "Never change a junk genre stays and the genre repair leaves the file out."
        ),
        opening=(
            'Never change keeps "Soft Rock" on Fleetwood Mac\'s "Dreams" where research '
            'proposes "Rock", Fill only if empty writes only a missing genre, and Strong '
            "evidence only needs certain recording and release matches."
        ),
    ),
    "field_policy_composer": _policy(
        "composer",
        "Composer",
        _Example(
            'Toto "Africa"',
            '"Paich"',
            '"David Paich; Jeff Porcaro"',
            'an empty composer gets "David Paich; Jeff Porcaro"; "Paich" is kept.',
            "a composer from a likely recording match is kept.",
        ),
        release=False,
        extra="The credits repair (credits repair) honours it too.",
        opening=(
            'Never change keeps "Paich" on Toto\'s "Africa" where research proposes "David '
            'Paich; Jeff Porcaro", Fill only if empty writes only a missing composer, and Strong '
            "evidence only needs a certain recording match."
        ),
    ),
    "field_policy_producer": _policy(
        "producer",
        "Producer",
        _Example(
            'Michael Jackson "Billie Jean"',
            '"Q. Jones"',
            '"Quincy Jones; Michael Jackson"',
            'an empty producer gets "Quincy Jones; Michael Jackson"; "Q. Jones" is kept.',
            "a producer from a likely release match is kept.",
        ),
        release=True,
        extra="The credits repair (credits repair) honours it too.",
        opening=(
            'Under Fill only if empty an empty producer on "Billie Jean" gets research\'s '
            '"Quincy Jones; Michael Jackson" while a credit the file has is kept, and Strong '
            "evidence only needs certain recording and release matches."
        ),
    ),
    "field_policy_publisher": _policy(
        "publisher",
        "Publisher",
        _Example(
            'Miles Davis "So What"',
            '"Columbia"',
            '"Columbia/Legacy"',
            'an empty publisher gets "Columbia/Legacy"; "Columbia" is kept.',
            "a label from a likely (reissue) release match is kept.",
        ),
        release=True,
        extra="",
        opening=(
            'Never change keeps "Columbia" on Miles Davis\'s "So What" where research proposes '
            '"Columbia/Legacy", Fill only if empty writes only a missing publisher, and Strong '
            "evidence only keeps the file's label against a likely reissue match."
        ),
    ),
    "field_policy_cover": SettingDetails(
        decides=(
            "Write a cover leaves each protected track unticked, so under Fill only if empty a "
            "track that already has a front cover keeps it while one without gets the reviewed "
            "cover."
        ),
        options=(
            choice(
                "propose",
                "Propose changes · Recommended",
                "Preview and write the reviewed cover as usual.",
            ),
            choice(
                "fill_if_empty",
                "Fill only if empty",
                "Leave tracks that already have a front cover as they are.",
            ),
            choice(
                "strong_evidence_only",
                "Strong evidence only",
                "Use an explicitly reviewed cover or a certain recording and release match.",
            ),
            choice("never_change", "Never change", "Keep the front cover of every track."),
        ),
        default="Propose changes. Review the new front cover and confirm which tracks receive it.",
        interactions=(
            "This policy also applies to covers you choose yourself. The setting for values "
            "you type applies to tag edits."
        ),
        when_to_change="Choose a policy to protect front covers you curate yourself.",
        safety=(
            "Write a cover leaves protected rows unticked. A policy change can invalidate a "
            "preview before any file writes."
        ),
        example=(
            "With Fill only if empty, a write can supply a front cover for a track that has "
            "none. A track with a front cover keeps it."
        ),
    ),
    "field_policy_reviewer_values": SettingDetails(
        decides=(
            "Whether the field write policies also cover a value you type yourself in Review "
            "(Approve values, Approve with my values, or a reviewer decision with values)."
        ),
        options=(
            choice(
                "exempt",
                "Write the values I type · Recommended",
                "A value you type is your own edit and is written, whatever the field's policy. "
                'Example: Genre is Never change, and you type "Comedy" for a stand-up track: '
                '"Comedy" is written.',
            ),
            choice(
                "apply",
                "Apply the policies to them too",
                "A value you type is kept out like research's: under Never change it is not "
                "written, under Fill only if empty only where the file has none. Example: the "
                'same "Comedy" is not written; the track keeps its genre.',
            ),
        ),
        default=(
            "Write the values I type: a value you type is a decision you made for that file, so a "
            "standing policy for research's proposals does not undo it."
        ),
        interactions=(
            "The eight field policies (Field policy: Title through Field policy: Publisher)."
        ),
        when_to_change=(
            "Choose Apply when several people review and the policies must hold for everyone's "
            "typed values too."
        ),
        safety=_SAFETY,
        example=(
            "With this set to apply the policies too, an existing genre stays intact under Fill "
            "only if empty even if you type a new genre in Review."
        ),
    ),
}
