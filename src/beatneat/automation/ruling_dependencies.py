"""Ruling dependencies of reviewed decisions (0.7.96, part C: A5).

A reviewer may choose values other than the suggested defaults after rows have been written under
them, and rows can be decided by a deciding copy later found wrong (``decided_by_wrong``); without
a record every such row has to be found again by hand. A tranche item may now say what its
decision rests on:

- ``depends_on``: settings by key (``album_choice_edition_recording``) or open questions by
  any other text (``Q7``, ``group-39 Q12``);
- ``question``: the open question the row was decided under (a per-row field);
- ``decided_by``: the path of the copy whose decision this row copied (the contradictions
  audit's deciding copy).

A setting dependency records the setting's value when the decision was made, so ``impact`` can
tell which written rows a changed setting affects. Internally a rule code still resolves to the
setting it governs (``rule_conflicts.RULES``): a ``depends_on`` text such as ``(ch)`` or ``ch``
in an older document, and the codes a reviewer's note cites ("(cn)", "(bz)"), are recorded as
that setting with the rule's name (``rule``). No result carries a code (0.8.36): an entry names
the setting (``setting``, ``value``) and the rule (``rule``), and a follow-up document's
``depends_on`` lists setting keys.

``impact`` (``library.ruling_impact.preview``, read-only) lists the written rows (and the decided
rows nothing wrote: keeps and holds) of every tranche job that depend on a setting (with its new
value), a question or a deciding copy, and builds a follow-up tranche document of them, each row
with its original decision and a note saying why it is to be decided again.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.application.rule_conflicts import RULES
from beatneat.automation.serialization import jsonable
from beatneat.config import UserSettings

DEPENDENCY_KEYS: Final = frozenset({"depends_on", "question", "decided_by"})
MAX_DEPENDENCIES: Final = 16
_RULING_IN_NOTE: Final = re.compile(r"\(([a-z]{1,2})\)")
_RULING_CODE: Final = re.compile(r"\(?([a-z]{1,2})\)?")
_SECRET_FIELDS: Final = re.compile(r"(credential_ref|token_file|_token)$")
_FOLLOW_UP_KEYS: Final = (
    "release_id",
    "recording_id",
    "values",
    "locks",
    "cover",
    "label",
)
_CHUNK: Final = 500


def _clean(value: object, name: str, maximum: int) -> str:
    if not isinstance(value, str) or not " ".join(value.split()):
        raise ValueError(f"{name} must be a non-empty text.")
    cleaned = " ".join(value.split())
    if len(cleaned) > maximum:
        raise ValueError(f"{name} is at most {maximum} characters.")
    return cleaned


def _setting_entry(name: str, settings: UserSettings, rule: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"setting": name, "value": jsonable(getattr(settings, name))}
    if rule is not None:
        entry["rule"] = rule
    return entry


def dependency_entry(text_value: str, settings: UserSettings) -> dict[str, Any]:
    """One ``depends_on`` text as its stored entry: a setting or a question (a legacy rule code
    resolves to its setting, with the rule's name)."""

    if text_value in UserSettings.model_fields and not _SECRET_FIELDS.search(text_value):
        return _setting_entry(text_value, settings, None)
    code = _RULING_CODE.fullmatch(text_value)
    if code is not None:
        rule = RULES.get(f"({code.group(1)})")
        if rule is not None and rule.setting in UserSettings.model_fields:
            return _setting_entry(rule.setting, settings, rule.name)
    return {"question": text_value}


def normalize(
    raw: Mapping[str, Any],
    *,
    note: str | None,
    settings: UserSettings,
    resolve: Callable[[Path], tuple[int, str] | None],
) -> list[dict[str, Any]]:
    """A tranche item's dependencies (see the module); ``resolve`` maps a path to its track's
    inventory record id and current path (None: unknown). Raises ValueError on a bad item."""

    entries: list[dict[str, Any]] = []
    explicit = raw.get("depends_on")
    if explicit is not None:
        if (
            isinstance(explicit, str | bytes)
            or not isinstance(explicit, Sequence)
            or not 1 <= len(explicit) <= MAX_DEPENDENCIES
        ):
            raise ValueError(
                f"depends_on is a list of 1-{MAX_DEPENDENCIES} texts (setting keys, or questions "
                "such as Q7)."
            )
        entries.extend(
            dependency_entry(_clean(value, "a depends_on entry", 120), settings)
            for value in explicit
        )
    if raw.get("question") is not None:
        entries.append({"question": _clean(raw.get("question"), "question", 200)})
    if raw.get("decided_by") is not None:
        deciding = _clean(raw.get("decided_by"), "decided_by", 1_000)
        found = resolve(Path(deciding).expanduser().absolute())
        if found is None:
            raise ValueError(f"decided_by names no Library file: {deciding}")
        entries.append({"decided_by": {"path": found[1], "inventory_record_id": found[0]}})
    for code in _RULING_IN_NOTE.findall(note or ""):
        rule = RULES.get(f"({code})")
        if rule is not None and rule.setting in UserSettings.model_fields:
            entries.append(_setting_entry(rule.setting, settings, rule.name))
    unique: dict[str, dict[str, Any]] = {}
    for entry in entries:
        key = json.dumps(
            {name: value for name, value in entry.items() if name != "value"}, sort_keys=True
        )
        unique.setdefault(key, entry)
    if len(unique) > MAX_DEPENDENCIES * 2:
        raise ValueError("A decision depends on at most 32 settings and questions.")
    return list(unique.values())


def _matches(
    entry: Mapping[str, Any],
    *,
    setting: str | None,
    value: object,
    question: str | None,
    deciding_id: int | None,
) -> str | None:
    """Why ``entry`` makes its row affected, or None."""

    if setting is not None and entry.get("setting") == setting:
        recorded = entry.get("value")
        if recorded == value:
            return None
        return (
            f"{setting} is now {json.dumps(value)}; the row was decided under "
            f"{json.dumps(recorded)}"
        )
    if (
        question is not None
        and isinstance(entry.get("question"), str)
        and str(entry["question"]).casefold() == question.casefold()
    ):
        return f"the row was decided under the open question {entry['question']}"
    decided = entry.get("decided_by")
    if (
        deciding_id is not None
        and isinstance(decided, Mapping)
        and decided.get("inventory_record_id") == deciding_id
    ):
        return f"the row copied the decision of {decided.get('path')}"
    return None


def impact(
    session: Session,
    settings: UserSettings,
    *,
    setting: str | None = None,
    value: object = None,
    value_given: bool = False,
    question: str | None = None,
    decided_by: tuple[int, str] | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    """The decided rows of every tranche job that depend on the named setting (now ``value``,
    else its saved value: the setting names the rule), question or deciding copy, and a
    follow-up document."""

    named = sum(item is not None for item in (setting, question, decided_by))
    if named != 1:
        raise ValueError("Name one of setting, question or decided_by.")
    if not 1 <= limit <= 5_000:
        raise ValueError("limit is 1-5000.")
    if setting is not None:
        if setting not in UserSettings.model_fields or _SECRET_FIELDS.search(setting):
            raise ValueError(f"Unknown setting: {setting}")
        if value_given:
            # The value the reviewer is about to choose: validated as the setting takes it.
            value = jsonable(getattr(UserSettings.model_validate({setting: value}), setting))
        else:
            value = jsonable(getattr(settings, setting))
    clean_question = None if question is None else " ".join(question.split())
    deciding_id = None if decided_by is None else decided_by[0]
    rows: list[dict[str, Any]] = []
    scanned = 0
    offset = 0
    while True:
        batch = session.execute(
            text(
                "SELECT j.tranche_id, j.name, j.status, i.item_index, i.path, i.current_path, "
                "i.state, i.outcome, i.decision, i.decision_document, i.updated_at "
                "FROM tranche_job_items i JOIN tranche_jobs j ON j.tranche_id = i.tranche_id "
                "WHERE i.decision_document LIKE '%\"depends_on\"%' "
                "AND i.state IN ('written', 'not_written') "
                "ORDER BY i.updated_at, i.tranche_id, i.item_index LIMIT :limit OFFSET :offset"
            ),
            {"limit": _CHUNK, "offset": offset},
        ).all()
        if not batch:
            break
        offset += len(batch)
        for row in batch:
            scanned += 1
            try:
                document = json.loads(str(row[9]))
            except ValueError:
                continue
            reasons = [
                reason
                for entry in document.get("depends_on") or []
                if isinstance(entry, Mapping)
                and (
                    reason := _matches(
                        entry,
                        setting=setting,
                        value=value,
                        question=clean_question,
                        deciding_id=deciding_id,
                    )
                )
                is not None
            ]
            if not reasons:
                continue
            rows.append(
                {
                    "tranche_id": str(row[0]),
                    "tranche_name": row[1],
                    "tranche_status": row[2],
                    "index": int(row[3]),
                    "path": row[4],
                    "current_path": row[5] or row[4],
                    "state": row[6],
                    "outcome": row[7],
                    "decision": row[8],
                    "reasons": reasons,
                    "document": document,
                }
            )
    listed = rows[:limit]
    subject = (
        f"{setting}={json.dumps(value)}"
        if setting is not None
        else clean_question
        if clean_question is not None
        else f"decided by {None if decided_by is None else decided_by[1]}"
    )
    follow_up = [_follow_up_item(row, subject) for row in listed]
    return {
        "subject": {
            "setting": setting,
            "value": value if setting is not None else None,
            "question": clean_question,
            "decided_by": None if decided_by is None else decided_by[1],
        },
        "rows": [{key: value for key, value in row.items() if key != "document"} for row in listed],
        "count": len(rows),
        "scanned_count": scanned,
        "truncated": len(rows) > len(listed),
        "follow_up": {
            "name": f"ruling-impact {subject}"[:100],
            "items": follow_up,
            "note": (
                "Each row keeps its original decision and says why it is to be decided "
                "again; edit the decisions (research the rows first when the rule changes "
                "the album choice), then preview the document in the tranche preview."
            ),
        },
        "next_step": (
            {"operation": "library.tranche.preview", "arguments": {"items": follow_up}}
            if follow_up
            else None
        ),
        "media_changed": False,
        "database_changed": False,
    }


def _follow_up_item(row: Mapping[str, Any], subject: str) -> dict[str, Any]:
    document: Mapping[str, Any] = row["document"]
    item: dict[str, Any] = {
        "path": str(row["current_path"]),
        "decision": str(row["decision"]),
    }
    for key in _FOLLOW_UP_KEYS:
        if document.get(key) is not None:
            item[key] = document[key]
    original = str(document.get("note") or "")
    item["note"] = (f"Re-decide ({subject}): {'; '.join(row['reasons'])}. Was: {original}")[:500]
    depends: list[str] = []
    for entry in document.get("depends_on") or []:
        if not isinstance(entry, Mapping):
            continue
        if isinstance(entry.get("setting"), str):
            # A setting key, also for an entry an older version recorded with a rule code.
            depends.append(str(entry["setting"]))
        elif isinstance(entry.get("question"), str):
            depends.append(str(entry["question"]))
        elif isinstance(entry.get("decided_by"), Mapping):
            item["decided_by"] = str(entry["decided_by"].get("path"))
    if depends:
        item["depends_on"] = list(dict.fromkeys(depends))[:MAX_DEPENDENCIES]
    return item
