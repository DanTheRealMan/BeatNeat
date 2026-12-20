"""0.7.95, ruling (cg): an act a release bills by a shorter name than its Plex artist
keeps that billing ("Nilsson" on Nilsson Schmilsson; Plex: "Harry Nilsson").

The pure parts: which names are billing forms (``spelling_splits.is_billing_form``), the credit an
approval writes (``credit_spelling.library_credit_spelling`` with ``keep_billing``) and the Plex
artist repair's relation (``plex_artist_repair.title_relation`` / ``classify``: ``billing`` is ok
under ``release_credit``). The audits and Plex sync are covered by their own tests (0.7.93 live
spelling split, 0.7.62 repair settings) updated for this ruling.
"""

from __future__ import annotations

import pytest

from beatneat.application.credit_spelling import (
    LibraryArtistSpellings,
    library_credit_spelling,
)
from beatneat.domain.plex_artist_repair import (
    IdentityRef,
    ItemFacts,
    RepairSettings,
    TrackFact,
    classify,
    title_relation,
)
from beatneat.domain.spelling_splits import is_billing_form


@pytest.mark.parametrize(
    ("short", "long", "credited", "expected"),
    [
        ("Nilsson", "Harry Nilsson", False, True),  # surname billing, always
        ("Nilsson", "Harry Edward Nilsson", False, True),
        ("Janet", "Janet Jackson", False, False),  # first-name billing needs a credit
        ("Janet", "Janet Jackson", True, True),
        ("Jimi Hendrix", "The Jimi Hendrix Experience", False, False),
        ("Simon", "Simon & Garfunkel", True, False),  # never a joint credit
        ("Nilsson", "Nilsson & Lennon", True, False),
        ("Bo", "Bo Diddley", True, False),  # a name of three letters or fewer bills nobody
        ("Harry Nilsson", "Nilsson", True, False),  # the longer name is no billing form
        ("Nilsson", "Nilsson", True, False),
        (None, "Harry Nilsson", True, False),
    ],
)
def test_billing_forms(short: str | None, long: str, credited: bool, expected: bool) -> None:
    assert is_billing_form(short, long, credited_as=credited) is expected


def test_an_approval_keeps_the_release_billing() -> None:
    spellings = LibraryArtistSpellings.of(artists=["Harry Nilsson"] * 5)

    def aliases(_name: str) -> list[str]:
        return ["Harry Nilsson"]

    kept = library_credit_spelling("Nilsson", spellings, aliases=aliases, keep_billing=True)
    assert kept is not None and (kept.value, kept.source) == ("Nilsson", None)
    plex = library_credit_spelling("Nilsson", spellings, aliases=aliases, keep_billing=False)
    assert plex is not None and (plex.value, plex.source) == ("Harry Nilsson", "alias")
    # A credit naming another spelling of the same name (no billing form) still converges.
    other = library_credit_spelling("Harry  Nilsson", spellings, aliases=aliases, keep_billing=True)
    assert other is not None and other.value == "Harry Nilsson"


def _item(*values: str) -> ItemFacts:
    return ItemFacts(
        rating_key="900",
        title="Harry Nilsson",
        guid="plex://artist/nilsson",
        tracks=tuple(
            TrackFact(rating_key=f"{index}", path=f"M:/n/{index}.mp3", identity="nilsson", value=v)
            for index, v in enumerate(values)
        ),
    )


def test_the_plex_artist_repair_calls_a_billing_item_ok() -> None:
    identity = IdentityRef(key="nilsson", canonical="Nilsson")
    assert title_relation("Harry Nilsson", identity, ["Nilsson"], release_billing=True) == "billing"
    assert title_relation("Harry Nilsson", identity, ["Nilsson"], release_billing=False) != (
        "billing"
    )
    identities = {"nilsson": identity}
    billed = classify(_item("Nilsson", "Nilsson"), identities, release_billing=True)
    assert (billed.item_class, billed.reason) == ("ok", "billing")
    plex_name = classify(_item("Nilsson", "Nilsson"), identities, release_billing=False)
    assert plex_name.item_class != "ok"
    assert RepairSettings().document()["artist_name_release_billing"] == "release_credit"
    assert (
        RepairSettings(release_billing=False).document()["artist_name_release_billing"]
        == "plex_name"
    )
