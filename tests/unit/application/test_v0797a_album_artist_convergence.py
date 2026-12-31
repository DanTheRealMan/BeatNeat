"""0.7.97 part A: album-artist convergence within one act, in the preferred spelling
order, naming its rule.

Example: the (cl) frames rewrite skipped 191 files whose write would change the
album artist (MC Hammer's "Too Legit to Quit" with "hammer" copies;
Brandy and Monica's "Never Say Never" beside Brandy's and Romeo Void's; Bryan Adams's "All for
Love" beside Timmy T's), and earlier tranche writes changed decided album artists 16 times. Pure
functions on synthetic spellings.
"""

from __future__ import annotations

import unicodedata
from collections import Counter

import pytest

from beatneat.application.album_spelling import (
    RULE_AUTHORITY,
    RULE_BILLING,
    RULE_LIBRARY_MAJORITY,
    RULE_OVERRIDE,
    RULE_PREFERRED,
    library_album_spelling,
    owner_order_spelling,
    related_acts,
    same_act,
)
from beatneat.automation.stale_frames_operations import planned_other_change
from beatneat.domain.artist_names import PreferredSpellings


def _aliases(*groups: tuple[str, ...]):  # type: ignore[no-untyped-def]
    group_of = {name.casefold(): index for index, group in enumerate(groups) for name in group}

    def same(left: str, right: str) -> bool:
        first = group_of.get(left.casefold())
        return first is not None and first == group_of.get(right.casefold())

    return same


def test_one_act_is_one_spelling_key_or_one_musicbrainz_artist() -> None:
    hammer = _aliases(("MC Hammer", "Hammer"))
    assert same_act("The Go\u2010Go\u2019s", "Go\u2010Go\u2019s")
    assert same_act("Goo Goo Dolls", "The Goo Goo Dolls")
    assert not same_act("MC Hammer", "hammer")
    assert same_act("MC Hammer", "hammer", same_artist=hammer)
    assert not same_act("Brandy and Monica", "Brandy", same_artist=hammer)
    assert not same_act("The Velvet Underground", "The Velvet Underground & Nico")
    assert not same_act("Bryan Adams", "Timmy T")


def test_related_album_credits_reuse_each_names_normalized_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    normalize = unicodedata.normalize
    calls: Counter[str] = Counter()

    def counted(form: str, value: str) -> str:
        calls[form] += 1
        return normalize(form, value)

    monkeypatch.setattr(unicodedata, "normalize", counted)
    for _ in range(25):
        assert related_acts("Éveline at Copper Pond", "Éveline at Copper Pond and Orchestra")
    assert calls == {"NFC": 2, "NFKD": 2}


def test_billing_forms_reuse_the_words_of_an_act_in_multiple_credits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.domain import spelling_splits

    original = spelling_splits._folded_words
    calls: list[str] = []

    def counted(value: str) -> str:
        calls.append(value)
        return original(value)

    monkeypatch.setattr(spelling_splits, "_folded_words", counted)
    assert spelling_splits.is_billing_form("Merrow", "Celia Merrow")
    assert spelling_splits.is_billing_form("Merrow", "Ned Merrow")
    assert not spelling_splits.is_billing_form("Merrow", "Merrow")
    assert calls == ["Merrow", "Celia Merrow", "Ned Merrow"]


def _peers(*pairs: tuple[str, str, int]) -> Counter[tuple[str, str]]:
    return Counter({(album, artist): count for album, artist, count in pairs})


def test_same_act_scope_never_crosses_acts_on_a_shared_album_title() -> None:
    brandy = _peers(
        ("Never Say Never", "Brandy", 6),
        ("Never Say Never", "Brandy and Monica", 3),
        ("Never Say Never", "Romeo Void", 2),
    )
    old = library_album_spelling("Never Say Never", "Brandy and Monica", brandy, source="album_key")
    new = library_album_spelling(
        "Never Say Never",
        "Brandy and Monica",
        brandy,
        source="album_key",
        act_filter=lambda peer, own: same_act(peer, own),
    )
    assert (old.album_artist, old.rule) == ("Brandy", RULE_LIBRARY_MAJORITY)
    assert new.album_artist == "Brandy and Monica" and new.rule is None
    velvet = _peers(("The Velvet Underground & Nico", "The Velvet Underground & Nico", 5))
    kept = library_album_spelling(
        "The Velvet Underground & Nico",
        "The Velvet Underground",
        velvet,
        source="album_key",
        act_filter=lambda peer, own: same_act(peer, own),
    )
    assert kept.album_artist == "The Velvet Underground"


def test_the_owner_order_decides_not_the_majority() -> None:
    hammer = _aliases(("MC Hammer", "Hammer", "hammer"))
    peers = _peers(("Too Legit to Quit", "hammer", 2))
    majority = library_album_spelling(
        "Too Legit to Quit",
        "MC Hammer",
        peers,
        source="album_key",
        act_filter=lambda peer, own: same_act(peer, own, same_artist=hammer),
    )
    assert (majority.album_artist, majority.rule) == ("hammer", RULE_LIBRARY_MAJORITY)

    def plex(key: str) -> str | None:
        return {"mchammer": "MC Hammer"}.get(key)

    ordered = library_album_spelling(
        "Too Legit to Quit",
        "MC Hammer",
        peers,
        source="album_key",
        act_filter=lambda peer, own: same_act(peer, own, same_artist=hammer),
        owner_spelling=lambda value, names: owner_order_spelling(value, names, authority=plex),
    )
    assert ordered.album_artist == "MC Hammer" and ordered.rule is None
    silent = library_album_spelling(
        "Too Legit to Quit",
        "MC Hammer",
        peers,
        source="album_key",
        act_filter=lambda peer, own: same_act(peer, own, same_artist=hammer),
        owner_spelling=lambda value, names: owner_order_spelling(value, names),
    )
    assert silent.album_artist == "MC Hammer", "no rule names a spelling: the value stays"


def test_the_owner_order_is_your_pick_preferred_billing_then_plex_name() -> None:
    names = ["98 Degrees", "98\u00b0"]
    preferred = PreferredSpellings.of([("98 Degrees", "98\u00b0")])
    assert owner_order_spelling("98 Degrees", names[1:], preferred=preferred) == (
        "98\u00b0",
        RULE_PREFERRED,
    )
    # 0.9.10: your own pick of either spelling comes before the band's list.
    assert owner_order_spelling(
        "98\u00b0", [], preferred=preferred, override={"98degrees": "98 Degrees"}.get
    ) == ("98 Degrees", RULE_OVERRIDE)
    assert owner_order_spelling(
        "Goo Goo Dolls",
        ["The Goo Goo Dolls"],
        override=lambda key: "The Goo Goo Dolls" if key == "googoodolls" else None,
        authority=lambda key: "Goo Goo Dolls",
    ) == ("The Goo Goo Dolls", RULE_OVERRIDE)
    assert owner_order_spelling(
        "Harry Nilsson",
        ["Nilsson"],
        release_credit="Nilsson",
        keep_billing=True,
        authority=lambda key: "Harry Nilsson" if key == "harrynilsson" else None,
    ) == ("Nilsson", RULE_BILLING)
    assert owner_order_spelling(
        "Go\u2010Go\u2019s",
        ["The Go\u2010Go\u2019s"],
        authority=lambda key: "The Go-Go's",
    ) == ("The Go-Go's", RULE_AUTHORITY)
    assert owner_order_spelling("Bryan Adams", ["Timmy T"]) is None


def test_a_skip_names_the_value_apply_would_write() -> None:
    from pathlib import Path

    source = Path("C:/Music/MC Hammer - Too Legit to Quit.mp3")
    preview = {
        "target_path": str(source),
        "manifest": {
            "managed_values": {
                "title": "Too Legit to Quit",
                "artist": "MC Hammer",
                "album": "Too Legit to Quit",
                "album_artist": "hammer",
                "date": "1991",
                "album_frames": {"original_date": "1991"},
            }
        },
        "value_convergence": {"album_artist": {"rule": "album_spelling: library_majority"}},
    }
    record = {
        "title": "Too Legit to Quit",
        "artist": "MC Hammer",
        "album": "Too Legit to Quit",
        "album_artist": "MC Hammer",
        "date": "1991",
    }
    change = planned_other_change(preview, record, source)
    assert change is not None
    assert change["field"] == "album_artist"
    assert (change["current"], change["written"]) == ("MC Hammer", "hammer")
    assert change["rule"] == "album_spelling: library_majority"
    assert change["reason"] == "other_change: album_artist ('MC Hammer' -> 'hammer')"
    aligned = planned_other_change(
        {**preview, "manifest": {"managed_values": {**record, "album_frames": {"x": 1}}}},
        record,
        source,
    )
    assert aligned is None
    no_plan = planned_other_change(
        {**preview, "manifest": {"managed_values": dict(record)}}, record, source
    )
    assert no_plan == {"reason": "no_album_frame_plan", "field": None}
