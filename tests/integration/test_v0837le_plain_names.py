"""0.8.37 (part LE): what still carried a rule code or implied ``.mp3`` reads in plain words.

- The research markers written with a rule's code ("(ruling cw)", "by ruling bw", "a ruling of
  2026-11-01") reach every client by the rule's name: the candidates (``review.candidates.list``,
  ``review.dossier.get``), the Review queue's ``reason`` (``review.queue.list``) and
  ``review.why.get``'s text. The stored sentence is unchanged (research searches it).
- Settings search terms ("rule aa") and the Assistant's instructions carry no rule code.
- The naming presets name no extension: each file keeps its own.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, datetime
from pathlib import Path

from tests.unit.application.test_v0836_rule_names import rule_codes_in

from beatneat.application import release_policy
from beatneat.application.assistant_chat import SYSTEM_PROMPT
from beatneat.application.marker_names import plain_marker, plain_markers, plain_summary
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import SessionFactory
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.naming import NAMING_PRESETS, PRESET_EXTENSION_NOTE

WHEN = datetime(2026, 11, 22, 9, tzinfo=UTC)
_SOURCE = Path(__file__).resolve().parents[2] / "src" / "beatneat"
_CODED_MARKERS = (
    release_policy.LENGTH_FINGERPRINT_IDENTITY_MARKER,
    release_policy.LONG_VERSION_LP_MARKER,
    release_policy.NEAR_MATCH_REMIX_TITLE_MARKER,
    release_policy.INDEPENDENT_DEBUT_ALBUM_MARKER,
    release_policy.MAJOR_LABEL_ALBUM_MARKER,
    release_policy.REISSUE_SOUNDTRACK_SONG_MARKER,
    release_policy.REMASTER_OUTTAKE_DATE_MARKER,
    release_policy.PRINTED_TITLE_MARKER,
    release_policy.IMPLAUSIBLE_MUSICBRAINZ_DATE_MARKER,
    release_policy.SAME_MONTH_COMPOSER_SOUNDTRACK_SINGLE_MARKER,
    release_policy.EDITION_OTHER_RECORDING_MARKER,
    release_policy.JOINT_ALBUM_CREDIT_MARKER,
    release_policy.SPLIT_SINGLE_MARKER,
    release_policy.RULING_0794_BUILT_PROPOSAL_MARKER,
)


# ---- the markers -----------------------------------------------------------------------------


def test_every_coded_marker_has_plain_words() -> None:
    mapping = plain_markers()
    assert set(_CODED_MARKERS) <= set(mapping)
    for marker, plain in mapping.items():
        # The stored words name the rule by code or by its date; the words a client reads do not.
        assert rule_codes_in(marker) or "a ruling of" in marker, marker
        assert rule_codes_in(plain) == [], plain
        assert "ruling" not in plain, plain
        assert plain.endswith(" v1")
    assert plain_marker(release_policy.LONG_VERSION_LP_MARKER) == (
        "long version on the act's same-year LP and a 12-inch single from it; the LP leads "
        "(rule: Long version on an LP and a 12-inch) v1"
    )
    assert plain_marker(release_policy.SPLIT_SINGLE_MARKER) == (
        "single split between two acts; album artist by the rule Single split between two acts v1"
    )
    assert "for an album-choice rule;" in plain_marker(
        release_policy.RULING_0794_BUILT_PROPOSAL_MARKER
    )
    # Markers without a code are not in the mapping (and stay as they are).
    assert release_policy.VA_ORIGINAL_MARKER not in mapping


def test_a_summary_reads_plain_and_others_stay_as_they_are() -> None:
    summary = (
        f"Deep Research used earliest-release resolver; {release_policy.PRINTED_TITLE_MARKER}. "
        f"{release_policy.SPLIT_SINGLE_MARKER}. {release_policy.VA_ORIGINAL_MARKER}."
    )
    plain = plain_summary(summary)
    assert plain is not None and rule_codes_in(plain) == []
    assert "(rule: Album title from the original edition) v1" in plain
    assert release_policy.VA_ORIGINAL_MARKER in plain
    untouched = "Deep Research used earliest-release resolver; nothing coded."
    assert plain_summary(untouched) is untouched
    assert plain_summary(None) is None
    assert plain_summary("") == ""


# ---- the interfaces --------------------------------------------------------------------------


def _inventory(factory: SessionFactory, path: Path) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=path, size_bytes=100, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Long Song",
            artist="Neon Atlas",
            album="Old Album",
            album_artist="Neon Atlas",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date="1984",
            genre=None,
            artwork_count=0,
            duration_seconds=400.0,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()


def _proposal(summary: str) -> CandidateProposal:
    return CandidateProposal(
        provider="MusicBrainz Deep Research",
        provider_recording_id="rec-1",
        provider_release_id="rel-1",
        title="Long Song",
        artist="Neon Atlas",
        album="Copper Fields",
        release_group_id="rg-1",
        release_date="1984-03",
        original_release_date="1984-03",
        edition="1984 LP · US",
        source_url=None,
        confidence_score=0.7,
        recording_confidence_score=0.7,
        release_confidence_score=0.5,
        rank=1,
        query_summary=summary,
        retrieved_at=WHEN,
    )


def test_the_interfaces_name_the_rules_never_their_codes(tmp_path: Path) -> None:
    legacy_setting = "album_choice_machine_renamed_file_name = tags_and_folder"
    summary = (
        "Deep Research used earliest-release resolver; "
        f"{release_policy.LONG_VERSION_LP_MARKER}. {release_policy.SPLIT_SINGLE_MARKER}. "
        f"Research followed the tags and folder ({legacy_setting})."
    )
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        song = tmp_path / "Music" / "Neon Atlas - Long Song.mp3"
        _inventory(service.session_factory, song)
        with service.session_factory() as session:
            candidate = IdentificationReviewRepository(session).replace_candidates(
                song, (_proposal(summary),)
            )[0]
            session.commit()
        listed = service.list_candidates(song)["items"][0]
        assert rule_codes_in(listed["query_summary"]) == []
        assert "(rule: Long version on an LP and a 12-inch)" in listed["query_summary"]
        dossier = service.get_dossier(candidate.id)
        assert rule_codes_in(dossier["candidate"]["query_summary"]) == []
        queue = service.list_review(limit=10)["items"][0]
        assert rule_codes_in(queue["reason"]) == []
        why = service.get_review_why(candidate_id=candidate.id)
        assert rule_codes_in(why["text"]) == [], why["text"]
        assert "Long version on an LP and a 12-inch" in why["text"]
        for words in (
            listed["query_summary"],
            dossier["candidate"]["query_summary"],
            queue["reason"],
            why["text"],
        ):
            assert "Machine-renamed file name" in words
            assert legacy_setting not in words
        # The stored sentence keeps its marker: research and the audits search for it.
        with service.session_factory() as session:
            model = session.get(IdentificationCandidateModel, candidate.id)
            assert model is not None and release_policy.LONG_VERSION_LP_MARKER in (
                model.query_summary
            )
            assert legacy_setting in model.query_summary
    finally:
        service.close()


# ---- search terms, the Assistant and the naming presets ----------------------------------------

_CODED_TERM = re.compile(r"^(?:rule|ruling) [a-d]?[a-z]$")


def test_no_settings_search_term_carries_a_rule_code() -> None:
    found: list[str] = []
    for path in sorted((_SOURCE / "ui").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _CODED_TERM.match(node.value)
            ):
                found.append(f"{path.name}:{node.lineno}: {node.value}")
    assert found == []


def test_the_assistants_instructions_name_no_rule_code() -> None:
    assert rule_codes_in(SYSTEM_PROMPT) == []
    assert "(bt)" not in SYSTEM_PROMPT and "(cg)" not in SYSTEM_PROMPT
    assert "rule codes" in SYSTEM_PROMPT  # the instruction itself stays


def test_the_naming_presets_name_no_extension() -> None:
    for preset in NAMING_PRESETS:
        assert not preset.label.casefold().endswith((".mp3", ".flac", ".m4a")), preset.label
        assert preset.template.endswith(".mp3")  # the renderer keeps each file's extension
    labels = [preset.label for preset in NAMING_PRESETS]
    assert "Artist - Title" in labels and "Album Artist/Album/Disc-Track - Title" in labels
    assert PRESET_EXTENSION_NOTE == "each file keeps its own extension"
