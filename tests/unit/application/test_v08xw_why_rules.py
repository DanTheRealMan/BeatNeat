"""The one registry of the rules behind a proposal's why (0.8.25, part W).

Every fragment the code can put in a candidate's sentence has exactly one entry: the rule
markers and capability stamps of ``release_policy`` and its neighbours are found by name, so a
new marker without an entry fails here. Every plain name and reason passes the display guard.
"""

from __future__ import annotations

import importlib
import pkgutil
import re

import beatneat
from beatneat.application import why_rules
from beatneat.application.why_rules import (
    FINGERPRINT_EDIT_TEXT,
    RULES,
    RULES_BY_ID,
    WRITTEN_TWIN_TEXT,
)
from beatneat.domain.why import RULE_GROUP_LABELS, STEP_FIELDS, forbidden_display_tokens

# Marker constants that never reach a candidate's sentence (other journals and tools).
_NOT_IN_SENTENCES = frozenset(
    {
        "KEEP_CHOICE_SENTENCE",
        "KEEP_CHOICE_REMOVED_SENTENCE",
        "_INCOMPLETE_MARKER_NAME",
        "RETIRED_PATH_KEY_MARKER",
        "_STAGE_MARKER",
        "REVIEW_ONLY_SENTENCE",
    }
)
# A version anywhere in the text: most markers end with one, some name their source after it
# ("... on its parent album v1 (AcoustID fingerprint recording lead)").
_VERSIONED = re.compile(r"\bv\d+\b")


def _sentence_markers() -> dict[str, str]:
    """Every string constant named ``*_MARKER`` (or the accuracy engine's ``*_NOTE``) in the
    application and domain modules whose text carries a version: the fragments a sentence can
    carry."""

    found: dict[str, str] = {}
    for module_info in pkgutil.walk_packages(beatneat.__path__, "beatneat."):
        name = module_info.name
        if not name.startswith(("beatneat.application", "beatneat.domain")):
            continue
        module = importlib.import_module(name)
        for key, value in vars(module).items():
            if not isinstance(value, str) or key in _NOT_IN_SENTENCES:
                continue
            if (key.endswith("_MARKER") or key == "EARLIEST_QUALIFYING_RELEASE_NOTE") and (
                _VERSIONED.search(value)
            ):
                found.setdefault(value, f"{name}.{key}")
    return found


def test_every_marker_the_code_can_write_has_one_entry() -> None:
    texts = {text for spec in RULES for text in spec.texts}
    missing = {where: text for text, where in _sentence_markers().items() if text not in texts}
    assert missing == {}


def test_every_text_belongs_to_one_entry_and_every_id_is_unique() -> None:
    ids = [spec.id for spec in RULES]
    assert len(ids) == len(set(ids)) == len(RULES_BY_ID)
    owners: dict[str, str] = {}
    for spec in RULES:
        for text in spec.texts:
            assert text not in owners, (text, owners.get(text), spec.id)
            owners[text] = spec.id


def test_ids_are_stable_dotted_identifiers_and_groups_and_fields_are_known() -> None:
    for spec in RULES:
        assert re.fullmatch(r"[a-z]+(\.[a-z0-9_]+)+", spec.id), spec.id
        assert spec.group in RULE_GROUP_LABELS, spec.id
        assert spec.field is None or spec.field in STEP_FIELDS, spec.id
        if spec.role in {"decides", "check"}:
            assert spec.field is not None, spec.id
        if spec.role == "flag":
            assert spec.review, spec.id
        if spec.role == "policy":
            assert spec.group in {"album", "date", "sources", "engine"}, spec.id


def test_every_plain_name_and_reason_is_plain_language() -> None:
    for spec in RULES:
        # A reason may name the file (its placeholder is filled when the panel shows it).
        review = (spec.review or "").format(file_name="“Song.mp3”")
        for text in (spec.name, review, *(label for label, _kept in spec.precedence)):
            assert forbidden_display_tokens(text) == [], (spec.id, text)
        assert spec.name[0].isupper(), spec.id
        assert not spec.name.endswith("."), spec.id
        if spec.review:
            assert spec.review.endswith("."), spec.id


def test_the_written_twin_text_is_the_written_twin_marker() -> None:
    from beatneat.application.written_twin import WRITTEN_TWIN_MARKER

    assert WRITTEN_TWIN_TEXT == WRITTEN_TWIN_MARKER


def test_the_fingerprint_edit_text_is_the_fingerprint_edit_marker() -> None:
    from beatneat.application.fingerprint_edit_album import FINGERPRINT_EDIT_MARKER

    assert FINGERPRINT_EDIT_TEXT == FINGERPRINT_EDIT_MARKER


def test_capability_stamps_are_policies_and_listen_flags_say_so() -> None:
    policies = {spec.id for spec in RULES if spec.role == "policy"}
    assert "policy.album_choice" in policies and "policy.accuracy_engine" in policies
    for spec in RULES:
        if any(text.endswith("policy v1") for text in spec.texts):
            assert spec.role == "policy", spec.id
        if any("hold for a listen" in text for text in spec.texts):
            assert spec.listen, spec.id
    assert why_rules.rule("identity.fingerprint_over_file_name").precedence == (
        ("Fingerprint", True),
        ("Tags", True),
        ("File name", False),
    )
