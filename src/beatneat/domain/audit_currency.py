"""Whether a saved audio-integrity verdict is today's (0.8.63: one notion for the whole app).

The integrity audit (``application/audio_integrity``) saves each file's verdict with the audit
version that judged it (``audio_integrity_version``). A newer audit judges some files again: an
older one called MPEG Layer II under an .mp3 name "No MPEG audio header found near the start",
and an M4A whose media-data size still counts a stripped video track "The MP4 container is
truncated"; today's audit reads both correctly. :func:`audit_version_current` says which saved
verdicts today's audit still stands behind (most older verdicts: nothing they say changed).

A saved verdict it does not stand behind is **outdated**: :func:`effective_integrity_state`
gives it the state :data:`OUTDATED_STATE` instead of its saved ``pass``, ``attention`` or
``fail``. The app shows it as "Checked by an older version: check again", never as Damaged or
Pass; it counts apart from current damage; decisions treat it as unknown. The saved row is not
changed: only a new audit replaces it (the "check these again" job,
``automation/integrity_recheck_runs``, or any integrity audit).

``db/repositories.audit_current_expression`` is this rule in SQL, with the same constants; a
parity test keeps the two equal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from beatneat.domain.duration import (
    DURATION_MISMATCH_CODE,
    duration_mismatch,
    header_duration_is_unreliable,
)
from beatneat.domain.unreadable_audio import FINDING_KINDS

# 0.7.85 (v5): a length counted from the stream's frames (the header gave only an estimate,
# ``audio/mpeg_duration``) settles the length: fpcalc's estimate that disagrees with it is no
# damage (``fingerprint_duration_estimate``, attention). A v4 audit of a file whose length was
# not counted stays current (``audit_version_current``).
# 0.7.92 (v6): a file whose decoded audio runs materially longer than its header
# is reported ``duration_mismatch`` (damaged or concatenated, fail). A v5 audit (or a v4 audit
# current under 0.7.85's rule) stays current unless the file's stored lengths show the mismatch.
# 0.8.x (unreleased): v7 tells an MP4 whose mdat header declares more than the file holds but
# whose audio samples are all present (a note) from a truncated copy (damage); a v6 audit stays
# current unless it reported the MP4 structure invalid.
# 0.8.x (unreleased, part D; v8): an MP3 whose frames are complete but whose header gives readers
# a wrong length, no length, no bit rate or a wrong sample rate is reported
# ``duration_header_wrong`` (fail, repairable like a truncated final frame) instead of the
# findings the wrong header caused (a fingerprint-duration mismatch measured against fpcalc's
# estimate of the same header, a missing length or bit rate, an unusual sample rate). A v7 (or
# older current) audit stays current unless its stored lengths or findings show such a header.
# 0.8.x (unreleased; part Y, v9): a file whose audio cannot be read is never rated Pass: fail
# findings ``drm_protected`` (Windows Media DRM or a FairPlay-protected MP4), ``audio_all_zero``
# (frames whose audio bytes are zero, or decoded digital silence), ``not_audio`` (text, a program,
# a database or unknown data behind an MP3's tags) and ``mostly_undecodable`` (under half of the
# length decodes), from the bounded samples and from the kind the fingerprint service recorded
# with a failure (``fingerprint_failure_kind``, migration 0090). An older audit stays current
# unless the record's failure kind is missing from its findings or its findings name what v9
# judges again (``mpeg_header_missing``, ``asf_drm_protected``).
AUDIT_VERSION: Final = "media-structural-v9"
V8_AUDIT_VERSION: Final = "media-structural-v8"
V7_AUDIT_VERSION: Final = "media-structural-v7"
V6_AUDIT_VERSION: Final = "media-structural-v6"
V5_AUDIT_VERSION: Final = "media-structural-v5"
V4_AUDIT_VERSION: Final = "media-structural-v4"

# 0.8.x (part D): the stored findings a wrong MP3 header produces before the v8 audit.
HEADER_CAUSED_CODES: Final[tuple[str, ...]] = (
    "duration_missing",
    "bitrate_missing",
    "fingerprint_duration_mismatch",
    "fingerprint_duration_estimate",
    DURATION_MISMATCH_CODE,
    "unusual_sample_rate",
)
# 0.8.x (unreleased; part Y): the stored findings the v9 audit judges again.
V9_JUDGED_CODES: Final[tuple[str, ...]] = ("mpeg_header_missing", "asf_drm_protected")
# 0.8.x (unreleased): the stored finding the v7 audit judges by the audio samples.
MP4_STRUCTURE_CODE: Final = "mp4_structure_invalid"

# 0.8.63: the states a saved verdict has, and the state the app gives one today's audit does not
# stand behind. ``outdated`` is never stored.
AUDITED_STATES: Final = frozenset({"pass", "attention", "fail"})
OUTDATED_STATE: Final = "outdated"
# The inventory columns the rule reads (a SQL read of a saved verdict selects them all).
CURRENCY_FIELDS: Final[tuple[str, ...]] = (
    "audio_integrity_state",
    "audio_integrity_findings",
    "audio_integrity_version",
    "header_duration_seconds",
    "duration_seconds",
    "fingerprint_duration_seconds",
    "fingerprint_failure_kind",
)


def audit_version_current(
    version: str | None,
    header_duration_seconds: float | None,
    *,
    duration_seconds: float | None = None,
    decoded_seconds: float | None = None,
    findings: object = None,
    fingerprint_failure_kind: str | None = None,
) -> bool:
    """Whether a stored audit of ``version`` is today's (0.7.85: a v4 audit stays current for a
    file whose length was not counted from its frames; nothing it says changed). 0.7.92: a v5 (or
    such a v4) audit stays current unless the stored lengths (``duration_seconds``, the decoded
    ``decoded_seconds``) show a duration mismatch the v6 audit reports. 0.8.x (unreleased): a v6
    audit stays current unless its stored ``findings`` report ``mp4_structure_invalid``, which v7
    judges by the audio samples. 0.8.x (unreleased; part Y): no audit is current while the
    record's ``fingerprint_failure_kind`` names a finding its findings lack; a v8 (or older
    current) audit is not current when it reported ``mpeg_header_missing`` or
    ``asf_drm_protected``, which v9 judges as not audio or copy-protected."""

    text = str(findings or "")
    if fingerprint_failure_kind in FINDING_KINDS and f'"{fingerprint_failure_kind}"' not in text:
        return False
    if version == AUDIT_VERSION:
        return True
    if any(f'"{code}"' in text for code in V9_JUDGED_CODES):
        return False
    if _header_affected(header_duration_seconds, duration_seconds, text):
        return False
    if version in {V8_AUDIT_VERSION, V7_AUDIT_VERSION}:
        return True
    if version == V6_AUDIT_VERSION:
        return MP4_STRUCTURE_CODE not in text
    if MP4_STRUCTURE_CODE in text:
        return False
    older = version == V5_AUDIT_VERSION or (
        version == V4_AUDIT_VERSION and header_duration_seconds is None
    )
    return older and not duration_mismatch(
        duration_seconds, decoded_seconds, header_estimate=header_duration_seconds
    )


def _header_affected(
    header_duration_seconds: float | None, duration_seconds: float | None, text: str
) -> bool:
    """Whether an older audit may have judged a wrong MP3 header (the v8 audit says so)."""

    return header_duration_is_unreliable(header_duration_seconds, duration_seconds) or any(
        f'"{code}"' in text for code in HEADER_CAUSED_CODES
    )


def _field(source: object, name: str) -> object:
    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def saved_verdict_current(source: object) -> bool:
    """Whether today's audit stands behind ``source``'s saved verdict: an inventory record, an
    ORM row, a SQL row or a mapping with the :data:`CURRENCY_FIELDS`. A file that was never
    audited has no verdict to be outdated (True)."""

    if _field(source, "audio_integrity_state") not in AUDITED_STATES:
        return True
    return audit_version_current(
        _text(_field(source, "audio_integrity_version")),
        _number(_field(source, "header_duration_seconds")),
        duration_seconds=_number(_field(source, "duration_seconds")),
        decoded_seconds=_number(_field(source, "fingerprint_duration_seconds")),
        findings=_field(source, "audio_integrity_findings"),
        fingerprint_failure_kind=_text(_field(source, "fingerprint_failure_kind")),
    )


def effective_integrity_state(source: object) -> str | None:
    """The saved verdict's state as the app uses it: :data:`OUTDATED_STATE` when today's audit
    does not stand behind it (see the module), else the saved state."""

    state = _field(source, "audio_integrity_state")
    if state in AUDITED_STATES and not saved_verdict_current(source):
        return OUTDATED_STATE
    return state if isinstance(state, str) else None


def effective_verdict(source: object) -> tuple[str | None, str | None]:
    """``(effective state, saved findings)``: what a planner's damaged-source rule reads."""

    findings = _field(source, "audio_integrity_findings")
    return effective_integrity_state(source), findings if isinstance(findings, str) else None


__all__ = [
    "AUDITED_STATES",
    "AUDIT_VERSION",
    "CURRENCY_FIELDS",
    "HEADER_CAUSED_CODES",
    "MP4_STRUCTURE_CODE",
    "OUTDATED_STATE",
    "V4_AUDIT_VERSION",
    "V5_AUDIT_VERSION",
    "V6_AUDIT_VERSION",
    "V7_AUDIT_VERSION",
    "V8_AUDIT_VERSION",
    "V9_JUDGED_CODES",
    "audit_version_current",
    "effective_integrity_state",
    "effective_verdict",
    "saved_verdict_current",
]
