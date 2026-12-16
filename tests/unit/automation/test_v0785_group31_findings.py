"""0.7.85: tool findings of a proposal review.

* #58 Tennessee Ernie Ford "Rock of Ages" (file "... - Rock Of Ages With The Jordanaires.mp3",
  research's proposal "Rock of Ages" on Hymns, 1956, at the file's length): Full Auto held it as
  "file name and tags name different songs"; a title that only adds a performer credit after the
  song's name is the same song when the length fits.
* #92 The Osborne Brothers "Rocky Top" (the 1967 recording): the lead was "From Rocky Top to
  Muddy Bottom" (1977), a collection of re-recordings marked "proposal is not a recording the
  fingerprint names"; like the catalog route since 0.7.83, the full and album routes now leave
  such an album for Review (``full_auto_fingerprint_disagrees_release``).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.automation.test_v0783_held_rereview_findings import (
    _RADIO_EDIT,
    _candidate,
    _record,
    _refused,
    _set,
    _summary,
)

import beatneat.automation.service as automation_module
from beatneat.application.proposal_quality import (
    filename_tags_name_different_songs,
    titles_differ_by_performer_credit,
)
from beatneat.application.release_policy import FINGERPRINT_DISAGREES_MARKER
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings


def test_58_a_performer_credit_after_the_title_names_the_same_song() -> None:
    assert titles_differ_by_performer_credit("Rock of Ages With the Jordanaires", "Rock of Ages")
    assert titles_differ_by_performer_credit("Make Me Better (featuring Ne-Yo)", "Make Me Better")
    assert titles_differ_by_performer_credit("In the Mood and His Orchestra", "In the Mood")
    # A song whose name holds "with" is another song than its first word.
    assert not titles_differ_by_performer_credit("Dancing With Myself", "Dancing")
    assert not titles_differ_by_performer_credit("Heal the World", "We Are the World")
    assert not filename_tags_name_different_songs(
        "Rock of Ages With the Jordanaires", "Rock of Ages"
    )
    assert not filename_tags_name_different_songs(
        "Rock of Ages", "Rock Of Ages With The Jordanaires"
    )
    # Only when the file's length fits the proposal's recording.
    assert filename_tags_name_different_songs(
        "Rock of Ages With the Jordanaires", "Rock of Ages", material_duration_anomaly=True
    )
    assert filename_tags_name_different_songs("We Are The World", "Heal the World")


def test_58_full_auto_no_longer_declines_the_jordanaires_credit() -> None:
    decline = automation_module._full_auto_filename_tags_decline(
        Path("M:/Music/Main Library/Unknown Artist/Tennessee Ernie Ford - Rock of Ages.mp3"),
        tag_title="Rock of Ages With the Jordanaires",
        tag_artist="Tennessee Ernie Ford",
        candidate=_candidate(
            _summary(),
            title="Rock of Ages",
            artist="Tennessee Ernie Ford",
            album="Hymns",
            original_release_date="1956",
        ),
    )
    assert decline is None


# Row #92's lead: canonical album context of another recording, the fingerprint disagrees.
_ROCKY_TOP = _summary(
    "exact original-era catalog album track verified v1",
    FINGERPRINT_DISAGREES_MARKER,
)


def test_92_the_evidence_gate_holds_an_album_the_fingerprint_disputes() -> None:
    gate = AutomationService._full_auto_evidence_gate
    settings = UserSettings()
    rocky_top = SimpleNamespace(
        title="Rocky Top", duration_seconds=156.0, fingerprint_duration_seconds=156.0
    )
    collection = _candidate(
        _ROCKY_TOP,
        title="Rocky Top",
        artist="The Osborne Brothers",
        album="From Rocky Top to Muddy Bottom: The Songs of Boudleaux & Felice Bryant",
        original_release_date="1977",
    )
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        gate(rocky_top, collection, settings, lock_album=False)
    assert held.value.classification == {"reason": "fingerprint_disagrees_release"}
    # The identity route keeps the album; "allow" writes it as before 0.7.85.
    gate(rocky_top, collection, settings, lock_album=True)
    gate(
        rocky_top,
        collection,
        settings.model_copy(update={"full_auto_fingerprint_disagrees_release": "allow"}),
        lock_album=False,
    )
    # An edit's own recording takes its album (as on the catalog route).
    edit = _candidate(_RADIO_EDIT, title="Rocky Top", artist="The Osborne Brothers")
    gate(rocky_top, edit, settings, lock_album=False)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0785-group31")
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        yield opened
    finally:
        opened.close()


def test_92_an_automatic_approval_of_the_disputed_album_is_refused(
    service: AutomationService,
) -> None:
    path = _record(service, duration_seconds=156.0, fingerprint_duration_seconds=156.0)
    candidate_id = _set(service, query_summary=_ROCKY_TOP)

    assert _refused(service, path, candidate_id)["reason"] == "fingerprint_disagrees_release"
    # The identity route and a reviewer's approval are not held.
    assert service.approve(path, candidate_id, decision_origin="full_auto", lock_album=True)[
        "approved"
    ]
    assert service.approve(path, candidate_id)["approved"]


def test_15_a_promotional_month_is_not_the_soundtracks_date() -> None:
    """Pearl Jam "Hard to Imagine": MusicBrainz dates "Music From Chicago Cab" 1998-07 (a
    promotional issue); its official editions are Belgium "1998" and the US 1998-08-25. The
    year-only Belgian edition no longer hides the promotional month (ruling x)."""

    from tests.unit.application.test_v0732_official_first_release import _release

    from beatneat.application.release_policy import (
        official_date_unverified_groups,
        with_official_first_release_dates,
    )

    group = "2dcd004f-3fbf-30bc-969b-38cfdf884f54"
    releases = (
        _release("be", "Music From Chicago Cab", "1998", group=group, group_date="1998-07",
                 artist="Various Artists", country="BE", secondary=("Soundtrack",)),
        _release("us", "Music From Chicago Cab", "1998-08-25", group=group,
                 group_date="1998-07", artist="Various Artists", secondary=("Soundtrack",)),
    )  # fmt: skip
    assert official_date_unverified_groups(releases, recording_artist="Pearl Jam") == (group,)
    dated = with_official_first_release_dates(releases, {group: "1998-08-25"})
    assert {release.release_group_first_release_date for release in dated} == {"1998-08-25"}
    # A group an edition dates to its month stays MusicBrainz's.
    confirmed = (
        *releases,
        _release("uk", "Music From Chicago Cab", "1998-07-20", group=group,
                 group_date="1998-07", artist="Various Artists", country="GB",
                 secondary=("Soundtrack",)),
    )  # fmt: skip
    assert official_date_unverified_groups(confirmed, recording_artist="Pearl Jam") == ()
    # Only year-only editions: nothing refutes the month.
    year_only = (releases[0],)
    assert official_date_unverified_groups(year_only, recording_artist="Pearl Jam") == ()
