"""The curation rules with an explicit precedence, and their conflicts (0.7.95).

The system identifies conflicting rules so the logic cannot be configured to conflict. Each
rule is a setting (docs/album-choice-rules.md); this
module models them as rules over the decision they make for one track (the release, the album
artist, the artist spelling, the date), with one precedence per decision
(:data:`PRECEDENCE`, documented in docs/album-choice-rules.md "Rule precedence"), and finds:

* **precedence** conflicts: two rules the current settings let disagree on one track. The
  precedence names the winner (for example the recording rule (v) over an edition ruling (ce):
  ruling (ch)); research and the spelling audits follow it and record ``rule_conflict``
  evidence at decision time (:func:`rule_conflict_evidence`).
* **inert** settings: a rule another rule's choice switches off (ruling (q) needs (d)'s
  ``artist_single``; (p) needs (a)'s ``not_counted``); the setting has no effect until the other
  changes.
* **unresolvable** conflicts: a configuration the precedence cannot decide (a preferred-spelling
  cycle or chain, one variant given two preferred spellings). ``settings.update`` (and the
  desktop's Save) refuses a change that introduces one (``rule_conflict_updates`` =
  ``refuse_unresolvable``, the default; ``warn_only`` saves and lists it).

The codes here are internal identifiers (:data:`RULES`, the pairs, the tiers). Every document this
module returns, and every text in it, names a rule by its name
(:data:`~beatneat.domain.curation_rule_names.RULE_NAMES`, what the desktop shows) and its
setting key; no client reads a code (0.8.36).

Pure functions over :class:`~beatneat.config.UserSettings`; no I/O. ``settings.conflicts``
(HTTP ``GET /v1/settings/conflicts``, MCP ``settings_conflicts``, the terminal's ``automation
call settings.conflicts``) and Settings' rule-conflict row show :func:`conflict_report`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal

from beatneat.config import UserSettings
from beatneat.domain.curation_rule_names import RULE_NAMES, joined_names, rule_name
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.identification import EvidenceItem
from beatneat.domain.spelling_splits import is_billing_form, spelling_key

type ConflictKind = Literal["precedence", "inert", "unresolvable"]
type Decision = Literal[
    "release",
    "album_artist",
    "artist_spelling",
    "date",
    "cover",
    "write",
    "title",
    "copies",
    "duplicates",
    "content_album",
    "content_credit",
    "content_date",
    "genre",
    "settings",
]

RULE_CONFLICT_KIND: Final = "rule_conflict"
RULE_CONFLICT_SOURCE: Final = "BeatNeat rules"
# The informational summary mark Review shows beside a decision two rules disagreed on.
RULE_CONFLICT_MARKER: Final = "two rules disagreed; the precedence decided (rule_conflict) v1"


@dataclass(frozen=True, slots=True)
class Rule:
    """One ruling and the setting that governs it."""

    ruling: str  # internal: "(ce)", or a short identifier for an unlettered rule ("Plex name")
    setting: str
    label: str

    @property
    def name(self) -> str:
        """The rule's name, as clients and the desktop read it ("Song only on a foreign
        edition")."""

        return rule_name(self.ruling)


RULES: Final[Mapping[str, Rule]] = {
    rule.ruling: rule
    for rule in (
        Rule("(a)", "album_choice_bonus_track_album", "bonus-only editions do not count"),
        Rule("(d)", "album_choice_lead_single_before_soundtrack", "lead single before soundtrack"),
        Rule("(c)", "album_choice_hits_collection_debut", "new song first on a hits collection"),
        Rule("(j)", "album_choice_single_before_hits_collection", "single before hits collection"),
        Rule("(k)", "album_choice_collection_new_recording", "new recording on a collection"),
        Rule("(l)", "album_choice_film_composer_soundtrack_artist", "one-composer soundtrack"),
        Rule("(p)", "album_choice_edition_only_release", "only on a bonus or deluxe edition"),
        Rule("(q)", "album_choice_same_day_single_soundtrack", "single and soundtrack same day"),
        Rule("(r)", "album_choice_single_much_later_album", "album 5+ years after the single"),
        Rule("(v)", "album_choice_longer_take", "a take's own first release"),
        Rule("(w)", "album_choice_collection_remix", "remix first on a hits collection"),
        Rule("(af)", "artist_name_preferred_spellings", "the band's preferred spelling"),
        Rule("(ak)", "album_choice_date_source_order", "MusicBrainz date over Wikipedia"),
        Rule("(al)", "album_choice_unordered_single_soundtrack", "unordered single/soundtrack"),
        Rule("(at)", "album_choice_uncontradicted_precise_date", "the more precise date"),
        Rule("(az)", "album_choice_unordered_single_hits_collection", "unordered single/hits"),
        Rule("(bj)", "album_choice_unordered_single_compilation", "unordered single/compilation"),
        Rule("(bm)", "album_choice_reissue_only_catalog_date", "the original LP year"),
        Rule("(bn)", "album_artist_accompaniment_credit", "album artist plain name"),
        Rule("(bo)", "album_choice_title_song_soundtrack", "title songs on Various Artists"),
        Rule("(bp)", "album_choice_soundtrack_edit_single", "full version takes the single"),
        Rule("(bx)", "album_choice_hits_bonus_disc", "a hits collection's bonus disc"),
        Rule("(ce)", "album_choice_foreign_edition_album", "a foreign edition"),
        Rule("(cf)", "album_choice_bonus_disc_b_side", "a special edition's bonus disc"),
        Rule("(cd)", "album_choice_radio_edit_collection", "a radio edit takes the collection"),
        Rule("(cg)", "artist_name_release_billing", "the act's own billing name"),
        Rule("(ch)", "album_choice_edition_recording", "the recording's own first release"),
        Rule("(cj)", "album_artist_joint_album", "a joint album's whole joint credit"),
        Rule("(ck)", "representative_cover_tie_in", "representative covers avoid tie-ins"),
        Rule("(cl)", "album_write_original_frames", "an album write aligns compilation frames"),
        Rule("(cm)", "album_choice_radio_edit_recording", "a radio edit is its own recording"),
        # 0.7.96 part A: rules (cv)-(dg) and the rules they refine.
        Rule("(cv)", "album_choice_length_fingerprint_identity", "length and fingerprint win"),
        Rule(
            "(bb)", "album_choice_machine_renamed_file_name", "tags and folder over a renamed name"
        ),
        Rule("A8", "identity_fingerprint_conflict", "a fingerprint naming another act is held"),
        Rule("(cw)", "album_choice_long_version_lp", "a long version's same-year LP"),
        Rule("(bs)", "album_choice_long_version", "a long version's first release"),
        Rule("(cx)", "album_choice_near_match_remix_title", "a remix-titled closest version"),
        Rule("(bu)", "album_choice_near_match_mix", "a soundtrack mix's closest album"),
        Rule("(cy)", "approved_copy_album_rips", "album rips left intact"),
        Rule("(ay)", "approved_copy_contradictions", "approved copies rewritten in a follow-up"),
        Rule("(cz)", "approved_longer_copy_no_fingerprint", "longer tape rips writeable"),
        Rule("Aligned identity", "approved_contradictions_identity", "a direct fingerprint match"),
        Rule("(da)", "album_choice_independent_debut", "an independent debut is the original"),
        Rule("(bz)", "album_choice_demo_album", "a demo album unless replaced"),
        Rule("(db)", "album_choice_reissue_soundtrack_song", "a reissue keeps the soundtrack"),
        Rule("(aj)", "album_choice_va_original_album_edition", "the album edition after a debut"),
        Rule("(dc)", "album_choice_remaster_outtake_date", "an outtake's original album date"),
        Rule("(dc) quality", "duplicate_copies_quality_remaster", "remasters win a measured tie"),
        Rule("(dd)", "approved_regional_twins", "regional twins kept or the original edition"),
        Rule("(ad)", "album_choice_regional_title", "another region's written title kept"),
        Rule("(ae)", "album_choice_retitled_reissue", "a retitled reissue's best-known title"),
        Rule("(de)", "album_title_original_edition", "the printed original edition's title"),
        Rule("Album title source", "album_title_source", "the release's own title or the group's"),
        Rule(
            "(df)", "album_choice_implausible_musicbrainz_date", "MusicBrainz's date if plausible"
        ),
        Rule("(dg)", "album_choice_same_month_composer_soundtrack", "a single in its month"),
        Rule(
            "Release credit over VA",
            "album_artist_various_on_artist_album",
            "an artist album's credit over a raw Various Artists",
        ),
        # 0.7.96 part B: rules (cn)-(cu) (non-music content).
        Rule("(bd)", "album_choice_credited_name", "the credited name"),
        Rule("A7", "album_artist_joint_track_credit", "the release's own album credit"),
        Rule("(cn)", "content_class_detection", "non-music content is classified"),
        Rule("(co)", "content_grouping_shape", "a source's own album from three clips"),
        Rule("(cp)", "content_grouping_date", "a grouping's date is its source's first year"),
        Rule("(cq)", "content_comedy_genre", "the comedy genre is Comedy"),
        Rule("(cr)", "content_unidentified_artist", "an unidentified bite is [unknown]"),
        Rule("(cs)", "content_no_artist_credit", "[no artist] releases take the label"),
        Rule("(ct)", "content_personal_recordings", "personal recordings stay private"),
        Rule("(cu)", "content_clip_credit", "a clip is credited to its show or film"),
        Rule("Cover kinds", "representative_cover_kinds", "representative cover kinds in order"),
        Rule("Singles", "album_choice_single_later_album", "a single's later album"),
        Rule(
            "VA originals", "album_choice_va_original_later_album", "a VA original's artist album"
        ),
        Rule("Plex name", "artist_name_canonical_source", "artist spelling = the Plex name"),
        # 0.7.97 part A: ruling (dh) and the write path's choices.
        Rule("(dh)", "title_repeat_suffix", "a repeated title is numbered (2), (3)"),
        Rule("Reviewer values", "manual_value_convergence", "a reviewer's value written as given"),
        Rule(
            "Album spelling",
            "album_artist_convergence_spelling",
            "one act's spelling on the album's copies",
        ),
        Rule(
            "Filename collisions",
            "tranche_filename_collisions",
            "a taken name: a duplicate or a numbered name",
        ),
        Rule(
            "Stereo re-recording",
            "stereo_rerecording_signal",
            "a stereo copy of a mono-era hit is a re-recording",
        ),
        Rule("Film premiere", "album_date_film_premiere", "a premiere is no soundtrack date"),
        # 0.8.37 (part RP): the field write policies.
        Rule("Field policy: Album", "field_policy_album", "the album a policy keeps"),
        Rule("Field policy: Artist", "field_policy_artist", "the artist a policy keeps"),
        Rule("Field policy: Date", "field_policy_date", "the date a policy keeps"),
        Rule("Field policy: Genre", "field_policy_genre", "the genre a policy keeps"),
        Rule("Junk genres", "junk_genres", "a junk genre is never a real genre"),
    )
}


@dataclass(frozen=True, slots=True)
class PrecedenceTier:
    """One step of a decision's precedence: earlier tiers win over later ones. ``rulings`` are
    internal identifiers; :attr:`rules` and the document name them."""

    name: str
    rulings: tuple[str, ...]
    reason: str

    @property
    def rules(self) -> tuple[str, ...]:
        """The tier's rules by name; an entry that is no coded rule ("override", "Catalog
        genre") stays as its text."""

        return tuple(rule_name(ruling) for ruling in self.rulings)

    def document(self) -> dict[str, Any]:
        return {"name": self.name, "rules": list(self.rules), "reason": self.reason}


# The precedence of each decision (earlier wins). docs/album-choice-rules.md "Rule precedence"
# states the same order; tests/unit/application/test_v0795_rule_conflicts.py keeps them equal.
PRECEDENCE: Final[Mapping[str, tuple[PrecedenceTier, ...]]] = {
    "release": (
        PrecedenceTier(
            "identity",
            ("(av)", "(cv)", "(bb)", "(bc)", "(bi)", "(bt)", "A8", "Stereo re-recording"),
            "which recording the file holds is settled first: identity holds and fingerprints; "
            "the length and fingerprint together win over the tags; a stereo copy of a mono-era "
            "hit is a re-recording",
        ),
        PrecedenceTier(
            "recording",
            ("(v)", "(ch)", "(cm)", "(by)", "(cx)", "(bu)", "(cw)", "(bs)", "(br)"),
            "a take's own first release: no rule may move a file onto another recording's "
            "release (a radio edit is a recording of its own; Closest album version titled a "
            "remix and Long version on an LP and a 12-inch refine Soundtrack mix close to the "
            "album version and Long version)",
        ),
        PrecedenceTier(
            "edition",
            ("(ce)", "(cf)", "(bx)", "(dc)", "(p)", "(bg)", "(ba)"),
            "the edition a rule names, inside the album the album rules chose; Hits "
            "collection's bonus disc extends Song only on an edition and yields to its review; "
            "an outtake on a remaster keeps the album's date",
        ),
        PrecedenceTier(
            "narrow album rules",
            (
                "(bp)",
                "(bj)",
                "(dg)",
                "(q)",
                "(bf)",
                "(br)",
                "(az)",
                "(j)",
                "(w)",
                "(r)",
                "(cc)",
                "(cd)",
                "(db)",
                "(da)",
            ),
            "a narrower rule over the general one it refines (Single and VA compilation, "
            "unorderable, Single before a soundtrack of edits and Single in a composer "
            "soundtrack's month over Single and soundtrack the day cannot order; Single and "
            "soundtrack the same day after Lead single before its soundtrack; Single before a "
            "hits collection and Single and hits collection, unorderable after New song on a "
            "hits collection; Remix on a hits collection after New recording on a collection; "
            "Album years after the single after Single later on an album; Soundtrack song added "
            "on a reissue over Album edition after a soundtrack; Independent debut replaced "
            "later beside Act's own demo album)",
        ),
        PrecedenceTier(
            "general album rules",
            (
                "Singles",
                "VA originals",
                "(a)",
                "(aj)",
                "(al)",
                "(bz)",
                "(c)",
                "(d)",
                "(k)",
                "(o)",
                "(z)",
            ),
            "the singles and VA-originals policies and the rules that define them",
        ),
    ),
    "album_artist": (
        PrecedenceTier(
            "reviewer value",
            ("Reviewer values",),
            "a reviewer's own album artist is written as given",
        ),
        PrecedenceTier(
            "cast and concept albums", ("(f)", "(am)", "(bq)", "(ag)"), "stage and studio casts"
        ),
        PrecedenceTier(
            "title songs",
            ("(bo)",),
            "a title song stays Various Artists over Film soundtrack by one composer",
        ),
        PrecedenceTier("composer", ("(l)", "(y)", "(h)"), "a one-composer film soundtrack"),
        PrecedenceTier(
            "release credit",
            ("(cj)", "(bw)", "(i)", "(ah)", "A7", "Release credit over VA"),
            "the release's own album credit (a joint album's whole joint credit; an artist "
            "album's credit over a raw Various Artists)",
        ),
        PrecedenceTier("plain name", ("(bn)",), "the album artist without accompaniment"),
    ),
    "artist_spelling": (
        # 0.9.10: the first three are ``domain/artist_names.chosen_spelling``, which every place
        # that spells an artist asks.
        PrecedenceTier("user override", ("override",), "your own pick in Artist names"),
        PrecedenceTier("preferred spelling", ("(af)",), "the band's own preferred spelling (98°)"),
        PrecedenceTier(
            "your alphabet",
            ("Artist names in your alphabet",),
            "the artist's name in your alphabet, only while that setting is on",
        ),
        PrecedenceTier(
            "release billing",
            ("(cg)", "(bd)"),
            "the act's own billing on the release (Nilsson) and the credited name",
        ),
        PrecedenceTier(
            "recorded authority", ("Plex name",), "the Plex artist's name, else MusicBrainz's"
        ),
        PrecedenceTier(
            "plain name", ("(bn)",), "an album artist's plain name, spelled by the tiers above"
        ),
        PrecedenceTier(
            "album convergence",
            ("Album spelling",),
            "one act's spelling on the album's other copies, only after the tiers above",
        ),
    ),
    "date": (
        PrecedenceTier("original LP year", ("(bm)",), "a later CD's catalog date never wins"),
        PrecedenceTier(
            "precise date", ("(at)",), "an uncontradicted fuller date refines Release date sources"
        ),
        PrecedenceTier(
            "plausible date",
            ("(df)", "Film premiere"),
            "MusicBrainz's date only when it looks right; a film's premiere is no soundtrack "
            "album's date",
        ),
        PrecedenceTier("source order", ("(ak)",), "MusicBrainz over Wikipedia"),
        PrecedenceTier(
            "release dates",
            ("(bh)", "(dc)", "(ba)"),
            "a new mix's own date, an outtake's original album date, an edition's",
        ),
    ),
    # 0.7.96 part A: the album title (rulings de, dd, ad, ae).
    "title": (
        PrecedenceTier(
            "regional twins",
            ("(dd)", "(ad)"),
            "approved regional twins keep or follow the original edition",
        ),
        PrecedenceTier("best-known title", ("(ae)",), "a retitled reissue's best-known title"),
        PrecedenceTier(
            "printed title",
            ("(de)", "Album title source"),
            "the title printed on the decided original edition",
        ),
        PrecedenceTier(
            "repeated title",
            ("(dh)",),
            "a song title repeated inside one album or show is numbered on its later copies, "
            "after the title is decided",
        ),
    ),
    # 0.7.96 part A: approved copies the contradictions audit lists (cy, cz, ay).
    "copies": (
        PrecedenceTier("album rips", ("(cy)",), "a copy inside a complete album rip stays intact"),
        PrecedenceTier(
            "identity", ("Aligned identity", "(cz)"), "a direct fingerprint match, or a tape rip"
        ),
        PrecedenceTier("follow-up rewrite", ("(ay)",), "approved copies rewritten to the decision"),
        PrecedenceTier(
            "taken names",
            ("Filename collisions",),
            "a copy of the same audio holding a standardized name is a duplicate, never numbered",
        ),
    ),
    # 0.7.96 part A: which duplicate copy is kept (ruling dc's quality evidence).
    "duplicates": (
        PrecedenceTier(
            "measured quality", ("Measured quality",), "the audio-quality factors in order"
        ),
        PrecedenceTier("remaster", ("(dc) quality",), "a remaster wins a measured tie"),
        PrecedenceTier("location", ("Location priority",), "the location priority and ties"),
    ),
    # 0.7.95 (ruling ck): which representative cover is offered first.
    "cover": (
        PrecedenceTier(
            "tie-ins last", ("(ck)",), "a film or TV tie-in cover after the act's other images"
        ),
        PrecedenceTier("kind order", ("Cover kinds",), "the kinds in the order Settings lists"),
    ),
    # 0.7.95 (ruling cl): what an album write does to the frames it does not set.
    "write": (
        PrecedenceTier(
            "field policies",
            ("Field policy: Date", "Field policy: Album"),
            "a field your policy keeps is never written; an album change whose date it keeps "
            "holds the track, never a half-written album",
        ),
        PrecedenceTier(
            "Various Artists albums",
            ("VA originals",),
            "a Various Artists album keeps its compilation frames",
        ),
        PrecedenceTier(
            "album write", ("(cl)",), "the original date, compilation flag and VA sort aligned"
        ),
        PrecedenceTier(
            "tag preservation", ("Tag preservation",), "every other frame byte for byte"
        ),
    ),
    # 0.7.96 part B: non-music content (rules cn-cu).
    "content_album": (
        PrecedenceTier(
            "privacy",
            ("(ct)",),
            "a personal recording joins only the private grouping, whatever else applies",
        ),
        PrecedenceTier(
            "real release",
            ("Real release",),
            "a clip that is a track of a real release keeps that release",
        ),
        PrecedenceTier(
            "unidentified source",
            ("(cr)",),
            "an unidentified clip names no source, so it never gets an album of its own",
        ),
        PrecedenceTier(
            "grouping shape",
            ("(co)", "(cn)"),
            "a source's own album from three distinct clips, else its class's shared album",
        ),
    ),
    "content_credit": (
        PrecedenceTier(
            "readable credit",
            ("(cs)",),
            "a [no artist] release takes its series or label as a readable artist",
        ),
        PrecedenceTier("show or film", ("(cu)",), "a clip is credited to its show or film"),
        PrecedenceTier("credited name", ("(bd)", "A7"), "the release's own credit"),
    ),
    "content_date": (
        PrecedenceTier(
            "real release date", ("Real release",), "a real release's own first release date"
        ),
        PrecedenceTier(
            "grouping date",
            ("(cp)",),
            "a single source's first year, else no date (stale dates and original-date frames "
            "cleared)",
        ),
        PrecedenceTier("album write", ("(cl)",), "original-date frames follow the grouping's date"),
    ),
    "genre": (
        PrecedenceTier(
            "content class genre",
            ("(cq)", "(cn)"),
            "Comedy for comedy clips, the class's genre for the other groupings",
        ),
        PrecedenceTier("catalog genre", ("Catalog genre",), "the sourced genre of a music track"),
    ),
}


@dataclass(frozen=True, slots=True)
class RuleState:
    """One rule of a conflict with its setting's value; ``ruling`` is the internal identifier."""

    ruling: str
    setting: str
    value: str

    @property
    def name(self) -> str:
        return rule_name(self.ruling)

    def document(self) -> dict[str, str]:
        return {"rule": self.name, "setting": self.setting, "value": self.value}


@dataclass(frozen=True, slots=True)
class RuleConflict:
    """Two (or more) rules the settings let disagree on one track, and how that is decided.
    ``winner`` is the winning rule's internal identifier; the document names it."""

    id: str
    kind: ConflictKind
    decision: Decision
    rules: tuple[RuleState, ...]
    winner: str | None
    precedence: str
    resolution: str
    example: str
    detail: Mapping[str, Any] = field(default_factory=dict)

    @property
    def settings(self) -> frozenset[str]:
        return frozenset(rule.setting for rule in self.rules)

    def document(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "decision": self.decision,
            "rules": [rule.document() for rule in self.rules],
            "winner": None if self.winner is None else rule_name(self.winner),
            "precedence": self.precedence,
            "resolution": self.resolution,
            "example": self.example,
            **({"detail": dict(self.detail)} if self.detail else {}),
        }


def _state(settings: UserSettings, ruling: str) -> RuleState:
    rule = RULES[ruling]
    value = getattr(settings, rule.setting)
    if isinstance(value, list | tuple):
        value = ", ".join(str(item) for item in value)
    return RuleState(ruling, rule.setting, str(value))


@dataclass(frozen=True, slots=True)
class _Pair:
    id: str
    decision: Decision
    rulings: tuple[str, ...]
    active: Callable[[UserSettings], bool]
    winner: Callable[[UserSettings], str]
    precedence: str
    resolution: Callable[[UserSettings], str]
    example: str
    kind: ConflictKind = "precedence"


def _recording_winner(settings: UserSettings) -> str:
    return (
        "(ch)" if settings.album_choice_edition_recording == "recording_first_release" else "(ce)"
    )


_PAIRS: Final[tuple[_Pair, ...]] = (
    _Pair(
        "recording_over_foreign_edition",
        "release",
        ("(ce)", "(v)", "(ch)"),
        lambda s: s.album_choice_foreign_edition_album == "foreign_edition",
        _recording_winner,
        "recording (Longer take, Ruled edition with another recording) > edition (Song only on "
        "a foreign edition)",
        lambda s: (
            "When the foreign edition (Song only on a foreign edition) carries another recording "
            "than the file, the file recording's own first release wins (Ruled edition with "
            "another recording; the recording rule Longer take)."
            if s.album_choice_edition_recording == "recording_first_release"
            else (
                "Ruled edition with another recording chooses the foreign edition even "
                "if it carries a different recording."
            )
        ),
        'Jet "Hey Kids": Shine On\'s US edition carries the 2006 re-recording; the file is the '
        '2003 original, first on the B-side of the UK "Are You Gonna Be My Girl" single, so the '
        "single wins.",
    ),
    _Pair(
        "recording_over_special_edition",
        "release",
        ("(cf)", "(v)", "(ch)"),
        lambda s: s.album_choice_bonus_disc_b_side == "special_edition",
        lambda s: (
            "(ch)" if s.album_choice_edition_recording == "recording_first_release" else "(cf)"
        ),
        "recording (Longer take, Ruled edition with another recording) > edition (B-side first "
        "on a bonus disc)",
        lambda s: (
            "When the special edition's bonus disc (B-side first on a bonus disc) carries another "
            "recording (a remix, a re-recording) than the file, the file recording's own first "
            "release wins."
            if s.album_choice_edition_recording == "recording_first_release"
            else (
                "Ruled edition with another recording chooses the special edition even "
                "if it carries a different recording."
            )
        ),
        'Moby "Whispering Wind": the special edition\'s bonus disc carries the B-side; a remix '
        "on that disc would not take a file of the original B-side.",
    ),
    _Pair(
        "compilation_single_over_soundtrack_rule",
        "release",
        ("(al)", "(bj)"),
        lambda s: (
            (
                s.album_choice_unordered_single_soundtrack,
                s.album_choice_unordered_single_compilation,
            )
            not in {("soundtrack", "compilation"), ("review", "review")}
        ),
        lambda _s: "(bj)",
        "narrow (Single and VA compilation, unorderable) > general (Single and soundtrack the "
        "day cannot order)",
        lambda s: (
            "Single and VA compilation, unorderable chooses for a single and a Various "
            "Artists compilation the day cannot order. Single and soundtrack the day "
            "cannot order still governs soundtracks."
        ),
        'Eartha Kitt "Santa Baby": the 1953 single, not the VA Christmas compilation (Single and '
        'VA compilation, unorderable); Kenny Loggins "Sweet Freedom" keeps the Running Scared '
        "soundtrack (Single and soundtrack the day cannot order).",
    ),
    _Pair(
        "soundtrack_edit_single_over_soundtrack_rule",
        "release",
        ("(al)", "(bp)"),
        lambda s: (
            s.album_choice_soundtrack_edit_single == "single"
            and s.album_choice_unordered_single_soundtrack == "soundtrack"
        ),
        lambda _s: "(bp)",
        "narrow (Single before a soundtrack of edits) > general (Single and soundtrack the day "
        "cannot order)",
        lambda _s: (
            "A soundtrack that carried only edits of a song does not take a full version first "
            "released on the single (Single before a soundtrack of edits), even where Single and "
            "soundtrack the day cannot order would keep the soundtrack."
        ),
        'Melanie B "Word Up": the single two weeks before the Austin Powers soundtrack, which '
        "carried only edits, takes the full version.",
    ),
    _Pair(
        "edition_only_review_over_bonus_disc",
        "release",
        ("(bx)", "(p)", "(a)"),
        lambda s: (
            s.album_choice_hits_bonus_disc == "bonus_disc_edition"
            and (
                s.album_choice_edition_only_release == "review"
                or s.album_choice_bonus_track_album == "review"
            )
        ),
        lambda s: "(p)" if s.album_choice_edition_only_release == "review" else "(a)",
        "Song only on an edition / Bonus-track album review > Hits collection's bonus disc, "
        "which extends Song only on an edition",
        lambda _s: (
            "Hits collection's bonus disc extends Song only on an edition to a hits "
            "collection's bonus disc. If either Song only on an edition or Bonus track "
            "asks for review, the bonus-disc edition waits for Review."
        ),
        "Crowded House, live \"Don't Dream It's Over\": Recurring Dream's UK bonus disc waits "
        "for Review while Song only on an edition asks for it.",
    ),
    _Pair(
        "title_song_over_composer",
        "album_artist",
        ("(bo)", "(l)"),
        lambda s: (
            s.album_choice_title_song_soundtrack == "various_artists"
            and s.album_choice_film_composer_soundtrack_artist == "composer"
        ),
        lambda _s: "(bo)",
        "title songs (Title song on a composer's soundtrack) > composer (Film soundtrack by one "
        "composer)",
        lambda _s: (
            "A title song on a one-composer film soundtrack keeps album artist Various Artists "
            "(Title song on a composer's soundtrack); the composer (Film soundtrack by one "
            "composer) stays the album artist of the score."
        ),
        'Shirley Bassey "Goldfinger" on John Barry\'s Goldfinger soundtrack: Various Artists, '
        "not John Barry.",
    ),
    _Pair(
        "release_billing_over_plex_name",
        "artist_spelling",
        ("(cg)", "Plex name"),
        lambda s: s.artist_name_canonical_source == "plex",
        lambda s: "(cg)" if s.artist_name_release_billing == "release_credit" else "Plex name",
        "release billing (Act billed shorter than Plex) > recorded authority (Artist name "
        "spelling)",
        lambda s: (
            "An act the release credits by a shorter billing name than its Plex artist keeps the "
            "release's billing (Act billed shorter than Plex); the Plex name applies where the "
            "credit names no other billing form."
            if s.artist_name_release_billing == "release_credit"
            else (
                "Act billed shorter than Plex uses the Plex artist's name for the release credit."
            )
        ),
        '"Nilsson" on Nilsson Schmilsson (1971), not Plex\'s "Harry Nilsson".',
    ),
    _Pair(
        "preferred_spelling_over_plain_name",
        "artist_spelling",
        ("(af)", "(bn)"),
        lambda s: bool(_preferred(s)) and s.album_artist_accompaniment_credit == "plain_name",
        lambda _s: "(af)",
        "preferred spelling (Band's preferred spellings) > plain name (Orchestra in the album "
        "artist)",
        lambda _s: (
            "The plain album artist (Orchestra in the album artist) drops the accompaniment; the "
            "band's preferred spelling (Band's preferred spellings) then spells what remains, over "
            "the Plex name the plain name would give."
        ),
        '98° and Stevie Wonder "True to Your Heart" (Mulan, 1998): album artist "98°", not the '
        'plain Plex name "98 Degrees".',
    ),
    # 0.7.95: rules (cm), (cj), (ck) and (cl).
    _Pair(
        "radio_edit_recording_over_collection",
        "release",
        ("(cd)", "(cm)", "(ch)"),
        lambda s: s.album_choice_radio_edit_collection == "collection",
        lambda s: "(cm)" if s.album_choice_radio_edit_recording == "edit_first_release" else "(cd)",
        "recording (Ruled edition with another recording, Radio edit on a collection) > "
        "collection (Radio edit of a collection's later track)",
        lambda s: (
            "A radio edit is a recording of its own (Radio edit on a collection): Radio edit of a "
            "collection's later track takes the act's collection only when its edition carries "
            "the same edit (fingerprint or length); otherwise the edit keeps its own first "
            "release."
            if s.album_choice_radio_edit_recording == "edit_first_release"
            else (
                "Radio edit of a collection's later track can choose the collection when "
                "it carries a different take."
            )
        ),
        'Baz Luhrmann "Everybody\'s Free (To Wear Sunscreen)": Something for Everybody carries '
        "the same edit, so the collection wins; a collection carrying only the album take "
        "leaves a radio edit on its single.",
    ),
    _Pair(
        "joint_album_over_plain_name",
        "album_artist",
        ("(cj)", "(bn)"),
        lambda s: (
            s.album_artist_joint_album == "joint_credit"
            and s.album_artist_accompaniment_credit == "plain_name"
        ),
        lambda _s: "(cj)",
        "release credit (Joint album's album artist) > plain name (Orchestra in the album artist)",
        lambda _s: (
            "A joint album keeps the whole joint credit as album artist (Joint album's album "
            "artist); the plain name of Orchestra in the album artist, which cuts a 'with' or "
            "accompaniment credit, is not applied to it."
        ),
        "Frank Sinatra and Count Basie's It Might as Well Be Swing (1964): album artist \"Frank "
        'Sinatra & Count Basie", not "Frank Sinatra".',
    ),
    _Pair(
        "tie_in_cover_after_kind_order",
        "cover",
        ("(ck)", "Cover kinds"),
        lambda s: (
            s.representative_cover_tie_in == "avoid_tie_in"
            and "artist_album" in s.representative_cover_kinds
        ),
        lambda _s: "(ck)",
        "tie-ins last (Representative covers: film or TV tie-ins) > kind order "
        "(Representative covers: kinds)",
        lambda _s: (
            "The act's own album cover kind comes first in the kind order, but a film or TV "
            "tie-in cover among them is offered after every other image (Representative covers: "
            "film or TV tie-ins), still before the generated text cover."
        ),
        "Full Blown Rose: the \"Tru Calling\" single's cover is the TV show's, so it is offered "
        "last, after the act's own album cover.",
    ),
    _Pair(
        "va_album_keeps_compilation_frames",
        "write",
        ("(cl)", "VA originals"),
        lambda s: s.album_write_original_frames == "align",
        lambda _s: "VA originals",
        "Various Artists albums (Soundtrack or compilation original) > album write "
        "(Compilation frames on an album write) > tag preservation",
        lambda _s: (
            "An album write aligns the original date and removes the compilation flag and a "
            "Various Artists album-artist sort (Compilation frames on an album write), except on a "
            "Various Artists album (a VA original kept by Soundtrack or compilation original), "
            "which keeps them; every other frame is preserved byte for byte."
        ),
        'Jet "Hey Kids" kept on the Catch That Kid soundtrack keeps TCMP 1; Santana\'s Abraxas '
        "tracks ripped from a compilation lose it.",
    ),
    _Pair(
        "foreign_edition_inert_while_va_originals_kept",
        "release",
        ("(ce)", "VA originals"),
        lambda s: (
            s.album_choice_foreign_edition_album == "foreign_edition"
            and s.album_choice_va_original_later_album == "keep_va_original"
        ),
        lambda _s: "VA originals",
        "Soundtrack or compilation original > Song only on a foreign edition, which refines its "
        "later-album path",
        lambda _s: (
            "When the settings keep the Various Artists original, a later artist album "
            "cannot replace it. This includes the foreign edition governed by Song only "
            "on a foreign edition."
        ),
        'Jet "Hey Kids" stays on the Catch That Kid soundtrack (Various Artists).',
        kind="inert",
    ),
    _Pair(
        "same_day_needs_lead_single",
        "release",
        ("(q)", "(d)"),
        lambda s: (
            s.album_choice_same_day_single_soundtrack == "artist_single"
            and s.album_choice_lead_single_before_soundtrack == "soundtrack"
        ),
        lambda _s: "(d)",
        "Lead single before its soundtrack > Single and soundtrack the same day, which extends it",
        lambda _s: (
            "Single and soundtrack the same day extends Lead single before its soundtrack "
            "to the same day. When Lead single before its soundtrack chooses the "
            "soundtrack, it also chooses the same-day soundtrack."
        ),
        (
            'The Lead single before its soundtrack setting can choose the "Colors" soundtrack '
            "for Ice-T."
        ),
        kind="inert",
    ),
    _Pair(
        "edition_only_needs_bonus_rule",
        "release",
        ("(p)", "(a)"),
        lambda s: (
            s.album_choice_edition_only_release == "edition"
            and s.album_choice_bonus_track_album != "not_counted"
        ),
        lambda _s: "(a)",
        "Bonus-track album > Song only on an edition, which needs bonus-only editions not to count",
        lambda _s: (
            "Song only on an edition applies when bonus-only editions do not count. If "
            "Bonus track asks for review, those songs wait for Review."
        ),
        "A song only on a deluxe edition waits for Review instead of taking that edition.",
        kind="inert",
    ),
    _Pair(
        "hits_rules_need_hits_debut",
        "release",
        ("(j)", "(az)", "(c)"),
        lambda s: s.album_choice_hits_collection_debut != "hits_collection",
        lambda _s: "(c)",
        "New song on a hits collection > Single before a hits collection / Single and hits "
        "collection, unorderable",
        lambda _s: (
            "The rules for earlier and unordered singles only decide between the single "
            "and its hits collection when the Hits collection debut rule permits the "
            "collection."
        ),
        (
            'The Hits collection debut rule can choose Paul Simon "Slip Slidin\' Away" as a '
            "single on its own."
        ),
        kind="inert",
    ),
    _Pair(
        "collection_remix_needs_collection_rule",
        "release",
        ("(w)", "(k)"),
        lambda s: s.album_choice_collection_new_recording == "next_album",
        lambda _s: "(k)",
        "New recording on a collection > Remix on a hits collection, which applies it to remixes",
        lambda _s: (
            "Remix on a hits collection extends New recording on a collection to remixes. "
            "Choosing the later album for new recordings also takes remixes off the "
            "collection."
        ),
        "A remix first on the act's hits collection takes the next album instead.",
        kind="inert",
    ),
    _Pair(
        "much_later_needs_singles_rule",
        "release",
        ("(r)", "Singles"),
        lambda s: s.album_choice_single_later_album != "later_album",
        lambda _s: "Singles",
        "Single later on an album > Album years after the single, which limits its later album",
        lambda _s: (
            "Album years after the single keeps the single when the album came 5+ years "
            "later; with Single later on an album keeping every single, it has "
            "nothing to limit."
        ),
        'Bobby Helms "Jingle Bell Rock" keeps the 1957 single either way.',
        kind="inert",
    ),
    _Pair(
        "title_song_needs_composer_rule",
        "album_artist",
        ("(bo)", "(l)"),
        lambda s: (
            s.album_choice_title_song_soundtrack == "various_artists"
            and s.album_choice_film_composer_soundtrack_artist == "various_artists"
        ),
        lambda _s: "(l)",
        "Film soundtrack by one composer = various_artists makes Title song on a composer's "
        "soundtrack moot",
        lambda _s: (
            "If the film composer setting credits every one-composer soundtrack to "
            "Various Artists, the title song setting cannot use another artist for it."
        ),
        '"Goldfinger" is Various Artists either way.',
        kind="inert",
    ),
    _Pair(
        "precise_date_refines_source_order",
        "date",
        ("(at)", "(ak)"),
        lambda s: s.album_choice_uncontradicted_precise_date == "keep_precise",
        lambda _s: "(at)",
        "precise date (Fuller date no source contradicts) > source order (Release date "
        "sources) when uncontradicted",
        lambda _s: (
            "MusicBrainz's date wins a disagreement (Release date sources); when MusicBrainz has "
            "only a year and another source gives an uncontradicted full date, the fuller date is "
            "kept (Fuller date no source contradicts)."
        ),
        'Earth, Wind & Fire "September": 1978-11-18, not MusicBrainz\'s bare 1978.',
    ),
    _Pair(
        "lp_year_over_catalog_date",
        "date",
        ("(bm)", "(ak)"),
        lambda s: s.album_choice_reissue_only_catalog_date == "original_lp_year",
        lambda _s: "(bm)",
        "original LP year (Only a later CD catalogued) > source order (Release date sources)",
        lambda _s: (
            "When MusicBrainz lists only a later CD, the original LP's year is kept over the "
            "catalog's reissue date."
        ),
        "An LP of 1968 MusicBrainz knows only as a 1990 CD keeps 1968.",
    ),
)


# 0.7.96 part A: rules (cv)-(dg).
_NINTH_SET_PAIRS: Final[tuple[_Pair, ...]] = (
    _Pair(
        "length_fingerprint_over_machine_renamed",
        "release",
        ("(cv)", "(bb)"),
        lambda s: (
            s.album_choice_length_fingerprint_identity == "length_and_fingerprint"
            and s.album_choice_machine_renamed_file_name == "tags_and_folder"
        ),
        lambda _s: "(cv)",
        "identity: length and fingerprint (Length and fingerprint over tags) > tags and folder "
        "(Machine-renamed file name)",
        lambda _s: (
            "A machine-renamed file name follows the tags and the folder (Machine-renamed file "
            "name) unless the file's length and fingerprint both name the file name's song, which "
            "then wins (Length and fingerprint over tags)."
        ),
        'Taylor Hicks: "Do I Make You Proud" in the tags, "The Distance" in the file name; an '
        "AcoustID match of The Distance as long as the file makes it The Distance.",
    ),
    _Pair(
        "length_fingerprint_over_identity_hold",
        "release",
        ("(cv)", "A8"),
        lambda s: (
            s.album_choice_length_fingerprint_identity == "length_and_fingerprint"
            and s.identity_fingerprint_conflict == "hold_for_listen"
        ),
        lambda _s: "(cv)",
        "identity: length and fingerprint (Length and fingerprint over tags) > the listening "
        "hold (Fingerprint names another act)",
        lambda _s: (
            "An AcoustID match naming another act is held for a listen (Fingerprint names another "
            "act) unless the match's recording runs as long as the file: the fingerprint's song "
            "then leads (Length and fingerprint over tags)."
        ),
        'Tool "Schism" under another act\'s tags: a 0.95 match as long as the file leads with '
        "Schism, no hold.",
    ),
    _Pair(
        "long_version_lp_over_twelve_inch",
        "release",
        ("(cw)", "(bs)"),
        lambda s: s.album_choice_long_version == "first_release",
        lambda s: "(cw)" if s.album_choice_long_version_lp == "lp" else "(bs)",
        "recording: the same-year LP (Long version on an LP and a 12-inch) > the 12-inch "
        "single (Long version)",
        lambda s: (
            "A long version on the act's LP of the 12-inch single's year takes the LP (Long "
            "version on an LP and a 12-inch); otherwise the first release of Long version (single "
            "or compilation) stands."
            if s.album_choice_long_version_lp == "lp"
            else "Long version on an LP and a 12-inch can choose the 12-inch single."
        ),
        'After the Fire "Der Kommissar (Long Version)": the LP ATF of 1982, not the 12-inch.',
    ),
    _Pair(
        "remix_title_needs_closest_album",
        "release",
        ("(cx)", "(bu)"),
        lambda s: s.album_choice_near_match_mix == "own_release",
        lambda _s: "(bu)",
        "Soundtrack mix close to the album version = own_release makes Closest album version "
        "titled a remix moot",
        lambda _s: (
            "Closest album version titled a remix extends Soundtrack mix close to the "
            "album version to remix-titled album versions. Choosing the soundtrack mix's "
            "own release leaves the closest album unused."
        ),
        'Fuel "Won\'t Back Down" stays on the Daredevil soundtrack either way.',
        kind="inert",
    ),
    _Pair(
        "album_rips_over_contradiction_rewrite",
        "copies",
        ("(cy)", "(ay)"),
        lambda s: (
            s.approved_copy_album_rips == "leave_intact"
            and s.approved_copy_contradictions == "rewrite_follow_up"
        ),
        lambda _s: "(cy)",
        "album rips (Approved copies in album rips) > follow-up rewrite (Approved copies a "
        "later decision contradicts)",
        lambda _s: (
            "Rewrite approved copies when a later decision contradicts them. List copies "
            "in complete album rips for review and keep those files intact."
        ),
        'Sammy Hagar "Heavy Metal" inside the complete Heavy Metal soundtrack rip stays there.',
    ),
    _Pair(
        "tape_rip_beside_aligned_identity",
        "copies",
        ("(cz)", "Aligned identity"),
        lambda s: (
            s.approved_longer_copy_no_fingerprint == "writeable"
            and s.approved_contradictions_identity == "aligned_pair"
        ),
        lambda _s: "(cz)",
        "identity: a direct match (Contradiction audit recordings), or a tape rip (Longer tape "
        "rips)",
        lambda _s: (
            "Copies pair only by a direct aligned fingerprint match; a copy 4-6 s longer whose "
            "fingerprint matches nothing pairs as a tape rip when the song has one recording "
            "(Longer tape rips)."
        ),
        '"A Whiter Shade of Pale" taped from the radio, 5 s longer than the LP copy.',
    ),
    _Pair(
        "independent_debut_beside_demo_album",
        "release",
        ("(da)", "(bz)"),
        lambda s: (
            s.album_choice_independent_debut == "original_album"
            and s.album_choice_demo_album == "album_unless_replaced"
        ),
        lambda _s: "(da)",
        "narrow (Independent debut replaced later) beside Act's own demo album: a regular debut "
        "is no demo",
        lambda _s: (
            "A demo album gives way to the later album that carries its songs (Act's own demo "
            "album); a regular independent debut replaced by a major-label album with the same "
            "recordings stays the original album (Independent debut replaced later)."
        ),
        "Vanilla Ice: Hooked (1989), not To the Extreme (1990); Full Blown Rose's Demos 2004 "
        "counts as long as no later album carries its songs.",
    ),
    _Pair(
        "reissue_soundtrack_over_album_edition",
        "release",
        ("(db)", "(aj)"),
        lambda s: (
            s.album_choice_reissue_soundtrack_song == "soundtrack"
            and s.album_choice_va_original_album_edition == "album_edition"
        ),
        lambda _s: "(db)",
        "narrow (Soundtrack song added on a reissue) > general (Album edition after a soundtrack)",
        lambda _s: (
            "An album edition that added a soundtrack song on a reissue a year or more after the "
            "album's first edition leaves the song on the soundtrack (Soundtrack song added on a "
            "reissue), unless the act's own single of the song came out three months or more "
            "after the soundtrack and promoted the reissued album (Album edition after a "
            "soundtrack)."
        ),
        'Boyz II Men "End of the Road": Boomerang; Steve Holy "Good Morning Beautiful": Blue '
        "Moon (its single six months after Angel Eyes).",
    ),
    _Pair(
        "remaster_outtake_refines_edition_only",
        "date",
        ("(dc)", "(p)"),
        lambda s: (
            s.album_choice_remaster_outtake_date == "original_album_date"
            and s.album_choice_edition_only_release == "edition"
        ),
        lambda _s: "(dc)",
        "release dates: an outtake's original album date (Outtake on a remaster) > the "
        "edition's (Song only on an edition)",
        lambda _s: (
            "A song only on an edition takes that edition (Song only on an edition); an outtake "
            "first released on an album's remaster takes it with the original album's date "
            "(Outtake on a remaster)."
        ),
        'Robin Trower "Day of the Eagle (outtake 2)": Bridge of Sighs, 1974, not 2007.',
    ),
    _Pair(
        "regional_twins_beside_regional_title",
        "title",
        ("(dd)", "(ad)"),
        lambda s: (
            s.approved_regional_twins != "keep_written"
            and s.album_choice_regional_title == "keep_written"
        ),
        lambda _s: "(dd)",
        "regional twins: approved twins (Approved regional twins) > another region's written "
        "title (Another region's title)",
        lambda s: (
            "Research keeps another region's written title (Another region's title); approved "
            "regional twins whose editions differ are both kept, the same edition under two "
            "titles follows the original edition (Approved regional twins)."
            if s.approved_regional_twins == "differing_editions_kept"
            else (
                "If approved regional twins follow the original edition, the original "
                "edition takes precedence over the written title from Another region's "
                "title."
            )
        ),
        "Focus: Moving Waves and Focus II, the same tracklist, follow Moving Waves; Soul II "
        "Soul's Club Classics Vol. One and Keep On Movin' (two release groups) are both kept.",
    ),
    _Pair(
        "printed_title_needs_release_title_source",
        "title",
        ("(de)", "Album title source"),
        lambda s: (
            s.album_title_original_edition == "printed_original_edition"
            and s.album_title_source == "release_group_title"
        ),
        lambda _s: "Album title source",
        (
            "Using the release group's title leaves Album title from the original edition "
            "with no choice to make."
        ),
        lambda _s: (
            "Album title from the original edition refines the release's own title. When "
            "the album title setting uses the release group's title, every title comes "
            "from the group."
        ),
        'Ministry: "Psalm 69" either way; T\'Pau: the group\'s "Bridge of Spies / T\'Pau".',
        kind="inert",
    ),
    _Pair(
        "best_known_title_beside_printed_title",
        "title",
        ("(ae)", "(de)"),
        lambda s: (
            s.album_choice_retitled_reissue == "best_known_title"
            and s.album_title_original_edition == "printed_original_edition"
        ),
        lambda _s: "(ae)",
        "best-known title (Retitled reissue) > printed title (Album title from the original "
        "edition)",
        lambda _s: (
            "A retitled reissue keeps the title most editions carry (Retitled reissue); a "
            "regional retitle of the same year that fewer editions carry follows the original "
            "country's edition (Album title from the original edition)."
        ),
        'T\'Pau: "Bridge of Spies" (the UK original and most editions), not the US "T\'Pau".',
    ),
    _Pair(
        "implausible_date_refines_source_order",
        "date",
        ("(df)", "(ak)"),
        lambda s: (
            s.album_choice_implausible_musicbrainz_date == "best_reasonable"
            and s.album_choice_date_source_order.split(",")[0].strip() == "musicbrainz"
        ),
        lambda _s: "(df)",
        "plausible date (MusicBrainz date that looks wrong) > source order (Release date sources)",
        lambda _s: (
            "MusicBrainz's date wins a disagreement (Release date sources) only when it looks "
            "right: a promotional or placeholder date, or a lone early edition another source "
            "contradicts, gives way to the best reasonable date (MusicBrainz date that looks "
            "wrong)."
        ),
        "Kelly Clarkson's Breakaway: 2004-11-30, not MusicBrainz's lone 2003 edition.",
    ),
    _Pair(
        "composer_month_single_over_unordered",
        "release",
        ("(dg)", "(al)"),
        lambda s: (
            s.album_choice_same_month_composer_soundtrack != "soundtrack"
            and s.album_choice_unordered_single_soundtrack == "soundtrack"
        ),
        lambda s: "(dg)",
        "narrow (Single in a composer soundtrack's month) > general (Single and soundtrack the "
        "day cannot order)",
        lambda s: (
            "A single and a soundtrack the day cannot order take the soundtrack (Single and "
            "soundtrack the day cannot order), except a soundtrack credited to its composer, "
            "which gives way to the single "
            + (
                "(Single in a composer soundtrack's month)."
                if s.album_choice_same_month_composer_soundtrack == "single"
                else "for Review under Single in a composer soundtrack's month."
            )
        ),
        'Blondie "Call Me" (February 1980): the single, not Giorgio Moroder\'s American Gigolo.',
    ),
    _Pair(
        "composer_month_single_needs_lead_single",
        "release",
        ("(dg)", "(d)"),
        lambda s: (
            s.album_choice_same_month_composer_soundtrack == "single"
            and s.album_choice_lead_single_before_soundtrack == "soundtrack"
        ),
        lambda _s: "(d)",
        "Lead single before its soundtrack > Single in a composer soundtrack's month, which "
        "counts the single first",
        lambda _s: (
            "Single in a composer soundtrack's month counts the single first like Lead "
            "single before its soundtrack. If that setting chooses the soundtrack, it "
            "takes precedence."
        ),
        (
            '"Call Me" goes to American Gigolo when Lead single before its soundtrack chooses '
            "the soundtrack."
        ),
        kind="inert",
    ),
)


# 0.7.96 part B: rules (cn)-(cu).
_CONTENT_PAIRS: Final[tuple[_Pair, ...]] = (
    _Pair(
        "personal_recording_over_grouping",
        "content_album",
        ("(ct)", "(co)"),
        lambda s: s.content_personal_recordings == "private_grouping",
        lambda _s: "(ct)",
        "privacy (Personal recordings) > grouping shape (Non-music grouping shape)",
        lambda _s: (
            "A personal recording goes to the private grouping Personal Recordings (genre "
            "Personal, no date) and is kept out of research, whatever source or clip count the "
            "grouping shape would give it."
        ),
        "A home voice recording (two copies, 'UNTITLED1' with unreadable tags) goes to "
        "Personal Recordings, not to a source's album.",
    ),
    _Pair(
        "unidentified_clip_on_shared_album",
        "content_album",
        ("(cr)", "(co)"),
        lambda s: (
            s.content_unidentified_artist != "hold" and s.content_grouping_shape != "shared_albums"
        ),
        lambda _s: "(cr)",
        "unidentified source (Unidentified sound bites) > grouping shape (Non-music grouping "
        "shape)",
        lambda s: (
            "An unidentified clip takes the artist "
            + ("[unknown]" if s.content_unidentified_artist == "unknown" else "Various Artists")
            + " on its class's shared album: it names no source, so however many such clips "
            "there are they never make an album of their own."
        ),
        "A dozen distinct unidentified sound bites stay on Sound Bites as '[unknown]', not an "
        "'[unknown] - Clips' album.",
    ),
    _Pair(
        "no_artist_release_takes_label",
        "content_credit",
        ("(cs)", "A7"),
        lambda s: s.content_no_artist_credit == "label_or_series",
        lambda _s: "(cs)",
        "readable credit ([no artist] sound-effects releases) > release credit (Album artist "
        "of a joint track credit)",
        lambda _s: (
            "A sound-effects release MusicBrainz credits to '[no artist]' takes its series, "
            "else its label, as artist and album artist instead of the release's own credit."
        ),
        "LaserLight Digital's Halloween Sound Effects (1999): artist and album artist "
        "'LaserLight Digital', not '[no artist]'.",
    ),
    _Pair(
        "show_credit_over_credited_name",
        "content_credit",
        ("(cu)", "(bd)"),
        lambda s: (
            s.content_clip_credit == "show_or_film"
            and s.album_choice_credited_name == "credited_name"
        ),
        lambda _s: "(cu)",
        "show or film (Film and TV clip credit) > credited name (Credited name or performer)",
        lambda _s: (
            "A film or TV clip is credited to the show or film; the credited name of Credited "
            "name or performer applies to music recordings, not to a clip's actor or character."
        ),
        "Caddyshack's 'Cinderella Story': artist 'Caddyshack', not 'Bill Murray'.",
    ),
    _Pair(
        "grouping_date_over_original_frames",
        "content_date",
        ("(cp)", "(cl)"),
        lambda s: (
            s.content_grouping_date != "keep_file_dates"
            and s.album_write_original_frames == "align"
        ),
        lambda _s: "(cp)",
        "grouping date (Non-music grouping date) > album write (Compilation frames on an album "
        "write)",
        lambda _s: (
            "A grouping album without a date clears the stale date, and the alignment of "
            "Compilation frames on an album write then clears the original-date frames too (there "
            "is no album date to align them to), so Plex does not split the grouping by a "
            "leftover year."
        ),
        "Test Tones carries no date: files that carried stray dates lose them, TDOR included.",
    ),
    _Pair(
        "shared_shape_has_no_source_year",
        "content_date",
        ("(cp)", "(co)"),
        lambda s: (
            s.content_grouping_shape == "shared_albums"
            and s.content_grouping_date == "source_first_year"
        ),
        lambda _s: "(co)",
        "Non-music grouping shape = shared_albums makes every grouping mixed, so Non-music "
        "grouping date gives no source year",
        lambda _s: (
            "With every clip on its class's shared album no grouping has a single source, so "
            "no grouping takes a source's first year."
        ),
        "The Simpsons' 26 clips share Comedy: no 1989.",
        kind="inert",
    ),
    _Pair(
        "content_rules_without_detection",
        "content_album",
        ("(co)", "(cn)"),
        lambda s: s.content_class_detection == "off",
        lambda _s: "(cn)",
        "Non-music content = off: the grouping rules apply only to rows a reviewer classifies",
        lambda _s: (
            "With non-music content detection off, the content check proposes no class. "
            "The grouping rules then apply only to files that already have a class."
        ),
        "A Comedy folder's clips are not proposed for groupings until a reviewer classifies them.",
        kind="inert",
    ),
)


# 0.7.97 part A: ruling (dh) and the write path's choices.
_V0797A_PAIRS: Final[tuple[_Pair, ...]] = (
    _Pair(
        "repeated_title_over_reviewer_title",
        "title",
        ("(dh)", "Reviewer values"),
        lambda s: (
            s.title_repeat_suffix == "numbered" and s.manual_value_convergence == "write_as_given"
        ),
        lambda _s: "(dh)",
        "repeated title (Repeated titles) > a reviewer's value as given (Reviewer values)",
        lambda _s: (
            "A reviewer's title repeated inside one album or show is numbered on its later "
            "copies (a number, not a respelling: every other value stays as given)."
        ),
        "Grateful Dead, Cornell 1977-05-08: both rows say 'Saint Stephen'; the later one is "
        "written 'Saint Stephen (2)'.",
    ),
    _Pair(
        "same_audio_name_is_a_duplicate",
        "copies",
        ("Filename collisions", "(dh)"),
        lambda s: (
            s.title_repeat_suffix == "numbered"
            and s.tranche_filename_collisions in ("report_duplicates", "attention_only")
        ),
        lambda _s: "Filename collisions",
        "same audio, a duplicate (Taken file names) > repeated title (Repeated titles)",
        lambda s: (
            "A file holding the standardized name with the same audio is a duplicate copy, "
            "never numbered: "
            + (
                "the receipt names a follow-up duplicates preview."
                if s.tranche_filename_collisions == "report_duplicates"
                else "the write keeps its name and asks for attention."
            )
        ),
        "Two rips of one 'Jam' in a show folder: the duplicates lane decides, not a '(2)'.",
    ),
    _Pair(
        "reviewer_value_over_album_spelling",
        "album_artist",
        ("Reviewer values", "Album spelling"),
        lambda s: (
            s.manual_value_convergence == "write_as_given"
            and s.approved_album_spelling == "library_majority"
        ),
        lambda _s: "Reviewer values",
        "reviewer value (Reviewer values) > album convergence (Album artist convergence: spelling)",
        lambda _s: (
            "A reviewer's own album artist is written as given; the album's other copies "
            "never respell it."
        ),
        "The Go-Go's approved on Beauty and the Beat stays 'The Go-Go's' though most copies say "
        "'Go-Go's'.",
    ),
    _Pair(
        "library_majority_over_owner_order",
        "artist_spelling",
        ("Album spelling", "Plex name", "(af)"),
        lambda s: s.album_artist_convergence_spelling == "library_majority",
        lambda _s: "Album spelling",
        "with the setting to use the library majority spelling",
        lambda s: (
            "The spelling most of the album's copies use replaces the album artist "
            + (
                "within one act"
                if s.album_artist_convergence_scope == "same_act"
                else "for any related name on an album of the same title"
            )
            + ", over the Plex name and the preferred spelling. Your own pick for an artist stays."
        ),
        "MC Hammer's 'Too Legit to Quit' with two 'hammer' copies is written 'hammer'.",
    ),
    _Pair(
        "stereo_rerecording_over_original_single",
        "release",
        ("Stereo re-recording", "Singles"),
        lambda s: s.stereo_rerecording_signal == "hold",
        lambda _s: "Stereo re-recording",
        "identity (Stereo re-recordings) > the singles policy (Single later on an album)",
        lambda s: (
            "A stereo copy of a song whose original release predates "
            f"{s.stereo_era_first_year} is held as a re-recording instead of written to the "
            "original mono single."
        ),
        "A stereo Four Aces re-recording is not written to the 1950s single.",
    ),
)


def _preferred(settings: UserSettings) -> tuple[tuple[str, str], ...]:
    try:
        return preferred_spellings(settings.artist_name_preferred_spellings)
    except ValueError:
        return ()


def _spelling_conflicts(settings: UserSettings) -> list[RuleConflict]:
    """Preferred-spelling configurations without a winner, and those (cg) yields to (the
    documents name the rules)."""

    pairs = _preferred(settings)
    found: list[RuleConflict] = []
    by_variant: dict[str, list[tuple[str, str]]] = {}
    for variant, preferred in pairs:
        by_variant.setdefault(spelling_key(variant) or variant.casefold(), []).append(
            (variant, preferred)
        )
    state = _state(settings, "(af)")
    for entries in by_variant.values():
        targets = {spelling_key(preferred) or preferred for _variant, preferred in entries}
        if len(entries) > 1 and len(targets) > 1:
            names = "; ".join(f"{variant} = {preferred}" for variant, preferred in entries)
            found.append(
                RuleConflict(
                    id="preferred_spelling_two_targets",
                    kind="unresolvable",
                    decision="settings",
                    rules=(state,),
                    winner=None,
                    precedence="none: one variant, two preferred spellings",
                    resolution=f"Name one preferred spelling for this act ({names}).",
                    example='"98 Degrees = 98°; 98 degrees = 98 Degrees" names two spellings.',
                    detail={"pairs": [list(entry) for entry in entries]},
                )
            )
    variants = {spelling_key(variant): (variant, preferred) for variant, preferred in pairs}
    for variant, preferred in pairs:
        target_key = spelling_key(preferred)
        if not target_key or target_key == spelling_key(variant):
            continue
        onward = variants.get(target_key)
        if onward is None:
            continue
        cycle = spelling_key(onward[1]) == spelling_key(variant)
        found.append(
            RuleConflict(
                id="preferred_spelling_cycle" if cycle else "preferred_spelling_chain",
                kind="unresolvable",
                decision="settings",
                rules=(state,),
                winner=None,
                precedence="none: a preferred spelling is itself a variant",
                resolution=(
                    f'"{variant} = {preferred}" and "{onward[0]} = {onward[1]}" '
                    + (
                        "send each spelling to the other."
                        if cycle
                        else f'leave "{variant}" between two spellings; write '
                        f'"{variant} = {onward[1]}".'
                    )
                ),
                example='"98 Degrees = 98°; 98° = 98 Degrees" is a cycle.',
                detail={"pairs": [[variant, preferred], list(onward)]},
            )
        )
    if settings.artist_name_release_billing == "release_credit":
        for variant, preferred in pairs:
            if is_billing_form(variant, preferred, credited_as=True) or is_billing_form(
                preferred, variant, credited_as=True
            ):
                shorter = variant if len(variant) < len(preferred) else preferred
                found.append(
                    RuleConflict(
                        id="preferred_spelling_over_release_billing",
                        kind="precedence",
                        decision="artist_spelling",
                        rules=(state, _state(settings, "(cg)")),
                        winner="(af)",
                        precedence=(
                            "preferred spelling (Band's preferred spellings) > release billing "
                            "(Act billed shorter than Plex)"
                        ),
                        resolution=(
                            f'The preferred spelling "{variant} = {preferred}" names a billing '
                            f'form of the act; "{preferred}" is written even where a release '
                            f'credits "{shorter}".'
                        ),
                        example='"Nilsson = Harry Nilsson" writes Harry Nilsson for Nilsson '
                        "Schmilsson too.",
                        detail={"pair": [variant, preferred]},
                    )
                )
    # Deduplicate a cycle found from both ends.
    unique: dict[tuple[str, str], RuleConflict] = {}
    for conflict in found:
        key = (conflict.id, repr(sorted(map(str, conflict.detail.get("pairs", [])))))
        unique.setdefault(key, conflict)
    return list(unique.values())


# 0.8.37 (part RP): the field write policies against the rules that would change the field.
_KEEPING_POLICIES: Final = frozenset({"fill_if_empty", "strong_evidence_only", "never_change"})


def _policy_label(value: str) -> str:
    from beatneat.domain.field_policies import POLICY_LABELS

    return POLICY_LABELS.get(value, value)


_FIELD_POLICY_PAIRS: Final[tuple[_Pair, ...]] = (
    _Pair(
        "field_policy_date_holds_album_change",
        "write",
        ("Field policy: Date", "(cl)"),
        lambda s: s.field_policy_date in _KEEPING_POLICIES,
        lambda _s: "Field policy: Date",
        "field policies (Field policy: Date) > album write (Compilation frames on an album write)",
        lambda s: (
            f"Your field policy keeps the date ({_policy_label(s.field_policy_date)}): a proposal "
            "that moves a track to another album is held for Review instead of being written "
            "with the old album's date, and no original-date frames are aligned. Keep the album "
            "by hand (Keep current) to write the other fields."
        ),
        'Chicago "If You Leave Me Now" proposed from a hits collection to Chicago X (1976) while '
        "Date is Never change: the track is held; with Keep current on the album its title and "
        "artist are written.",
    ),
    _Pair(
        "field_policy_album_keeps_its_date",
        "write",
        ("Field policy: Album", "Field policy: Date"),
        lambda s: s.field_policy_album in _KEEPING_POLICIES,
        lambda _s: "Field policy: Album",
        "field policies (Field policy: Album) > the date's own policy",
        lambda s: (
            f"Your field policy keeps the album ({_policy_label(s.field_policy_album)}): when it "
            "keeps the file's album against a proposed one, the proposed date (that album's) is "
            "kept with it, whatever the date's own policy says."
        ),
        "Album is Never change: a 1975 single that research moves to its 1976 album keeps both "
        "its album and its 1975 date.",
    ),
    _Pair(
        "field_policy_genre_over_junk_genres",
        "genre",
        ("Field policy: Genre", "Junk genres"),
        lambda s: s.field_policy_genre in {"never_change", "strong_evidence_only"},
        lambda _s: "Field policy: Genre",
        "field policy (Field policy: Genre) > the junk-genre rule (Junk genres)",
        lambda s: (
            f"Your field policy keeps the genre ({_policy_label(s.field_policy_genre)}): a "
            f"junk genre it keeps stays on the file and the genre repair leaves the file "
            f"out. With Fill only if empty a junk genre counts as no genre and is "
            f"replaced."
        ),
        'A file tagged "BadMusic" keeps it under Never change; under Fill only if empty its '
        'MusicBrainz genre "Rock" is written.',
    ),
    _Pair(
        "field_policy_artist_over_spelling_rules",
        "artist_spelling",
        ("Field policy: Artist", "Plex name"),
        lambda s: s.field_policy_artist in {"never_change", "fill_if_empty"},
        lambda _s: "Field policy: Artist",
        "field policy (Field policy: Artist) > recorded authority (Artist name spelling)",
        lambda s: (
            f"Your field policy keeps each file's artist ({_policy_label(s.field_policy_artist)}): "
            f"the Plex spelling and the artist-name unification do not rewrite it; those "
            f"files are left out of the unification."
        ),
        '"Bachman Turner Overdrive" stays as tagged under Never change, although the Plex name '
        'is "Bachman-Turner Overdrive" (with an en dash).',
    ),
)


def detect(settings: UserSettings) -> list[RuleConflict]:
    """Every conflict the settings allow (see the module): precedence, inert, unresolvable."""

    conflicts: list[RuleConflict] = []
    for pair in (
        *_PAIRS,
        *_NINTH_SET_PAIRS,
        *_CONTENT_PAIRS,
        *_V0797A_PAIRS,
        *_FIELD_POLICY_PAIRS,
    ):
        if not pair.active(settings):
            continue
        conflicts.append(
            RuleConflict(
                id=pair.id,
                kind=pair.kind,
                decision=pair.decision,
                rules=tuple(_state(settings, ruling) for ruling in pair.rulings),
                winner=pair.winner(settings),
                precedence=pair.precedence,
                resolution=pair.resolution(settings),
                example=pair.example,
            )
        )
    conflicts.extend(_spelling_conflicts(settings))
    return conflicts


def unresolvable(conflicts: Iterable[RuleConflict]) -> list[RuleConflict]:
    return [conflict for conflict in conflicts if conflict.kind == "unresolvable"]


@dataclass(frozen=True, slots=True)
class UpdateCheck:
    """What a settings change does to the rules' conflicts."""

    refused: tuple[RuleConflict, ...]
    introduced: tuple[RuleConflict, ...]
    policy: str

    def document(self) -> dict[str, Any]:
        return {
            "policy": self.policy,
            "refused": [conflict.document() for conflict in self.refused],
            "introduced": [conflict.document() for conflict in self.introduced],
        }

    def refusal_message(self) -> str:
        reasons = " ".join(conflict.resolution for conflict in self.refused)
        return (
            f"The Rule conflicts setting refuses changes that leave rules without a "
            f"winner. {reasons}"
        )


def _key(conflict: RuleConflict) -> tuple[str, str]:
    return conflict.id, repr(conflict.detail)


def check_update(previous: UserSettings, updated: UserSettings) -> UpdateCheck:
    """The conflicts a change introduces; the unresolvable ones it introduces are refused under
    ``refuse_unresolvable`` (one already stored before the change is not held against it)."""

    before = {_key(conflict) for conflict in detect(previous)}
    after = detect(updated)
    introduced = tuple(conflict for conflict in after if _key(conflict) not in before)
    refused = (
        tuple(conflict for conflict in introduced if conflict.kind == "unresolvable")
        if updated.rule_conflict_updates == "refuse_unresolvable"
        else ()
    )
    return UpdateCheck(refused=refused, introduced=introduced, policy=updated.rule_conflict_updates)


def conflict_report(settings: UserSettings) -> dict[str, Any]:
    """``settings.conflicts``: the precedence, every conflict and the counts (read-only)."""

    conflicts = detect(settings)
    counts = {
        kind: sum(1 for conflict in conflicts if conflict.kind == kind)
        for kind in ("precedence", "inert", "unresolvable")
    }
    return {
        "precedence": {
            decision: [tier.document() for tier in tiers] for decision, tiers in PRECEDENCE.items()
        },
        "conflicts": [conflict.document() for conflict in conflicts],
        "counts": counts,
        "unresolvable": counts["unresolvable"] > 0,
        "update_policy": settings.rule_conflict_updates,
        "decision_evidence": settings.rule_conflict_evidence,
        "rules_checked": len(RULES),
        "summary": summary_text(conflicts),
    }


def summary_text(conflicts: Iterable[RuleConflict]) -> str:
    """One line for Settings: how many conflicts and of which kind."""

    items = list(conflicts)
    bad = [conflict for conflict in items if conflict.kind == "unresolvable"]
    inert = [conflict for conflict in items if conflict.kind == "inert"]
    decided = [conflict for conflict in items if conflict.kind == "precedence"]
    if bad:
        return f"{len(bad)} rule conflict(s) without a winner: " + " ".join(
            conflict.resolution for conflict in bad
        )
    parts = [f"{len(decided)} rule pair(s) can disagree on a track; the precedence decides each"]
    if inert:
        parts.append(
            f"{len(inert)} setting(s) have no effect under the others ("
            + "; ".join(" / ".join(rule.name for rule in item.rules) for item in inert)
            + ")"
        )
    return "; ".join(parts) + "."


def rule_conflict_evidence(
    *,
    rules: Iterable[str],
    winner: str,
    summary: str,
    retrieved_at: datetime,
    source_url: str | None = None,
) -> EvidenceItem:
    """The ``rule_conflict`` evidence of a decision two rules disagreed on (weight 0: it changes
    no score; Review lists it with the proposal's other evidence). ``rules`` and ``winner`` are
    internal identifiers; the summary names the rules ("Rules Song only on a foreign edition,
    Longer take and Ruled edition with another recording disagreed; Ruled edition with another
    recording won by precedence: ..."). Evidence written before 0.8.36 named them by code
    (``ui/rule_names.plain_rule_text`` reads both)."""

    return EvidenceItem(
        source=RULE_CONFLICT_SOURCE,
        kind=RULE_CONFLICT_KIND,
        supports=True,
        weight=0.0,
        summary=(
            f"Rules {joined_names(rules)} disagreed; {rule_name(winner)} won by precedence: "
            f"{summary}"
        )[:500],
        source_url=source_url,
        retrieved_at=retrieved_at,
    )


def rule_conflict_document(*, rules: Iterable[str], winner: str, summary: str) -> dict[str, Any]:
    """The same record for an audit item (the spelling audits, the Plex check): the rules and
    the winner by name."""

    return {
        "kind": RULE_CONFLICT_KIND,
        "rules": [rule_name(rule) for rule in rules],
        "winner": rule_name(winner),
        "summary": summary,
    }


__all__ = [
    "PRECEDENCE",
    "RULES",
    "RULE_CONFLICT_KIND",
    "RULE_CONFLICT_MARKER",
    "RULE_CONFLICT_SOURCE",
    "RULE_NAMES",
    "PrecedenceTier",
    "Rule",
    "RuleConflict",
    "RuleState",
    "UpdateCheck",
    "check_update",
    "conflict_report",
    "detect",
    "rule_conflict_document",
    "rule_conflict_evidence",
    "rule_name",
    "summary_text",
    "unresolvable",
]
