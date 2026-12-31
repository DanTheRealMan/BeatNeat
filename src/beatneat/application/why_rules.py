"""One registry of the rules behind a Review proposal's "why" (0.8.x, part W).

The engine explains a proposal in one sentence (``identification_candidates.query_summary``)
assembled from fixed fragments: the rule markers of ``application/release_policy.py`` and its
neighbours ("identity from the edit's own recording v1"), the capability stamps ("album-choice
policy v1"), the Review sentences ("Human review remains required.") and a few phrases of the
providers' own sentences. Each fragment is listed here once, with:

* ``id``: a stable identifier for programs (API, MCP, CLI, tests); never shown to a person;
* ``name``: its plain name, the words Review shows ("Decided by …", a check, a rule chip);
* ``group``: where it belongs (identifying the song, choosing the album, dates, names and credits,
  track position, sources, engine);
* ``role``: what it does to the proposal:
  - ``decides``: it decided a value (``field``), with the sources it kept and overruled
    (``precedence``);
  - ``check``: a check the value passed;
  - ``flag``: a finding that sends the proposal to a person ("Check before approving");
  - ``policy``: a rule that ran but changed nothing (a capability stamp: "Rules checked");
  - ``engine``: the engine's own version stamp;
* ``review``: the plain reason shown under "Check before approving" when the rule asks a person
  to decide (any role may carry one), and ``listen`` when the reason is "listen first";
* ``sources``: the verdicts the rule implies for its sources ("the file name disagrees").

The texts come from the constants themselves, so a reworded marker cannot drift away from its
entry; ``tests/unit/application/test_v08xw_why_rules.py`` fails when a marker the code can put in a
sentence has no entry. Historical fragments that older engines wrote and the current code no
longer produces ("catalog-chronology policy v1") are listed too, so older proposals read well.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from beatneat.application import release_policy as rp
from beatneat.application.approval_divergence import (
    REOPEN_COMPILATION_MARKER,
    REOPEN_COMPILATION_REASON,
    REOPEN_KEPT_ALBUM_MARKER,
    REOPEN_KEPT_ALBUM_REASON,
)
from beatneat.application.credit_model import (
    CLASSICAL_CREDIT_MARKER,
    COMPOSER_AS_PERFORMER_MARKER,
    COMPOSER_CREDIT_MARKER,
)
from beatneat.application.discogs_proof import (
    DISCOGS_ALBUM_PROOF_MARKER,
    DISCOGS_COMPLETE_PROOF_MARKER,
    DISCOGS_CORROBORATION_MARKER,
    DISCOGS_LATER_ALBUM_UNVERIFIED_MARKER,
    DISCOGS_PROOF_REVIEW_MARKER,
    DISCOGS_SAME_YEAR_SINGLES_MARKER,
    DISCOGS_SINGLE_PROOF_MARKER,
)
from beatneat.application.rule_conflicts import RULE_CONFLICT_MARKER
from beatneat.domain.embedded_identity import EMBEDDED_IDENTITY_CONFLICT_MARKER
from beatneat.domain.musicbrainz_recheck import RECHECK_MARKER, RECHECK_REASON
from beatneat.domain.why import WhyRuleRef

RuleRole = Literal["decides", "check", "flag", "policy", "engine"]

# Bumped when an entry's meaning (not only its wording) changes; recorded in every document.
WHY_RULES_VERSION: Final = 1
# ``application/written_twin.py`` (WRITTEN_TWIN_MARKER); spelled out here because that module
# reaches the database layer (the test checks the two agree).
WRITTEN_TWIN_TEXT: Final = "written-twin v1"
# ``application/fingerprint_edit_album.py`` (FINGERPRINT_EDIT_MARKER, 0.8.24), spelled from the
# same parts for the same reason (that module reaches the database layer through research).
FINGERPRINT_EDIT_TEXT: Final = (
    f"fingerprint-confirmed edit on its parent album v1 ({rp.FINGERPRINT_LEAD_SOURCE})"
)
# The Review sentences.
REVIEW_REMAINS_SENTENCE: Final = "Human review remains required."
REVIEW_MANDATORY_SENTENCE: Final = "Human Review is mandatory; nothing is auto-applied."


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """One fragment of the engine's sentence and what it means (see the module docstring)."""

    id: str
    name: str
    group: str
    role: RuleRole
    texts: tuple[str, ...]
    field: str | None = None
    review: str | None = None
    listen: bool = False
    precedence: tuple[tuple[str, bool], ...] = ()
    sources: tuple[tuple[str, str], ...] = ()
    # Among the rules that decide one field, the lowest rank is "Decided by"; the others show
    # as checks of that value.
    rank: int = 50

    @property
    def ref(self) -> WhyRuleRef:
        return WhyRuleRef(id=self.id, name=self.name, group=self.group)


_FIELD_GROUPS: Final[Mapping[str, str]] = {
    "song": "identity",
    "album": "album",
    "date": "date",
    "names": "names",
    "track": "track",
    "genre": "album",
    "source": "sources",
}


def _spec(
    role: RuleRole,
    field: str | None,
    rule_id: str,
    text: str | Iterable[str],
    name: str,
    *,
    group: str | None = None,
    review: str | None = None,
    listen: bool = False,
    precedence: tuple[tuple[str, bool], ...] = (),
    sources: tuple[tuple[str, str], ...] = (),
    rank: int = 50,
) -> RuleSpec:
    texts = (text,) if isinstance(text, str) else tuple(text)
    return RuleSpec(
        id=rule_id,
        name=name,
        group=group or _FIELD_GROUPS.get(field or "", "album"),
        role=role,
        texts=texts,
        field=field,
        review=review,
        listen=listen,
        precedence=precedence,
        sources=sources,
        rank=rank,
    )


def _decides(
    field: str, rule_id: str, text: str | Iterable[str], name: str, **kw: object
) -> RuleSpec:
    return _spec("decides", field, rule_id, text, name, **kw)  # type: ignore[arg-type]


def _check(
    field: str, rule_id: str, text: str | Iterable[str], name: str, **kw: object
) -> RuleSpec:
    return _spec("check", field, rule_id, text, name, **kw)  # type: ignore[arg-type]


def _flag(
    field: str | None, rule_id: str, text: str | Iterable[str], name: str, review: str, **kw: object
) -> RuleSpec:
    return _spec("flag", field, rule_id, text, name, review=review, **kw)  # type: ignore[arg-type]


def _policy(group: str, rule_id: str, text: str | Iterable[str], name: str) -> RuleSpec:
    return _spec("policy", None, rule_id, text, name, group=group)


K: Final = True
X: Final = False

RULES: Final[tuple[RuleSpec, ...]] = (
    # -- the engine ---------------------------------------------------------------------------
    _spec(
        "engine",
        None,
        "engine.original_album_verification",
        rp.ORIGINAL_ALBUM_VERIFICATION_MARKER,
        "Original-album verification",
        group="engine",
    ),
    # -- rules that ran but changed nothing (capability stamps) -------------------------------
    _policy(
        "album",
        "policy.album_before_single",
        rp.ALBUM_BEFORE_SINGLE_POLICY_MARKER,
        "Album before single",
    ),
    _policy(
        "album",
        "policy.standard_edition_bonus",
        rp.STANDARD_EDITION_BONUS_POLICY_MARKER,
        "Standard edition preferred",
    ),
    _policy(
        "album", "policy.hits_collection", rp.HITS_COLLECTION_POLICY_MARKER, "Hits collections"
    ),
    _policy("album", "policy.same_year_album", rp.SAME_YEAR_ALBUM_POLICY_MARKER, "Same-year album"),
    _policy(
        "album",
        "policy.official_first_release",
        rp.OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
        "Official first release",
    ),
    _policy(
        "album",
        "policy.tagged_live_album",
        rp.TAGGED_LIVE_ALBUM_POLICY_MARKER,
        "Tagged live albums",
    ),
    _policy("album", "policy.album_choice", rp.ALBUM_CHOICE_POLICY_MARKER, "Album choice"),
    _policy(
        "date", "policy.precision_guards", rp.PRECISION_GUARDS_POLICY_MARKER, "Precision guards"
    ),
    _policy(
        "date",
        "policy.earlier_album_guards",
        rp.EARLIER_ALBUM_GUARDS_POLICY_MARKER,
        "Earlier-album guards",
    ),
    _policy(
        "date",
        "policy.later_album_guards",
        rp.LATER_ALBUM_GUARDS_POLICY_MARKER,
        "Later-album guards",
    ),
    _policy(
        "sources",
        "policy.corroborating_catalog",
        rp.CORROBORATING_CATALOG_POLICY_MARKER,
        "Corroborating catalogs",
    ),
    _policy(
        "sources",
        "policy.performer_priority",
        rp.PERFORMER_PRIORITY_POLICY_MARKER,
        "Performer priority",
    ),
    _policy(
        "sources", "policy.catalog_chronology", "catalog-chronology policy v1", "Catalog chronology"
    ),
    _policy("engine", "policy.release_rules", rp.RELEASE_RULES_POLICY_MARKER, "Release rules"),
    _policy(
        "engine", "policy.accuracy_engine", rp.ACCURACY_ENGINE_POLICY_MARKER, "Accuracy engine"
    ),
    # -- identifying the song -----------------------------------------------------------------
    _decides(
        "song",
        "identity.fingerprint_over_file_name",
        rp.FINGERPRINT_IDENTITY_MARKER,
        "The fingerprint and the tags win over a file name that disagrees",
        precedence=(("Fingerprint", K), ("Tags", K), ("File name", X)),
        sources=(("fingerprint", "agrees"), ("tags", "agrees"), ("file_name", "disagrees")),
        review="The file name says {file_name}, which disagrees with the fingerprint and the tags.",
        rank=10,
    ),
    _decides(
        "song",
        "identity.length_and_fingerprint",
        rp.LENGTH_FINGERPRINT_IDENTITY_MARKER,
        "The file's length and fingerprint win over its tags, folder and file name",
        precedence=(
            ("Length", K),
            ("Fingerprint", K),
            ("Tags", X),
            ("Folder", X),
            ("File name", X),
        ),
        sources=(("fingerprint", "agrees"), ("length", "agrees")),
        rank=5,
    ),
    _decides(
        "song",
        "identity.machine_renamed_file_name",
        rp.MACHINE_RENAMED_FILE_NAME_MARKER,
        "A file name copied from another song's fingerprint match loses to the tags and folder",
        precedence=(("Tags", K), ("Folder", K), ("File name", X)),
        sources=(("tags", "agrees"), ("folder", "agrees"), ("file_name", "disagrees")),
        review="The file name names another song; the tags and the folder decided.",
        rank=10,
    ),
    _check(
        "song",
        "identity.edit_recording",
        rp.EDIT_IDENTITY_MARKER,
        "Matched the edit's own recording",
    ),
    _decides(
        "song",
        "identity.length_chose_act",
        rp.NAME_TAG_LENGTH_EVIDENCE_MARKER,
        "The file's length chose between the acts its name and tags give",
        sources=(("length", "agrees"),),
        rank=20,
    ),
    _decides(
        "song",
        "identity.approved_copy_fingerprint",
        rp.LIBRARY_FINGERPRINT_IDENTITY_MARKER,
        "Same fingerprint as a copy you approved",
        precedence=(("Your approved copy", K),),
        sources=(("approved_copy", "leads"),),
        rank=15,
    ),
    _decides(
        "song",
        "identity.approved_copy_settled",
        rp.LIBRARY_COPY_SETTLED_MARKER,
        "Identity and album settled by a copy you approved with the same fingerprint",
        sources=(("approved_copy", "leads"),),
        rank=15,
    ),
    _decides(
        "song",
        "identity.tag_year_original",
        rp.TAG_YEAR_ORIGINAL_FIRST_MARKER,
        "The original the file's tag year or chart folder dates wins over a re-recording",
        precedence=(("Original", K), ("Re-recording", X)),
        rank=30,
    ),
    _flag(
        "song",
        "identity.fingerprint_conflict",
        rp.IDENTITY_CONFLICT_FINGERPRINT_MARKER,
        "A fingerprint that names another act is held for a listen",
        "The fingerprint's best match is another act's recording, not the one the tags name.",
        listen=True,
        precedence=(("Tags", K), ("Fingerprint", X)),
        sources=(("fingerprint", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.fingerprint_risk",
        rp.IDENTITY_RISK_FINGERPRINT_MARKER,
        "A fingerprint far from every copy of the song is held for a listen",
        "The fingerprint's match has no MusicBrainz recording and is far from every copy of the "
        "song in your library.",
        listen=True,
        sources=(("fingerprint", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.unfingerprintable",
        rp.UNFINGERPRINTABLE_MARKER,
        "A file without a fingerprint is researched from its tags alone",
        "The file could not be fingerprinted, so it was researched from its tags alone.",
        sources=(("fingerprint", "none"),),
    ),
    _flag(
        "song",
        "identity.fingerprint_disagrees",
        rp.FINGERPRINT_DISAGREES_MARKER,
        "The proposal must be a recording the fingerprint names",
        "The proposed recording is not one the fingerprint names.",
        sources=(("fingerprint", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.other_version",
        rp.OTHER_VERSION_MARKER,
        "The proposal must be the file's own version of the song",
        "The proposal is another version of the song than the file's own recording.",
    ),
    _flag(
        "song",
        "identity.other_act_recording",
        rp.OTHER_ACT_RECORDING_MARKER,
        "Check the artist and title",
        "The artist or title may differ. The fingerprint did not confirm this recording.",
    ),
    _flag(
        "song",
        "identity.other_song_recording",
        rp.OTHER_SONG_RECORDING_MARKER,
        "Check the song title",
        "The title differs. The fingerprint did not confirm this recording.",
    ),
    _flag(
        "song",
        "identity.later_remake",
        rp.LATER_REMAKE_MARKER,
        "A much later remake is not the original",
        "The proposal looks like a much later remake of the song.",
    ),
    _flag(
        "song",
        "identity.live_source",
        rp.LIVE_SOURCE_MARKER,
        "A live file is not given a studio release",
        "The file comes from a live album, but the proposal is a studio release.",
    ),
    _flag(
        "song",
        "identity.remix_source",
        rp.REMIX_SOURCE_MARKER,
        "A longer remix is not given a shorter recording's release",
        "The file comes from a remix album and runs longer than the proposed recording.",
    ),
    _flag(
        "song",
        "identity.name_tag_acts",
        rp.NAME_TAG_ARTIST_REVIEW_MARKER,
        "When the file name and the tags name different acts, you decide",
        "The file name and the tags name different acts.",
        sources=(("file_name", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.instrumental_file_name",
        rp.INSTRUMENTAL_FILE_NAME_MARKER,
        "An instrumental or a cappella file name is held for a listen",
        "The file name says instrumental or a cappella, but the tags name the vocal song.",
        listen=True,
        sources=(("file_name", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.duration_mismatch",
        rp.DURATION_MISMATCH_MARKER,
        "Audio much longer than its header is held for a listen",
        "The audio runs far longer than the file's header says; it may be damaged or several "
        "recordings joined.",
        listen=True,
        sources=(("length", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.stereo_rerecording",
        rp.STEREO_RERECORDING_HOLD_MARKER,
        "A stereo copy of a song first released before stereo is a re-recording",
        "This is a stereo copy of a song first released before stereo, so it is probably a "
        "re-recording.",
        sources=(("audio", "disagrees"),),
    ),
    _check(
        "song",
        "identity.stereo_rerecording_noted",
        rp.STEREO_RERECORDING_NOTE_MARKER,
        "Noted: a stereo copy of a song first released before stereo is likely a re-recording",
    ),
    _flag(
        "song",
        "identity.tagger_names_conflict",
        EMBEDDED_IDENTITY_CONFLICT_MARKER,
        "Names a tagger embedded must agree with the file and folder names",
        "The names embedded by a tagging program differ from the file and folder names.",
        sources=(("tagger_names", "disagrees"),),
    ),
    _flag(
        "song",
        "identity.near_match_mix_review",
        rp.NEAR_MATCH_MIX_REVIEW_MARKER,
        "A soundtrack mix close to the album version waits for you",
        "This mix is close to the album version; choose the album or the mix's own release.",
    ),
    _flag(
        "song",
        "identity.soundtrack_rerecording_undecided",
        rp.SOUNDTRACK_RERECORDING_UNDECIDED_MARKER,
        "A soundtrack original and its re-recording the fingerprint cannot tell apart wait for you",
        "The fingerprint and the length cannot tell the soundtrack original from its acoustic or "
        "live re-recording.",
    ),
    _flag(
        "song",
        "identity.classical_va_copy",
        rp.CLASSICAL_VA_COPY_HOLD_MARKER,
        "A classical excerpt kept only by a copy on a Various Artists set waits for its recording",
        "This classical excerpt stays on its album only because a copy you approved sits on a "
        "Various Artists set; it waits until its original recording is matched.",
    ),
    # -- choosing the album -------------------------------------------------------------------
    # 0.8.24 (album_choice_fingerprint_edit): AcoustID names the file's edit, two catalogs agree
    # on the album and the edit explains the length, so the edit takes the song's parent album.
    _decides(
        "album",
        "album.fingerprint_edit_parent",
        FINGERPRINT_EDIT_TEXT,
        "An edit the fingerprint confirms takes the song's parent album when two catalogs agree",
        precedence=(("Parent album", K), ("The edit's own length", X)),
        sources=(("fingerprint", "agrees"), ("length", "compared")),
        rank=12,
    ),
    _decides(
        "album",
        "album.approved_twins_lead",
        rp.TWIN_DECISION_LEAD_MARKER,
        "Copies you already approved lead: the first artist album wins, and a compilation never "
        "decides",
        precedence=(("First artist album", K), ("Compilations", X)),
        sources=(("approved_copy", "leads"),),
        rank=10,
    ),
    _flag(
        "album",
        "album.approved_twins_offered",
        rp.TWIN_DECISION_OFFERED_MARKER,
        "Copies you approved are offered beside research's own choice",
        "Copies you approved chose another release than research; both are offered.",
        sources=(("approved_copy", "leads"),),
    ),
    _flag(
        "album",
        "album.approved_twins_conflict",
        rp.TWIN_CONFLICT_MARKER,
        "When copies you approved disagree, you decide",
        "Copies you approved with the same fingerprint disagree, or one sits on a compilation.",
        sources=(("approved_copy", "disagrees"),),
    ),
    _flag(
        "album",
        "album.approved_copies_disagree",
        rp.LIBRARY_COPIES_DISAGREE_MARKER,
        "When copies you approved name different songs or albums, you decide",
        "Copies you approved with the file's fingerprint name different songs or albums.",
        sources=(("approved_copy", "disagrees"),),
    ),
    _flag(
        "album",
        "album.approved_copy_uncorroborated",
        rp.LIBRARY_COPY_UNCORROBORATED_MARKER,
        "A copy you approved is proposed as written when research found nothing",
        "Research found nothing to confirm these values; they are the values written to a copy "
        "you approved.",
        sources=(("approved_copy", "leads"),),
    ),
    _flag(
        "album",
        "album.va_copy_not_evidence",
        rp.VA_LIBRARY_COPY_NOT_EVIDENCE_MARKER,
        "A copy on a Various Artists compilation proves no original",
        "A copy you approved sits on a Various Artists compilation, which proves no original; "
        "that copy needs another look.",
        sources=(("approved_copy", "disagrees"),),
    ),
    _check(
        "album",
        "album.earliest_qualifying_release",
        (rp.EARLIEST_QUALIFYING_RELEASE_MARKER, rp.EARLIEST_QUALIFYING_RELEASE_NOTE),
        "Earliest release among the song's recordings",
    ),
    _check(
        "album",
        "album.exact_catalog_track",
        rp.EXACT_CATALOG_TRACK_MARKER,
        "The track is on the original-era album",
        sources=(("catalog", "agrees"),),
    ),
    _check(
        "album",
        "album.exact_catalog_version",
        rp.EXACT_CATALOG_VERSION_MARKER,
        "Same version as on that album",
        sources=(("catalog", "agrees"),),
    ),
    _check(
        "album",
        "album.original_tracklist",
        rp.ORIGINAL_TRACKLIST_PROVEN_MARKER,
        "The original album's tracklist lists the song",
    ),
    _check(
        "album",
        "album.catalog_proof",
        rp.LATE_EDITION_CATALOG_PROOF_MARKER,
        "A catalog places the song on the original album",
        sources=(("catalog", "agrees"),),
    ),
    _decides(
        "album",
        "album.catalogs_only",
        rp.CATALOG_ONLY_MARKER,
        "With no MusicBrainz recording, the original album comes from the catalogs",
        sources=(("musicbrainz", "none"), ("catalog", "agrees")),
        rank=20,
    ),
    _check(
        "album",
        "album.discogs_tracklist",
        rp.DISCOGS_TRACKLIST_CORROBORATION_MARKER,
        "The Discogs master lists the song, and its length is within 3 seconds of the file",
        sources=(("discogs", "agrees"),),
    ),
    _decides(
        "album",
        "album.real_release_leads",
        rp.REAL_RELEASE_LEAD_MARKER,
        "A MusicBrainz release of a catalog-only album leads",
        rank=30,
    ),
    _decides(
        "album",
        "album.va_original",
        rp.VA_ORIGINAL_MARKER,
        "With no artist album, the soundtrack or compilation that first released the song is "
        "its album",
        rank=30,
    ),
    _decides(
        "album",
        "album.va_original_kept",
        rp.VA_ORIGINAL_KEPT_MARKER,
        "The original soundtrack or compilation is kept over a later artist album",
        precedence=(("Original soundtrack", K), ("Later artist album", X)),
        rank=25,
    ),
    _check(
        "album",
        "album.soundtrack_debut",
        rp.SOUNDTRACK_DEBUT_MARKER,
        "The song debuted on a soundtrack; its first artist album is still the album",
    ),
    _decides(
        "album",
        "album.original_single",
        rp.ORIGINAL_SINGLE_MARKER,
        "With no album carrying the song, its single is the album",
        rank=30,
    ),
    _check(
        "album",
        "album.single_later_album",
        rp.SINGLE_LATER_ALBUM_MARKER,
        "The single was later collected on its original album",
    ),
    _flag(
        "album",
        "album.single_much_later_album",
        rp.SINGLE_MUCH_LATER_ALBUM_MARKER,
        "A single collected on a much later album needs proof",
        "The single was collected on an album more than five years later.",
    ),
    _decides(
        "album",
        "album.single_kept_over_later_album",
        rp.SINGLE_KEPT_OVER_LATER_ALBUM_MARKER,
        "The single stays the album when the act's album came much later",
        precedence=(("Single", K), ("Much later album", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.album_before_single",
        rp.ALBUM_BEFORE_SINGLE_FIRST_MARKER,
        "An album released before the single is the song's first release",
        precedence=(("Album", K), ("Single", X)),
        rank=25,
    ),
    _flag(
        "album",
        "album.album_before_single_review",
        rp.ALBUM_BEFORE_SINGLE_REVIEW_MARKER,
        "When the album came before the single, you decide",
        "The act's album came out before its single; choose which counts.",
    ),
    _flag(
        "album",
        "album.album_predates_single",
        rp.ALBUM_PREDATES_SINGLE_MARKER,
        "An album dated years before the song's own single is not its original",
        "The album is dated years before the song's own single, so its date is probably wrong.",
    ),
    _decides(
        "album",
        "album.single_before_soundtrack",
        rp.LEAD_SINGLE_BEFORE_SOUNDTRACK_MARKER,
        "The act's single came out before the soundtrack, so the single is the album",
        precedence=(("Single", K), ("Soundtrack", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.b_side_single",
        rp.B_SIDE_SINGLE_MARKER,
        "A song first on another side of the act's single takes that single",
        precedence=(("Single", K), ("Soundtrack", X)),
        rank=25,
    ),
    _flag(
        "album",
        "album.single_soundtrack_unordered",
        rp.SINGLE_SOUNDTRACK_ORDER_UNPROVEN_MARKER,
        "A single and a soundtrack the dates cannot order wait for you",
        "The single and the soundtrack cannot be ordered by date.",
    ),
    _check(
        "album",
        "album.soundtrack_before_single",
        rp.SOUNDTRACK_BEFORE_SINGLE_MARKER,
        "A soundtrack or compilation released the song before its single",
    ),
    _decides(
        "album",
        "album.same_day_single_first",
        rp.SAME_DAY_SINGLE_FIRST_MARKER,
        "A single and a soundtrack on the same day: the single counts first",
        precedence=(("Single", K), ("Soundtrack", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.same_day_soundtrack_first",
        rp.SAME_DAY_SOUNDTRACK_FIRST_MARKER,
        "A single and a soundtrack on the same day: the soundtrack counts first",
        precedence=(("Soundtrack", K), ("Single", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.unordered_soundtrack_first",
        rp.UNORDERED_SOUNDTRACK_FIRST_MARKER,
        "A single and a soundtrack the day cannot order: the soundtrack counts first",
        precedence=(("Soundtrack", K), ("Single", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.same_month_composer_soundtrack",
        rp.SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER,
        "A single the same month as its composer's soundtrack leads",
        precedence=(("Single", K), ("Soundtrack", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.unordered_single_hits_single",
        rp.UNORDERED_SINGLE_HITS_COLLECTION_SINGLE_MARKER,
        "A single and a hits collection the dates cannot order: the single counts first",
        precedence=(("Single", K), ("Hits collection", X)),
        rank=25,
    ),
    _flag(
        "album",
        "album.unordered_single_hits_review",
        rp.UNORDERED_SINGLE_HITS_COLLECTION_REVIEW_MARKER,
        "A single and a hits collection the dates cannot order wait for you",
        "The single and the act's hits collection cannot be ordered by date.",
    ),
    _decides(
        "album",
        "album.unordered_single_compilation_single",
        rp.UNORDERED_SINGLE_COMPILATION_SINGLE_MARKER,
        "A single and a Various Artists compilation the dates cannot order: the single counts "
        "first",
        precedence=(("Single", K), ("Compilation", X)),
        rank=25,
    ),
    _flag(
        "album",
        "album.unordered_single_compilation_review",
        rp.UNORDERED_SINGLE_COMPILATION_REVIEW_MARKER,
        "A single and a Various Artists compilation the dates cannot order wait for you",
        "The single and a Various Artists compilation cannot be ordered by date.",
    ),
    _decides(
        "album",
        "album.single_before_hits",
        rp.SINGLE_BEFORE_HITS_COLLECTION_MARKER,
        "The act's single came out before its hits collection, so the single is the album",
        precedence=(("Single", K), ("Hits collection", X)),
        rank=25,
    ),
    _flag(
        "album",
        "album.hits_collection",
        rp.HITS_COLLECTION_MARKER,
        "An album that collects the act's earlier recordings is not the song's album",
        "The album collects the act's earlier recordings, so it is probably not the song's "
        "original album.",
    ),
    _decides(
        "album",
        "album.hits_collection_debut",
        rp.HITS_COLLECTION_DEBUT_MARKER,
        "A brand-new song first released on the act's hits collection takes that collection",
        rank=25,
        review="This is a brand-new song first released on the act's hits collection.",
    ),
    _decides(
        "album",
        "album.collection_new_recording",
        rp.COLLECTION_NEW_RECORDING_MARKER,
        "A new recording first released on the act's collection takes that collection",
        rank=25,
        review="This new recording was first released on the act's own collection.",
    ),
    _decides(
        "album",
        "album.collection_remix",
        rp.COLLECTION_REMIX_MARKER,
        "A remix first released on the act's collection takes that collection",
        rank=25,
    ),
    _flag(
        "album",
        "album.hits_compilation_lead",
        rp.HITS_COMPILATION_LEAD_MARKER,
        "A later hits, budget or reissue compilation is never settled by agreement",
        "Research's choice is a later hits, budget or reissue compilation.",
    ),
    _flag(
        "album",
        "album.materially_later",
        rp.MATERIALLY_LATER_ALBUM_MARKER,
        "An album much later than the song's first release is not its original",
        "The album came out much later than the song's first release.",
    ),
    _flag(
        "album",
        "album.later_bonus_track",
        rp.LATER_ALBUM_BONUS_TRACK_MARKER,
        "A bonus or later-disc track of a much later album does not count",
        "The song is only a bonus or later-disc track of a much later album.",
    ),
    _flag(
        "album",
        "album.earlier_album_same_song",
        rp.EARLIER_ALBUM_SAME_SONG_MARKER,
        "An earlier album of the act with the same song comes first",
        "An earlier album of the act carries the same song.",
    ),
    _flag(
        "album",
        "album.tracklist_title_mismatch",
        rp.TRACKLIST_TITLE_MISMATCH_MARKER,
        "A release whose tracklist titles the recording as another song does not carry it",
        "The release's tracklist gives this recording another song's title.",
    ),
    _flag(
        "album",
        "album.part_of_same_year_album",
        rp.ALBUM_PART_MARKER,
        "A part of the act's same-year album gives way to the album itself",
        "This album is a part of the act's album of the same year.",
    ),
    _flag(
        "album",
        "album.bonus_edition_track",
        rp.BONUS_EDITION_TRACK_MARKER,
        "A bonus track on some first-year editions may not be an album track",
        "The song is a bonus track on only some first-year editions of the album.",
    ),
    _flag(
        "album",
        "album.undated_edition",
        rp.UNDATED_EDITION_MARKER,
        "An undated edition does not prove the album's first edition",
        "Nothing dates the edition that ties the recording to this album.",
    ),
    _flag(
        "album",
        "album.reissue_series",
        rp.REISSUE_SERIES_EDITION_MARKER,
        "A reissue-series volume may carry a reissue's date",
        "The edition is a volume of a reissue series.",
    ),
    _flag(
        "album",
        "album.earlier_compilation_debut",
        rp.EARLIER_COMPILATION_DEBUT_MARKER,
        "A recording that debuted on an earlier compilation may have another home",
        "The recording first appeared on a compilation before this album.",
    ),
    _flag(
        "album",
        "album.source_compilation_debut",
        rp.SOURCE_COMPILATION_DEBUT_MARKER,
        "The song may have debuted on the file's own compilation",
        "The song may have debuted on the compilation the file comes from.",
    ),
    _flag(
        "album",
        "album.postdates_source",
        rp.POSTDATES_SOURCE_MARKER,
        "An album later than the file's own release ranks lower",
        "The proposed album came out more than a year after the file's own release.",
    ),
    _flag(
        "album",
        "album.catalog_predates_recording",
        rp.CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
        "A catalog album dated before the recording's studio albums is doubtful",
        "The catalog's album is dated years before every studio album with this recording.",
    ),
    _flag(
        "album",
        "album.edit_era_unproven",
        rp.EDIT_ERA_UNPROVEN_MARKER,
        "An edit not released in the album's era may be another performance",
        "This edit was not released in the album's era; it may be another performance.",
    ),
    _flag(
        "album",
        "album.only_later_albums",
        rp.ONLY_LATER_ALBUMS_MARKER,
        "When the only albums are later collections, the single comes first",
        "The song's only albums are later collections, remakes or bonus editions.",
    ),
    _decides(
        "album",
        "album.flagged_release_alternative",
        rp.FLAGGED_RELEASE_ALTERNATIVE_MARKER,
        "A flagged release ranks below the next clean one",
        review="Research's first choice was flagged, so this release moved up.",
        rank=35,
    ),
    _decides(
        "album",
        "album.flagged_routed_below_clean",
        rp.NEGATIVE_MARKER_ROUTED_MARKER,
        "A flagged proposal ranks below the earliest clean release",
        review="Research's first choice was flagged; the earliest clean release leads instead.",
        rank=35,
    ),
    _decides(
        "album",
        "album.edition_only_release",
        rp.EDITION_ONLY_RELEASE_MARKER,
        "A song whose only original release is an added edition takes that edition",
        review="The song's only original release is the edition or collection that added it.",
        rank=25,
    ),
    _decides(
        "album",
        "album.artist_soundtrack",
        rp.ARTIST_SOUNDTRACK_MARKER,
        "A soundtrack credited to the artist counts as the artist's album",
        rank=30,
    ),
    _decides(
        "album",
        "album.mixed_credit_soundtrack",
        rp.MIXED_CREDIT_SOUNDTRACK_MARKER,
        "A soundtrack credited to the artist and to Various Artists counts as the artist's album",
        review="The soundtrack is credited both to the artist and to Various Artists.",
        rank=30,
    ),
    _decides(
        "album",
        "album.va_soundtrack_lead_act",
        rp.VA_SOUNDTRACK_LEAD_ACT_MARKER,
        "A Various Artists soundtrack counts as its lead act's album",
        review="The soundtrack is credited to Various Artists; it counts as its lead act's album.",
        rank=30,
    ),
    _decides(
        "album",
        "album.archival_score",
        rp.ARCHIVAL_SCORE_MARKER,
        "A much later score album does not replace the original soundtrack",
        precedence=(("Original soundtrack", K), ("Later score album", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.bonus_only_artist_album",
        rp.BONUS_ONLY_ARTIST_ALBUM_MARKER,
        "An artist album with the song only as a bonus track does not count",
        precedence=(("Original soundtrack", K), ("Bonus-track album", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.duet_partner_album",
        rp.DUET_PARTNER_ALBUM_MARKER,
        "A duet takes the credited primary artist's album",
        review="This album belongs to the duet's other singer, not the credited primary artist.",
        rank=30,
    ),
    _decides(
        "album",
        "album.duet_second_artist",
        rp.DUET_SECOND_ARTIST_ALBUM_MARKER,
        "When the duet's primary artist has no album with it, the other singer's album counts",
        rank=30,
    ),
    _flag(
        "album",
        "album.duet_second_artist_review",
        rp.DUET_SECOND_ARTIST_REVIEW_MARKER,
        "When the duet's primary artist has no album with it, you decide",
        "The duet's primary artist has no album that carries it.",
    ),
    _decides(
        "album",
        "album.duet_next_credited",
        rp.DUET_CREDITED_ARTIST_ALBUM_MARKER,
        "The next credited artist's album counts when no earlier one carries the song",
        rank=30,
    ),
    _decides(
        "album",
        "album.same_day_duet_single_credit",
        rp.SAME_DAY_DUET_SINGLE_CREDIT_MARKER,
        "Duet albums on the same day: the album of the artist the single credits first",
        rank=30,
    ),
    _flag(
        "album",
        "album.same_day_duet_review",
        rp.SAME_DAY_DUET_REVIEW_MARKER,
        "Duet albums on the same day wait for you",
        "The duet's albums came out the same day.",
    ),
    _decides(
        "album",
        "album.longer_take",
        rp.LONGER_TAKE_MARKER,
        "A longer take of the song takes its own first release",
        rank=25,
    ),
    _check(
        "album",
        "album.promo_skipped",
        rp.PROMO_RELEASE_SKIPPED_MARKER,
        "A promotional release did not count as the first release",
    ),
    _decides(
        "album",
        "album.split_soundtrack",
        rp.SPLIT_SOUNDTRACK_MARKER,
        "A soundtrack split between a singer and a composer: each track's own act",
        rank=30,
    ),
    _check(
        "album",
        "album.repackage_compilation",
        rp.REPACKAGE_COMPILATION_MARKER,
        "An EP or budget LP that repackages earlier releases counts as a compilation",
    ),
    _decides(
        "album",
        "album.debut_best_of",
        rp.DEBUT_BEST_OF_ALBUM_MARKER,
        "The act's debut LP titled as a best-of collection is its album",
        review="The act's debut LP is titled like a best-of collection.",
        rank=30,
    ),
    _decides(
        "album",
        "album.debut_singles_collection",
        rp.DEBUT_SINGLES_COLLECTION_MARKER,
        "The act's debut LP of its earlier singles is its album",
        review="The act's debut LP collects its earlier singles.",
        rank=30,
    ),
    _decides(
        "album",
        "album.artist_credited_compilation",
        rp.ARTIST_CREDITED_COMPILATION_MARKER,
        "A compilation credited to the artist counts as the artist's album",
        rank=30,
    ),
    _decides(
        "album",
        "album.showcase_group_album",
        rp.SHOWCASE_GROUP_ALBUM_MARKER,
        "A label showcase album credited to a group name counts as the group's album",
        rank=30,
    ),
    _decides(
        "album",
        "album.ep_later_album",
        rp.EP_LATER_ALBUM_MARKER,
        "The act's later EP counts as the single's album",
        rank=30,
    ),
    _check(
        "album",
        "album.single_title_clash",
        rp.SINGLE_TITLE_CLASH_MARKER,
        "A single titled like one of the act's albums is tagged as the single",
    ),
    _decides(
        "album",
        "album.original_country_edition",
        rp.ORIGINAL_COUNTRY_EDITION_MARKER,
        "The album of the act's own country leads the other country's album of that year",
        rank=30,
    ),
    _flag(
        "album",
        "album.country_editions_review",
        rp.COUNTRY_EDITIONS_REVIEW_MARKER,
        "Albums of two countries the dates cannot order wait for you",
        "The act's albums of two countries cannot be ordered by date.",
    ),
    _decides(
        "album",
        "album.va_original_album_edition",
        rp.VA_ORIGINAL_ALBUM_EDITION_MARKER,
        "The act's album edition that added the song after its soundtrack debut",
        rank=30,
    ),
    _decides(
        "album",
        "album.concept_album",
        rp.CONCEPT_ALBUM_MARKER,
        "A concept album credited to its writers is kept like a cast album",
        rank=35,
    ),
    _decides(
        "album",
        "album.soundtrack_edit_single",
        rp.SOUNDTRACK_EDIT_SINGLE_MARKER,
        "When the soundtrack carried only edits, the full version takes the single",
        precedence=(("Single", K), ("Soundtrack", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.edit_b_side_parent",
        rp.EDIT_B_SIDE_PARENT_MARKER,
        "An edit whose full take was first a B-side takes that single",
        review="This edit's full take was first released as a B-side.",
        rank=25,
    ),
    _decides(
        "album",
        "album.long_version_first_release",
        rp.LONG_VERSION_FIRST_RELEASE_MARKER,
        "A long version takes the release it first appeared on",
        review="A long version takes the release it first appeared on.",
        rank=25,
    ),
    _decides(
        "album",
        "album.long_version_lp",
        rp.LONG_VERSION_LP_MARKER,
        "A long version on the same-year LP and its 12-inch single takes the LP",
        precedence=(("LP", K), ("12-inch single", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.near_match_mix",
        rp.NEAR_MATCH_MIX_MARKER,
        "A soundtrack mix close to the album version takes that album",
        rank=25,
    ),
    _check(
        "album",
        "album.near_match_remix_title",
        rp.NEAR_MATCH_REMIX_TITLE_MARKER,
        "The closest album titles its version a remix; it still counts",
    ),
    _decides(
        "album",
        "album.themes_collection",
        rp.THEMES_COLLECTION_ALBUM_MARKER,
        "A themed album of the act's earlier themes counts as the album",
        rank=30,
    ),
    _decides(
        "album",
        "album.hits_bonus_disc_edition",
        rp.HITS_BONUS_DISC_EDITION_MARKER,
        "A take only on a hits collection's bonus disc takes that edition and disc",
        rank=25,
    ),
    _flag(
        "album",
        "album.hits_bonus_disc_review",
        rp.HITS_BONUS_DISC_REVIEW_MARKER,
        "A take only on a hits collection's bonus disc waits for you",
        "This take is only on the bonus disc of a hits collection.",
    ),
    _decides(
        "album",
        "album.soundtrack_original_kept",
        rp.SOUNDTRACK_ORIGINAL_KEPT_MARKER,
        "A soundtrack original stays on the soundtrack",
        precedence=(("Soundtrack", K), ("Re-recording's album", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.rerecording_own_album",
        rp.RERECORDING_OWN_ALBUM_MARKER,
        "An acoustic or live re-recording takes its own album",
        precedence=(("Re-recording's album", K), ("Soundtrack", X)),
        rank=25,
    ),
    _decides(
        "album",
        "album.demo_album_counts",
        rp.DEMO_ALBUM_COUNTS_MARKER,
        "The act's own demo album counts when no later album replaced it",
        rank=30,
    ),
    _decides(
        "album",
        "album.demo_album_replaced",
        rp.DEMO_ALBUM_REPLACED_MARKER,
        "A later album with the demo album's songs replaces it",
        precedence=(("Later album", K), ("Demo album", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.score_cue_va_soundtrack",
        rp.SCORE_CUE_VA_SOUNDTRACK_MARKER,
        "A score cue first on a song soundtrack keeps it",
        precedence=(("Song soundtrack", K), ("Later score album", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.bbc_sessions",
        rp.BBC_SESSIONS_ALBUM_MARKER,
        "An archival BBC recording takes the act's BBC Sessions album within a year",
        precedence=(("BBC Sessions album", K), ("Soundtrack", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.bbc_soundtrack_kept",
        rp.BBC_SOUNDTRACK_KEPT_MARKER,
        "An archival BBC recording keeps the soundtrack when the BBC album came much later",
        precedence=(("Soundtrack", K), ("Later BBC album", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.remix_album_later",
        rp.REMIX_ALBUM_LATER_ALBUM_MARKER,
        "A remix first on a single takes the act's later remix album",
        rank=30,
    ),
    _flag(
        "album",
        "album.remix_album_unconfirmed",
        rp.REMIX_ALBUM_UNCONFIRMED_MARKER,
        "A remix album's mix needs a copy's fingerprint to confirm it",
        "No copy in your library confirms by fingerprint that this is the remix album's mix.",
    ),
    _decides(
        "album",
        "album.radio_edit_collection",
        rp.RADIO_EDIT_COLLECTION_MARKER,
        "A radio edit of a track the act's collection added later takes the collection",
        rank=30,
    ),
    _decides(
        "album",
        "album.foreign_edition",
        rp.FOREIGN_EDITION_ALBUM_MARKER,
        "An album carrying the song only on a foreign edition: that edition is its album",
        rank=30,
    ),
    _decides(
        "album",
        "album.bonus_disc_b_side",
        rp.BONUS_DISC_B_SIDE_EDITION_MARKER,
        "A B-side first sold on a special edition's bonus disc takes that edition",
        precedence=(("Special edition", K), ("B-sides collection", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.edition_other_recording",
        rp.EDITION_OTHER_RECORDING_MARKER,
        "When a named edition carries another recording, the file recording's first release leads",
        rank=20,
    ),
    _flag(
        "album",
        "album.built_from_chronology",
        rp.RULING_0794_BUILT_PROPOSAL_MARKER,
        "A proposal built from MusicBrainz's release history is confirmed in Review",
        "This proposal was built from MusicBrainz's release history for an album rule.",
    ),
    _decides(
        "album",
        "album.independent_debut",
        rp.INDEPENDENT_DEBUT_ALBUM_MARKER,
        "The act's independent debut counts over the major-label album that replaced it",
        precedence=(("Independent debut", K), ("Major-label album", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.major_label_album",
        rp.MAJOR_LABEL_ALBUM_MARKER,
        "The major-label album that replaced the act's independent debut leads",
        precedence=(("Major-label album", K), ("Independent debut", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.reissue_soundtrack_song",
        rp.REISSUE_SOUNDTRACK_SONG_MARKER,
        "A song an album added only on a later reissue keeps its soundtrack",
        precedence=(("Soundtrack", K), ("Reissue", X)),
        rank=30,
    ),
    _decides(
        "album",
        "album.band_release",
        rp.BAND_RELEASE_MARKER,
        "A recording released by the singer's band takes the band's release",
        review="The recording was released by the singer's band; the band is credited.",
        rank=30,
    ),
    _flag(
        "album",
        "album.discogs_only",
        DISCOGS_PROOF_REVIEW_MARKER,
        "A release only Discogs knows is confirmed in Review",
        "Only Discogs knows this release; MusicBrainz has none of the song as early.",
        sources=(("discogs", "agrees"),),
    ),
    _decides(
        "album",
        "album.discogs_single_proof",
        DISCOGS_SINGLE_PROOF_MARKER,
        "Discogs' release data prove the original single",
        sources=(("discogs", "agrees"),),
        rank=20,
    ),
    _decides(
        "album",
        "album.discogs_album_proof",
        DISCOGS_ALBUM_PROOF_MARKER,
        "A Discogs tracklist proves the original album",
        sources=(("discogs", "agrees"),),
        rank=20,
    ),
    _flag(
        "album",
        "album.discogs_same_year_singles",
        DISCOGS_SAME_YEAR_SINGLES_MARKER,
        "Several singles of the song in its first year wait for you",
        "Discogs lists several singles of the song in its first year; the earliest leads.",
    ),
    _flag(
        "album",
        "album.discogs_later_album",
        DISCOGS_LATER_ALBUM_UNVERIFIED_MARKER,
        "A Discogs album master that may carry the song later needs checking",
        "A Discogs album master of the act may carry the song later.",
    ),
    _check(
        "album",
        "album.discogs_corroboration",
        DISCOGS_CORROBORATION_MARKER,
        "Discogs' release data agree with this release",
        sources=(("discogs", "agrees"),),
    ),
    _check(
        "album",
        "album.discogs_complete",
        DISCOGS_COMPLETE_PROOF_MARKER,
        "Discogs has the format, label, date, side and length",
        sources=(("discogs", "agrees"),),
    ),
    _check(
        "album",
        "album.web_catalog",
        (
            ", plus independent structured catalog evidence",
            "plus independent structured catalog evidence",
            ", plus structured Wikidata web evidence",
            "plus structured Wikidata web evidence",
        ),
        "Another catalog names the same album",
        sources=(("catalog", "agrees"),),
    ),
    _check(
        "album",
        "album.web_catalog_proof",
        (
            ", plus independent structured catalog original-album proof: structured originating "
            "studio album relationship",
            "plus independent structured catalog original-album proof: structured originating "
            "studio album relationship",
            ", plus independent structured catalog original-album proof",
            "plus independent structured catalog original-album proof",
        ),
        "A catalog names this as the song's originating studio album",
        sources=(("catalog", "agrees"),),
    ),
    _check(
        "album",
        "album.musicbrainz_classification",
        (
            ", plus exact MusicBrainz artist-album classification",
            "plus exact MusicBrainz artist-album classification",
            " and exact MusicBrainz artist-album classification",
        ),
        "MusicBrainz classifies it as the act's own album",
    ),
    _check(
        "album",
        "album.canonical_album",
        (
            ", canonical primary Album release context",
            "canonical primary Album release context",
        ),
        "It is a regular album release",
    ),
    _flag(
        "album",
        "album.tracklist_membership_unverified",
        "original tracklist membership unverified",
        "The original tracklist must list the song",
        "No source shows the song on the album's original tracklist.",
    ),
    _flag(
        "album",
        "album.earlier_classified_album",
        "earlier classified album: later original authority unverified",
        "An earlier classified album may be the original",
        "An earlier album of the act may be the original; nothing proves this one is.",
    ),
    _flag(
        "album",
        "album.earlier_album_pending",
        "earlier album classification pending: original chronology unverified",
        "An earlier album not yet classified may be the original",
        "An earlier album of the act is not classified yet, so the original is unproven.",
    ),
    _flag(
        "album",
        "album.version_length_differs",
        "original-album reference duration differs: exact version unverified",
        "The album version's length must match the file",
        "The album's version has another length, so the exact version is unproven.",
        sources=(("length", "disagrees"),),
    ),
    _check(
        "album",
        "album.no_earlier_musicbrainz_release",
        "MusicBrainz has no release of the song as early",
        "MusicBrainz has no release of the song as early",
        sources=(("musicbrainz", "none"),),
    ),
    _flag(
        "album",
        "album.compilation_fallback",
        (
            "This compilation is shown only as a clearly labeled fallback for human review",
            "Deep Research exhausted bounded MusicBrainz recording alternatives and structured "
            "Wikidata original-album evidence",
        ),
        "A compilation is only offered as a fallback",
        "Research found no original album, only this compilation.",
    ),
    _decides(
        "album",
        "album.retained_source_context",
        (
            "ahead of weaker collection or soundtrack context",
            "Deep Research retained canonical primary Album release context from the exact "
            "current source snapshot",
            "Deep Research retained canonical primary Album release context from an "
            "identity-agreeing file with the same Chromaprint payload and duration",
            "Deep Research retained exact current-source AcoustID fingerprint and MusicBrainz "
            "canonical release evidence",
        ),
        "A proven regular album is kept over weaker collection or soundtrack choices",
        rank=40,
    ),
    _check(
        "album",
        "album.independent_studio_album",
        (
            "Deep Research verified independent studio album proof v1",
            ": exact filename artist/title and duration, Wikidata originating studio album, "
            "Apple collection identity and agreeing chronology",
        ),
        "Wikidata and Apple Music name the studio album, and the chronology agrees",
        sources=(("wikidata", "agrees"), ("apple", "agrees")),
    ),
    # -- dates --------------------------------------------------------------------------------
    _decides(
        "date",
        "date.implausible_musicbrainz",
        rp.IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER,
        "MusicBrainz's date looked wrong, so the date the other sources agree on is used",
        precedence=(("Other sources", K), ("MusicBrainz", X)),
        rank=10,
    ),
    _check(
        "date",
        "date.precision_reduced",
        rp.DATE_PRECISION_REDUCED_MARKER,
        "Kept to the precision every source supports",
    ),
    _decides(
        "date",
        "date.precision_refined",
        rp.DATE_PRECISION_REFINED_MARKER,
        "A fuller date no other source contradicts is used",
        rank=30,
    ),
    _decides(
        "date",
        "date.official_first_release",
        rp.OFFICIAL_FIRST_RELEASE_MARKER,
        "The album is dated by its earliest official release",
        precedence=(("Official release", K), ("Promotional release", X)),
        rank=30,
    ),
    _decides(
        "date",
        "date.catalog_consensus",
        rp.CATALOG_DATE_CONSENSUS_MARKER,
        "Agreeing catalogs give the original year",
        precedence=(("Catalogs", K), ("MusicBrainz", X)),
        rank=20,
    ),
    _flag(
        "date",
        "date.catalog_conflict",
        rp.CATALOG_DATE_CONFLICT_MARKER,
        "A catalog that dates the album otherwise is a conflict",
        "A catalog dates the album differently than MusicBrainz.",
        sources=(("catalog", "disagrees"),),
    ),
    _check(
        "date",
        "date.year_corroborated",
        rp.CATALOG_YEAR_CORROBORATED_MARKER,
        "A catalog confirms the original year despite the conflict",
    ),
    _flag(
        "date",
        "date.precision_uncorroborated",
        rp.UNCORROBORATED_DATE_PRECISION_MARKER,
        "A month or day no catalog confirms is uncertain",
        "No catalog confirms the month or day of the original date.",
    ),
    _decides(
        "date",
        "date.retained_original",
        rp.RETAINED_ORIGINAL_DATE_MARKER,
        "A reused album is dated from its original release",
        rank=30,
    ),
    _decides(
        "date",
        "date.source_order",
        rp.DATE_SOURCE_ORDER_MARKER,
        "The release date comes from the first source of the date-source order",
        rank=30,
    ),
    _decides(
        "date",
        "date.later_main_edition",
        rp.LATER_MAIN_EDITION_ORIGINAL_DATE_MARKER,
        "A song added on a later main edition keeps the album's original date",
        rank=30,
    ),
    _decides(
        "date",
        "date.new_mix_rerelease",
        rp.NEW_MIX_RERELEASE_DATE_MARKER,
        "A new mix is dated by the re-release that introduced it",
        rank=30,
    ),
    _decides(
        "date",
        "date.original_lp_year",
        rp.ORIGINAL_LP_YEAR_KEPT_MARKER,
        "Only a later CD is catalogued, so the original LP's year is kept",
        rank=30,
    ),
    _decides(
        "date",
        "date.remaster_outtake",
        rp.REMASTER_OUTTAKE_DATE_MARKER,
        "An outtake first released on a remaster takes the original album's date",
        rank=30,
    ),
    _decides(
        "date",
        "date.twin_precise",
        rp.TWIN_PRECISE_DATE_MARKER,
        "A copy you approved of the same release gives the precise date",
        sources=(("approved_copy", "agrees"),),
        rank=20,
    ),
    # -- names and credits ----------------------------------------------------------------------
    _check(
        "names",
        "names.release_credit_order",
        rp.RELEASE_CREDIT_ORDER_MARKER,
        "Artists written in the release's order",
    ),
    _check(
        "names",
        "names.tag_credit_order",
        rp.TAG_CREDIT_ORDER_MARKER,
        "Artists written in the file's order",
    ),
    _check(
        "names",
        "names.credited_name",
        rp.CREDITED_NAME_MARKER,
        "Credited under the name the release uses",
    ),
    _check(
        "names",
        "names.performer_name",
        rp.PERFORMER_NAME_MARKER,
        "Credited to the performer's own name",
    ),
    _check(
        "names",
        "names.charity_ensemble",
        rp.CHARITY_ENSEMBLE_MARKER,
        "A charity ensemble keeps album artist Various Artists",
    ),
    _check(
        "names",
        "names.accompaniment_dropped",
        rp.ACCOMPANIMENT_CREDIT_DROPPED_MARKER,
        "Album artist written as the act's plain name",
    ),
    _check(
        "names",
        "names.release_album_credit",
        rp.RELEASE_CREDIT_ALBUM_ARTIST_MARKER,
        "Album artist from the release's own credit",
    ),
    _check(
        "names",
        "names.joint_album_credit",
        rp.JOINT_ALBUM_CREDIT_MARKER,
        "A joint album keeps the joint credit as its album artist",
    ),
    _check(
        "names",
        "names.film_composer",
        rp.FILM_COMPOSER_SOUNDTRACK_MARKER,
        "A film soundtrack credited to one composer takes that composer",
    ),
    _check(
        "names",
        "names.stage_cast",
        rp.STAGE_CAST_ALBUM_MARKER,
        "A stage cast album keeps album artist Various Artists",
    ),
    _check(
        "names",
        "names.studio_cast",
        rp.STUDIO_CAST_ALBUM_MARKER,
        "A studio cast album is credited to Various Artists",
    ),
    _check(
        "names",
        "names.title_song_soundtrack",
        rp.TITLE_SONG_SOUNDTRACK_MARKER,
        "A title song by another performer keeps album artist Various Artists",
    ),
    _check(
        "names",
        "names.split_single",
        rp.SPLIT_SINGLE_MARKER,
        "A single split between two acts takes each track's own act",
    ),
    _flag(
        "names",
        "names.soundtrack_credit_unverified",
        rp.SOUNDTRACK_CREDIT_UNVERIFIED_MARKER,
        "A soundtrack credit that may name one act or several is checked",
        "The soundtrack's credit may name one act or several.",
    ),
    _flag(
        "names",
        "names.soundtrack_stage_unverified",
        rp.SOUNDTRACK_STAGE_UNVERIFIED_MARKER,
        "A soundtrack that may be a stage show's is checked",
        "Nothing tells whether this is a film soundtrack or a stage cast album.",
    ),
    _flag(
        "names",
        "names.soloist_credit",
        rp.SOLOIST_CREDIT_MARKER,
        "A band member's solo single is credited to the soloist",
        "The file is tagged as the band, but the song is a solo single of one of its members.",
    ),
    _flag(
        "names",
        "names.composer_credit",
        COMPOSER_CREDIT_MARKER,
        "The performer the fingerprint names is credited instead of the composer",
        "The artist tag names the song's composer; the fingerprint's recording names the "
        "performer.",
        sources=(("fingerprint", "agrees"), ("tags", "disagrees")),
    ),
    _check(
        "names",
        "names.classical_credit",
        CLASSICAL_CREDIT_MARKER,
        "A classical recording is credited by the classical-artist convention",
    ),
    _flag(
        "names",
        "names.composer_as_performer",
        COMPOSER_AS_PERFORMER_MARKER,
        "A composer credited as the performer is checked",
        "The proposal credits the song's composer as its performer.",
    ),
    _check(
        "album",
        "names.regional_title_kept",
        rp.REGIONAL_TITLE_KEPT_MARKER,
        "Album title kept under another region's title",
    ),
    _check(
        "album",
        "names.best_known_title",
        rp.BEST_KNOWN_TITLE_MARKER,
        "Album titled as it is generally known and issued",
    ),
    _check(
        "album",
        "names.original_title",
        rp.ORIGINAL_TITLE_MARKER,
        "Album titled as its original edition",
    ),
    _check(
        "album",
        "names.printed_title",
        rp.PRINTED_TITLE_MARKER,
        "Album title as printed on the original edition",
    ),
    _check(
        "album",
        "names.regional_twin_title",
        rp.REGIONAL_TWIN_TITLE_MARKER,
        "Album titled as your copy of the same song is written",
    ),
    # -- track position -----------------------------------------------------------------------
    _check(
        "track",
        "track.original_edition_position",
        rp.ORIGINAL_EDITION_POSITION_MARKER,
        "Track position from the original edition's tracklist",
    ),
    _check(
        "track",
        "track.position_ambiguous",
        rp.TRACK_POSITION_AMBIGUOUS_MARKER,
        "The original editions number the song differently, so no track number is set",
    ),
    # -- proposals reopened for Review (0.8.x, unreleased; part C) -----------------------------
    _flag(
        "album",
        "album.reopened_kept_compilation",
        REOPEN_COMPILATION_MARKER,
        "An earlier automatic approval kept the file's compilation album",
        REOPEN_COMPILATION_REASON,
    ),
    _flag(
        "album",
        "album.reopened_kept_album",
        REOPEN_KEPT_ALBUM_MARKER,
        "An earlier automatic approval kept the file's own album",
        REOPEN_KEPT_ALBUM_REASON,
    ),
    # -- proposals from Check matched tracks against MusicBrainz (0.8.61) ----------------------
    _flag(
        "source",
        "sources.musicbrainz_changed_since_match",
        RECHECK_MARKER,
        "MusicBrainz changed since this track was matched",
        RECHECK_REASON,
        group="sources",
    ),
    # -- sources and precedence -----------------------------------------------------------------
    _check(
        "source",
        "sources.rule_conflict",
        RULE_CONFLICT_MARKER,
        "Two rules disagreed; their precedence decided",
        group="sources",
    ),
    # The written-twin check's own stamp: a version, shown with the others in the drawer.
    _spec(
        "engine",
        None,
        "engine.written_twin",
        WRITTEN_TWIN_TEXT,
        "Written-twin check",
        group="engine",
    ),
)

# The most specific text first, so a marker inside a longer one is not matched on its own.
RULES_BY_TEXT: Final[tuple[tuple[str, RuleSpec], ...]] = tuple(
    sorted(
        ((text, spec) for spec in RULES for text in spec.texts),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)
RULES_BY_ID: Final[Mapping[str, RuleSpec]] = {spec.id: spec for spec in RULES}


def rule(rule_id: str) -> RuleSpec:
    """The entry of one rule id (``KeyError`` when unknown)."""

    return RULES_BY_ID[rule_id]


__all__ = [
    "REVIEW_MANDATORY_SENTENCE",
    "REVIEW_REMAINS_SENTENCE",
    "RULES",
    "RULES_BY_ID",
    "RULES_BY_TEXT",
    "WHY_RULES_VERSION",
    "WRITTEN_TWIN_TEXT",
    "RuleRole",
    "RuleSpec",
    "rule",
]
