"""0.8.36: no client reads a rule code.

Curation rules have internal identifiers: letter codes such as ``(ce)`` (``RULE_CODES``, the keys of
``application/rule_conflicts.RULES``) and short identifiers such as ``A8`` or ``VA originals``. They
stay inside the code. Every API, MCP, HTTP and CLI result, argument, message and operation
description names a rule by its name (what the desktop shows: ``ui/rule_names.rule_label`` without
its quotation marks) and/or its setting key:

- the application layer's names (``domain/curation_rule_names.RULE_NAMES``) equal the desktop's;
- the catalog, the MCP tools (descriptions and input schemas) and the OpenAPI document carry no
  code, and ``library.ruling_impact.preview`` has no ``ruling`` argument on any interface;
- real results carry none: ``settings.conflicts`` under the defaults and under settings that
  change winners or switch rules off, the settings-update refusal, a title-repeat audit and its
  numbered rows, a ruling-impact preview over a decision an older version recorded with a code,
  the non-music grouping rows, the rule-conflict evidence and audit documents;
- evidence stored before 0.8.36 (codes) and written since (names) read the same on the desktop.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import rule_conflicts, title_repeats
from beatneat.application.rule_conflicts import (
    PRECEDENCE,
    RULES,
    check_update,
    conflict_report,
    rule_conflict_document,
    rule_conflict_evidence,
)
from beatneat.automation import interface_map, ruling_dependencies
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, _DESKTOP_ONLY_INTERACTIONS
from beatneat.config import UserSettings
from beatneat.db.repositories import normalize_path
from beatneat.domain.content_class import GroupingInput, GroupingPolicy, plan_groupings
from beatneat.domain.curation_rule_names import RULE_NAMES, named_decision, rule_name
from beatneat.ui.rule_names import plain_rule_text, rule_label
from beatneat.ui.setting_details.rule_codes import RULE_CODES

# Precedence entries that are no coded rule: they stay as their text.
_UNCODED_TIER_ENTRIES = frozenset(
    {
        "override",
        "Measured quality",
        "Location priority",
        "Tag preservation",
        "Real release",
        "Catalog genre",
        "Artist names in your alphabet",
    }
)
_KNOWN_CODES = frozenset(
    {code.strip("()") for code in RULE_CODES.values()}
    | {key.strip("()") for key in RULES if re.fullmatch(r"\([a-z]{1,2}\)", key)}
)
_PARENTHESIZED = re.compile(r"(?<![A-Za-z(])\(([a-d]?[a-z])\)")
_RULING = re.compile(r"\bruling\s+\(?[a-d]?[a-z]\b", re.IGNORECASE)
_RULE_CODE = re.compile(r"\brule\s+codes?\s+\(?[a-d]?[a-z]\b", re.IGNORECASE)
# The short identifiers that are no plain words ("A7", "A8"); "VA originals" and "Plex name" read
# as words.
_SHORT_IDS = re.compile(
    r"\b(?:"
    + "|".join(re.escape(key) for key in sorted(RULES) if re.fullmatch(r"A\d+", key))
    + r")\b"
)


def rule_codes_in(text_value: str) -> list[str]:
    """The rule codes ``text_value`` carries (empty: none)."""

    found = [
        match.group(0)
        for match in _PARENTHESIZED.finditer(text_value)
        if match.group(1) in _KNOWN_CODES
    ]
    found += [match.group(0) for match in _RULING.finditer(text_value)]
    found += [match.group(0) for match in _RULE_CODE.finditer(text_value)]
    found += [match.group(0) for match in _SHORT_IDS.finditer(text_value)]
    return found


def _assert_no_codes(document: object, where: str) -> None:
    dumped = document if isinstance(document, str) else json.dumps(document, ensure_ascii=False)
    assert rule_codes_in(dumped) == [], (where, rule_codes_in(dumped), dumped[:300])
    assert '"ruling"' not in dumped and '"rulings"' not in dumped, where


# ---- the names -------------------------------------------------------------------------------


def test_every_rule_name_is_the_desktops() -> None:
    for identifier, name in RULE_NAMES.items():
        assert rule_label(identifier).strip("“”") == name, identifier
        assert rule_name(identifier) == name
    # Every identifier the code uses has a name: the codes of the settings, the detector's rules
    # and every coded precedence entry.
    assert set(RULE_CODES.values()) <= set(RULE_NAMES)
    assert set(RULES) <= set(RULE_NAMES)
    for tiers in PRECEDENCE.values():
        for tier in tiers:
            for ruling in tier.rulings:
                assert ruling in RULE_NAMES or ruling in _UNCODED_TIER_ENTRIES, ruling
    assert {rule.name for rule in RULES.values()} <= set(RULE_NAMES.values())
    assert RULES["(ce)"].name == "Song only on a foreign edition"
    assert rule_name("Catalog genre") == "Catalog genre"


def test_the_code_scan_finds_what_it_must() -> None:
    assert rule_codes_in("a foreign edition (ce) wins") == ["(ce)"]
    assert rule_codes_in("follows ruling bw v1") == ["ruling bw"]
    assert rule_codes_in("(rule code dh)") == ["rule code dh"]
    assert rule_codes_in("held for a listen (A8)") == ["A8"]
    assert rule_codes_in("file(s) and library.ruling_impact.preview, Ruling Impact Preview") == []


# ---- the interfaces --------------------------------------------------------------------------


def test_no_catalog_description_carries_a_rule_code() -> None:
    for capability in _CAPABILITIES:
        _assert_no_codes(capability.summary, capability.name)
    for interaction in _DESKTOP_ONLY_INTERACTIONS:
        _assert_no_codes(f"{interaction.summary} {interaction.reason}", interaction.name)


def test_no_mcp_tool_description_or_schema_carries_a_rule_code() -> None:
    tools = interface_map.mcp_tools()
    for name, tool in tools.items():
        _assert_no_codes(tool.description or "", name)
        _assert_no_codes(tool.parameters or {}, f"{name} schema")
    properties = tools["library_ruling_impact_preview"].parameters["properties"]
    assert set(properties) == {"setting", "value", "question", "decided_by", "limit"}


def test_the_openapi_document_carries_no_rule_code() -> None:
    app = create_api_app(SimpleNamespace(), api_token="parity-test")  # type: ignore[arg-type]
    document = app.openapi()
    for path, methods in document["paths"].items():
        for method, spec in methods.items():
            _assert_no_codes(spec, f"{method} {path}")
    for name, schema in document["components"]["schemas"].items():
        _assert_no_codes(schema, name)
    request = document["components"]["schemas"]["RulingImpactPreviewRequest"]
    assert "ruling" not in request["properties"]


# ---- the results -----------------------------------------------------------------------------

_CONFLICT_SETTINGS: tuple[dict[str, Any], ...] = (
    {},
    # Winners the settings change.
    {
        "album_choice_edition_recording": "ruled_edition",
        "artist_name_release_billing": "plex_name",
        "album_choice_radio_edit_recording": "collection_any_take",
        "album_choice_long_version_lp": "twelve_inch",
        "approved_regional_twins": "original_edition",
        "album_choice_same_month_composer_soundtrack": "review",
        "album_choice_edition_only_release": "review",
    },
    # Rules another rule switches off (inert).
    {
        "album_choice_va_original_later_album": "keep_va_original",
        "album_choice_same_day_single_soundtrack": "artist_single",
        "album_choice_lead_single_before_soundtrack": "soundtrack",
        "album_choice_hits_collection_debut": "single",
        "album_choice_collection_new_recording": "next_album",
        "album_choice_film_composer_soundtrack_artist": "various_artists",
        "album_choice_near_match_mix": "own_release",
        "album_title_source": "release_group_title",
        "content_class_detection": "off",
        "content_grouping_shape": "shared_albums",
    },
    # A preferred spelling that names a billing form.
    {"artist_name_preferred_spellings": "Nilsson = Harry Nilsson"},
)


@pytest.mark.parametrize("changes", _CONFLICT_SETTINGS)
def test_the_conflicts_report_names_rules_never_codes(changes: dict[str, Any]) -> None:
    report = conflict_report(UserSettings(**changes))
    _assert_no_codes(report, f"settings.conflicts {sorted(changes)}")
    assert report["conflicts"]
    for conflict in report["conflicts"]:
        for rule in conflict["rules"]:
            assert set(rule) == {"rule", "setting", "value"}
            assert rule["rule"] in RULE_NAMES.values()
        assert conflict["winner"] is None or conflict["winner"] in RULE_NAMES.values()


def test_every_conflict_text_and_tier_reason_names_rules() -> None:
    pairs = (
        *rule_conflicts._PAIRS,
        *rule_conflicts._NINTH_SET_PAIRS,
        *rule_conflicts._CONTENT_PAIRS,
        *rule_conflicts._V0797A_PAIRS,
    )
    for pair in pairs:
        _assert_no_codes(pair.precedence, pair.id)
        _assert_no_codes(pair.example, pair.id)
        for changes in _CONFLICT_SETTINGS:
            _assert_no_codes(pair.resolution(UserSettings(**changes)), pair.id)
    for decision, tiers in PRECEDENCE.items():
        for tier in tiers:
            _assert_no_codes(tier.document(), f"{decision} {tier.name}")


def test_the_update_refusal_carries_no_code() -> None:
    check = check_update(
        UserSettings(),
        UserSettings(artist_name_preferred_spellings="98 Degrees = 98°\n98° = 98 Degrees"),
    )
    assert check.refused
    _assert_no_codes(check.refusal_message(), "refusal")
    _assert_no_codes(check.document(), "update check")


def test_the_evidence_and_audit_documents_name_the_rules() -> None:
    item = rule_conflict_evidence(
        rules=("(cv)", "A8"),
        winner="(cv)",
        summary="the AcoustID match's length agrees with the file",
        retrieved_at=datetime(2026, 11, 22, tzinfo=UTC),
    )
    _assert_no_codes(item.summary, "evidence")
    document = rule_conflict_document(rules=("(af)", "(bn)"), winner="(af)", summary="x")
    assert document["rules"] == ["Band's preferred spellings", "Orchestra in the album artist"]
    _assert_no_codes(document, "audit document")


def test_old_and_new_evidence_read_the_same_on_the_desktop() -> None:
    stored = "Rules (cg), Plex name disagreed; (cg) won by precedence: the billing stays"
    written = rule_conflict_evidence(
        rules=("(cg)", "Plex name"),
        winner="(cg)",
        summary="the billing stays",
        retrieved_at=datetime(2026, 11, 22, tzinfo=UTC),
    ).summary
    expected = (
        "Rules “Act billed shorter than Plex” and “Artist name spelling” disagreed; “Act billed "
        "shorter than Plex” won by precedence: the billing stays"
    )
    assert plain_rule_text(stored) == expected
    assert plain_rule_text(written) == expected
    # Names that hold ", " or " and " themselves are read whole.
    many = rule_conflict_evidence(
        rules=("(az)", "(bj)", "(al)"),
        winner="(az)",
        summary="x",
        retrieved_at=datetime(2026, 11, 22, tzinfo=UTC),
    ).summary
    assert plain_rule_text(many).startswith(
        "Rules “Single and hits collection, unorderable”, “Single and VA compilation, "
        "unorderable” and “Single and soundtrack the day cannot order” disagreed; “Single and "
        "hits collection, unorderable” won"
    )


def test_the_grouping_rows_name_their_rules() -> None:
    policy = GroupingPolicy()
    rows = plan_groupings(
        (
            GroupingInput("C:/clips/a.mp3", "clip", "Cinderella Story", "Caddyshack"),
            GroupingInput("C:/clips/b.mp3", "sound_bite", "Hello", None),
            GroupingInput("C:/clips/c.mp3", "personal", None, None),
        ),
        policy,
    )
    documents = [row.document() for row in rows]
    _assert_no_codes(documents, "groupings")
    assert all(set(document["rules"]) <= set(RULE_NAMES.values()) for document in documents)
    held = plan_groupings(
        (GroupingInput("C:/clips/d.mp3", "personal", None, None),),
        GroupingPolicy(personal="hold"),
    )
    _assert_no_codes([row.document() for row in held], "held grouping")


# ---- title repeats and the ruling impact, over a minimal database ----------------------------


@pytest.fixture
def engine() -> Iterator[Engine]:
    created = create_engine("sqlite://")
    with created.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE inventory_records (id INTEGER PRIMARY KEY, path TEXT, "
                "normalized_path TEXT, title TEXT, album TEXT, album_artist TEXT, artist TEXT, "
                "disc_number INTEGER, track_number INTEGER, status TEXT, filename TEXT)"
            )
        )
        connection.execute(text("CREATE TABLE scan_roots (path TEXT, recursive BOOLEAN)"))
        connection.execute(
            text("CREATE TABLE tranche_jobs (tranche_id TEXT PRIMARY KEY, name TEXT, status TEXT)")
        )
        connection.execute(
            text(
                "CREATE TABLE tranche_job_items (tranche_id TEXT, item_index INTEGER, path TEXT, "
                "current_path TEXT, state TEXT, outcome TEXT, decision TEXT, "
                "decision_document TEXT, updated_at TEXT)"
            )
        )
    yield created
    created.dispose()


def test_a_title_repeat_result_names_its_setting_and_rule(engine: Engine) -> None:
    with engine.begin() as connection:
        for number, track in enumerate((9, 11), start=1):
            path = f"C:/Dead/1977-05-08/d1t{track}.mp3"
            connection.execute(
                text(
                    "INSERT INTO inventory_records VALUES (:id, :path, :normalized, "
                    "'Saint Stephen', 'Cornell 1977-05-08', 'Grateful Dead', 'Grateful Dead', 1, "
                    ":track, 'identified', :filename)"
                ),
                {
                    "id": number,
                    "path": path,
                    "normalized": normalize_path(Path(path)),
                    "track": track,
                    "filename": Path(path).name,
                },
            )
    factory = sessionmaker(engine)
    audit = title_repeats.audit(factory)
    _assert_no_codes(audit, "title repeats audit")
    assert (audit["setting"], audit["rule"]) == ("title_repeat_suffix", "Repeated titles")
    assert audit["tranche_item_count"] == 1
    items: list[dict[str, Any]] = [
        {
            "index": index,
            "inventory_record_id": record,
            "current_path": f"C:/Dead/1977-05-08/d1t{track}.mp3",
            "decision": "values",
            "values": {"title": "Saint Stephen"},
        }
        for index, (record, track) in enumerate(((1, 9), (2, 11)))
    ]
    with Session(engine) as session:
        changes = title_repeats.number_rows(session, items)
    assert [change["numbered"] for change in changes] == ["Saint Stephen (2)"]
    assert items[1]["title_repeat"] == {
        "given": "Saint Stephen",
        "numbered": "Saint Stephen (2)",
        "setting": "title_repeat_suffix",
        "rule": "Repeated titles",
    }
    _assert_no_codes(items, "numbered rows")


def test_a_ruling_impact_over_an_older_coded_decision_returns_no_code(engine: Engine) -> None:
    legacy = {
        "path": "C:/Jet/Hey Kids.mp3",
        "decision": "candidate",
        "release_id": "r1",
        "note": "The first release under the recording rule.",
        "depends_on": [
            {
                "setting": "album_choice_edition_recording",
                "value": "recording_first_release",
                "ruling": "(ch)",
            },
            {"question": "Q7"},
        ],
    }
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO tranche_jobs VALUES ('t1', 'older', 'completed')"))
        connection.execute(
            text(
                "INSERT INTO tranche_job_items VALUES ('t1', 0, :path, :path, 'written', "
                "'written', 'candidate', :document, '2026-11-01T00:00:00')"
            ),
            {"path": legacy["path"], "document": json.dumps(legacy)},
        )
    with Session(engine) as session:
        impact = ruling_dependencies.impact(
            session,
            UserSettings(),
            setting="album_choice_edition_recording",
            value="ruled_edition",
            value_given=True,
        )
        with pytest.raises(TypeError):
            ruling_dependencies.impact(session, UserSettings(), ruling="(ch)")  # type: ignore[call-arg]
    assert impact["count"] == 1
    _assert_no_codes(impact, "ruling impact")
    (follow_up,) = impact["follow_up"]["items"]
    assert follow_up["depends_on"] == ["album_choice_edition_recording", "Q7"]
    # A stored decision read back names the rule.
    named = named_decision(legacy)
    assert named["depends_on"][0] == {
        "setting": "album_choice_edition_recording",
        "value": "recording_first_release",
        "rule": "Ruled edition with another recording",
    }
    _assert_no_codes(named, "stored decision")
    repeat = named_decision(
        {"title_repeat": {"given": "Jam", "numbered": "Jam (2)", "ruling": "(dh)"}}
    )
    assert repeat["title_repeat"] == {
        "given": "Jam",
        "numbered": "Jam (2)",
        "setting": "title_repeat_suffix",
        "rule": "Repeated titles",
    }
    assert named_decision({"note": "x"}) == {"note": "x"}


def test_a_dependency_on_a_legacy_code_resolves_to_its_setting_by_name() -> None:
    settings = UserSettings()
    entries = ruling_dependencies.normalize(
        {"depends_on": ["(ch)", "ch", "album_choice_edition_recording"]},
        note="Kept under (cl).",
        settings=settings,
        resolve=lambda _path: None,
    )
    _assert_no_codes(entries, "dependencies")
    assert {
        "setting": "album_write_original_frames",
        "value": "align",
        "rule": "Compilation frames on an album write",
    } in entries
