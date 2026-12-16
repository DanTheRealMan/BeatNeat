"""0.7.46: the artist-name model - identities, canonical spellings and variant classes.

Synthetic spellings shaped like a real library's: the model keeps
orchestra and band credits, duets and distinct MusicBrainz artists apart, sends aliases, typos
and diacritics to review, folds featured album-artist credits into the primary act, and plans
only auto-safe and featured changes for a plain unification.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence

from beatneat.application.artist_names import (
    AliasGraph,
    LibraryRow,
    LibrarySpellings,
    ResearchEvidence,
    alias_graph_key,
    build_model,
    plan_file,
)
from beatneat.db.artist_name_repository import AuthorityEntry
from beatneat.domain.artist_names import PlexArtistItem, artist_spelling_key

DOT = "\u2024"
SLASH = "\u2044"
HYPHEN = "\u2010"
EN_DASH = "\u2013"
BTO = f"Bachman{EN_DASH}Turner Overdrive"


def _library(rows: Sequence[tuple[str | None, str | None, int]]) -> LibrarySpellings:
    """(artist, album artist, file count) rows -> the model's library input."""

    library_rows: list[LibraryRow] = []
    counts: dict[str, Counter[str]] = {"artist": Counter(), "album_artist": Counter()}
    by_value: dict[tuple[str, str], list[int]] = defaultdict(list)
    for artist, album_artist, files in rows:
        for _copy in range(files):
            index = len(library_rows)
            library_rows.append(
                LibraryRow(
                    record_id=index + 1,
                    path=f"M:/Music/{index:05d}.mp3",
                    artist=artist,
                    album_artist=album_artist,
                    run_id=None,
                )
            )
            for field_name, value in (("artist", artist), ("album_artist", album_artist)):
                if value:
                    counts[field_name][value] += 1
                    by_value[(field_name, value)].append(index)
    return LibrarySpellings(
        rows=library_rows,
        counts=counts,  # type: ignore[arg-type]
        rows_by_value=dict(by_value),  # type: ignore[arg-type]
    )


def _plex(key: str, title: str, guid: str | None = None) -> PlexArtistItem:
    return PlexArtistItem(rating_key=key, title=title, guid=guid or f"local://{key}")


def _variants(model, key: str) -> dict[tuple[str, str], tuple[str | None, str]]:  # type: ignore[no-untyped-def]
    identity = model.identities[key]
    return {
        (variant.field, variant.value): (variant.target, variant.variant_class)
        for variant in identity.variants
    }


def test_style_variants_unify_to_plexs_name_and_lookalikes_are_never_canonical() -> None:
    library = _library(
        [
            (BTO, BTO, 26),
            ("Bachman Turner Overdrive", "Bachman Turner Overdrive", 4),
            ("Bachman-Turner Overdrive", "Bachman-Turner Overdrive", 1),
            (f"Blink{HYPHEN}182", f"Blink{HYPHEN}182", 31),
            (f"blink{HYPHEN}182", f"blink{HYPHEN}182", 12),
            ("blink 182", "blink 182", 2),
            ("Eagles", "Eagles", 75),
            ("The Eagles", "Eagles", 3),
            (f"AC{SLASH}DC", f"AC{SLASH}DC", 57),
            ("AC/DC", "AC/DC", 42),
            (f"B{DOT}J{DOT} Thomas", f"B{DOT}J{DOT} Thomas", 2),
        ]
    )
    plex = [
        _plex("35856", BTO, "plex://artist/bto"),
        _plex("97943", f"blink{HYPHEN}182", "plex://artist/blink"),
        _plex("168", "Eagles", "plex://artist/eagles"),
        _plex("31967", "AC/DC", "plex://artist/acdc"),
        _plex("272586", f"AC{SLASH}DC"),
        _plex("260749", f"B{DOT}J{DOT} Thomas"),
    ]
    model = build_model(library=library, plex_items=plex)

    bto = model.identities["bachmanturneroverdrive"]
    assert (bto.decision.canonical, bto.decision.source) == (BTO, "plex")
    assert _variants(model, "bachmanturneroverdrive") == {
        ("artist", "Bachman Turner Overdrive"): (BTO, "auto"),
        ("album_artist", "Bachman Turner Overdrive"): (BTO, "auto"),
        ("artist", "Bachman-Turner Overdrive"): (BTO, "auto"),
        ("album_artist", "Bachman-Turner Overdrive"): (BTO, "auto"),
    }
    blink = model.identities["blink182"]
    assert (blink.decision.canonical, blink.decision.alternatives["majority"]) == (
        f"blink{HYPHEN}182",
        f"Blink{HYPHEN}182",
    )
    eagles = model.identities["eagles"]
    assert eagles.tag_values_to_change() == 3
    document = eagles.document()
    assert (document["files"], document["files_to_change"], document["tag_values"]) == (
        78,
        3,
        156,
    )
    acdc = model.identities["acdc"]
    assert acdc.decision.canonical == "AC/DC"
    assert {item.rating_key: role for item, role in acdc.plex_items} == {
        "31967": "canonical",
        "272586": "duplicate",
    }
    thomas = model.identities["bjthomas"]
    # No Plex agent match and no MusicBrainz: the look-alike spelling is repaired, not kept.
    assert (thomas.decision.canonical, thomas.decision.source) == ("B.J. Thomas", "majority")
    assert {item.rating_key: role for item, role in thomas.plex_items} == {"260749": "duplicate"}
    summary = model.summary()
    assert summary["class_identity_counts"]["auto"] == 5
    assert summary["plex_duplicate_artist_items"] == 2


def test_featured_album_artist_credits_fold_into_the_primary_act() -> None:
    library = _library(
        [
            ("Missy Elliott", "Missy Elliott", 50),
            ("Missy Elliott feat. Da Brat", f"Missy Elliott Feat{DOT} Da Brat", 1),
            ("Missy Elliott featuring Nelly Furtado", "Missy Elliott", 2),
            ("Jaye P. Morgan with Hugo Winterhalter's Orchestra", None, 1),
        ]
    )
    plex = [
        _plex("88831", "Missy Elliott", "plex://artist/missy"),
        _plex("251358", "Missy Elliott feat. Da Brat"),
        _plex("271726", f"Missy Elliott Feat{DOT} Da Brat"),
    ]
    primary_only = build_model(library=library, plex_items=plex)
    variants = _variants(primary_only, "missyelliott")
    assert variants[("album_artist", f"Missy Elliott Feat{DOT} Da Brat")] == (
        "Missy Elliott",
        "featured",
    )
    assert variants[("artist", "Missy Elliott feat. Da Brat")] == ("Missy Elliott", "featured")
    roles = {
        item.rating_key: role for item, role in primary_only.identities["missyelliott"].plex_items
    }
    assert roles == {"88831": "canonical", "251358": "duplicate", "271726": "duplicate"}
    # A credit whose primary act appears nowhere else still unifies to that act.
    jaye = primary_only.identities["jayepmorgan"]
    assert jaye.decision.canonical == "Jaye P. Morgan"
    assert _variants(primary_only, "jayepmorgan") == {
        ("artist", "Jaye P. Morgan with Hugo Winterhalter's Orchestra"): (
            "Jaye P. Morgan",
            "featured",
        )
    }

    include = build_model(
        library=library, plex_items=plex, featured_policy="include_featured", join_style="feat."
    )
    variants = _variants(include, "missyelliott")
    # The album artist is always the primary act; the track artist keeps its guest.
    assert variants[("album_artist", f"Missy Elliott Feat{DOT} Da Brat")] == (
        "Missy Elliott",
        "featured",
    )
    assert ("artist", "Missy Elliott feat. Da Brat") not in variants  # already in the style
    assert variants[("artist", "Missy Elliott featuring Nelly Furtado")] == (
        "Missy Elliott feat. Nelly Furtado",
        "featured",
    )


def test_orchestra_credits_duets_and_distinct_artists_stay_apart() -> None:
    library = _library(
        [
            ("Bob Wills", "Bob Wills", 3),
            ("Bob Wills And His Texas Playboys", "Bob Wills And His Texas Playboys", 36),
            ("Bob Wills & His Texas Playboys", "Bob Wills & His Texas Playboys", 2),
            ("Roy Acuff", "Roy Acuff", 4),
            ("Roy Acuff and His Smoky Mountain Boys", "Roy Acuff and His Smoky Mountain Boys", 2),
            ("Benny Goodman", "Benny Goodman", 9),
            ("Benny Goodman And His Orchestra", "Benny Goodman And His Orchestra", 2),
            ("Betty Everett & Jerry Butler", "Betty Everett & Jerry Butler", 5),
            ("Betty Everett and Jerry Butler", "Betty Everett and Jerry Butler", 1),
            ("Betty Everett", "Betty Everett", 4),
            ("Dinah Washington feat. Brook Benton", "Dinah Washington", 1),
            ("Dinah Washington", "Dinah Washington", 6),
        ]
    )
    plex = [_plex("9", "Bob Wills And His Texas Playboys", "plex://artist/wills-band")]
    aliases = AliasGraph(
        ids_by_alias={
            alias_graph_key("Roy Acuff and His Smoky Mountain Boys"): frozenset({"acuff-band"}),
            alias_graph_key("Roy Acuff"): frozenset({"acuff"}),
            alias_graph_key("Dinah Washington feat. Brook Benton"): frozenset({"duo"}),
        }
    )
    model = build_model(library=library, plex_items=plex, aliases=aliases)

    wills = _variants(model, "bobwills")
    assert wills[("album_artist", "Bob Wills And His Texas Playboys")] == (None, "keep_separate")
    # Their own spellings still unify (Plex's name).
    band = _variants(model, "bobwillsandhistexasplayboys")
    assert band[("artist", "Bob Wills & His Texas Playboys")] == (
        "Bob Wills And His Texas Playboys",
        "auto",
    )
    acuff = _variants(model, "royacuff")
    assert acuff[("artist", "Roy Acuff and His Smoky Mountain Boys")] == (None, "keep_separate")
    goodman = _variants(model, "bennygoodman")
    # Nothing proves "& His Orchestra" is the leader: review, never auto.
    assert goodman[("artist", "Benny Goodman And His Orchestra")] == ("Benny Goodman", "review")
    duet = _variants(model, "bettyeverettandjerrybutler")
    assert duet == {
        ("artist", "Betty Everett and Jerry Butler"): ("Betty Everett & Jerry Butler", "auto"),
        ("album_artist", "Betty Everett and Jerry Butler"): (
            "Betty Everett & Jerry Butler",
            "auto",
        ),
    }
    assert "bettyeverett" not in {
        variant.identity_key for variant in model.identities["bettyeverettandjerrybutler"].variants
    }
    assert model.identities["bettyeverett"].variants == []
    dinah = _variants(model, "dinahwashington")
    assert dinah[("artist", "Dinah Washington feat. Brook Benton")] == (None, "keep_separate")
    for key in ("bobwills", "royacuff", "bennygoodman"):
        for field_name in ("artist", "album_artist"):
            for value in model.library.counts[field_name]:
                plan = model.target_for(field_name, value)  # type: ignore[arg-type]
                assert plan is None or plan.identity_key != key or plan.variant_class != "auto"


def test_distinct_musicbrainz_artists_are_never_merged() -> None:
    library = _library(
        [
            ("The Spinners", "The Spinners", 113),
            ("Spinners", "Spinners", 14),
            ("The Kingsmen", "The Kingsmen", 5),
            ("Kingsmen", "Kingsmen", 2),
        ]
    )
    research = ResearchEvidence(
        by_value={
            "The Spinners": Counter({"us-spinners": 3}),
            "Spinners": Counter({"uk-spinners": 2}),
        },
        names={"us-spinners": "The Spinners", "uk-spinners": "The Spinners"},
    )
    plex = [
        _plex("248507", "The Kingsmen", "plex://artist/a"),
        _plex("203361", "Kingsmen", "plex://artist/b"),
    ]
    model = build_model(library=library, research=research, plex_items=plex)

    spinners = _variants(model, "spinners")
    assert spinners[("artist", "Spinners")] == (None, "keep_separate")
    assert model.identities["spinners"].variants[0].reasons == ("distinct_musicbrainz_artist",)
    kingsmen = model.identities["kingsmen"]
    assert (kingsmen.decision.status, kingsmen.decision.reasons) == (
        "needs_decision",
        ("several_plex_artists",),
    )
    assert _variants(model, "kingsmen")[("artist", "Kingsmen")] == (None, "needs_decision")
    roles = {item.rating_key: role for item, role in kingsmen.plex_items}
    assert roles == {"248507": "distinct", "203361": "distinct"}
    assert plan_file(model, artist="Kingsmen", album_artist="Kingsmen", classes=["auto"]) == {}
    # An override resolves the decision; the two Plex artists are still never merged.
    authority = {
        "kingsmen": AuthorityEntry(
            spelling_key="kingsmen",
            canonical_name="The Kingsmen",
            source="user_override",
            musicbrainz_artist_id=None,
            plex_guid=None,
            note=None,
            operation_id=None,
            updated_at=__import__("datetime").datetime(2026, 10, 3),
        )
    }
    decided = build_model(library=library, research=research, plex_items=plex, authority=authority)
    assert decided.identities["kingsmen"].decision.source == "user_override"
    assert _variants(decided, "kingsmen")[("artist", "Kingsmen")] == ("The Kingsmen", "auto")
    roles = {item.rating_key: role for item, role in decided.identities["kingsmen"].plex_items}
    assert roles == {"248507": "canonical", "203361": "distinct"}


def test_aliases_typos_and_diacritics_need_proof_and_go_to_review() -> None:
    library = _library(
        [
            (BTO, BTO, 20),
            ("BTO", "BTO", 2),
            ("Siouxsie and the Banshees", "Siouxsie and the Banshees", 30),
            ("Souxsie and the Banshees", "Souxsie and the Banshees", 1),
            ("Beyonc\u00e9", "Beyonc\u00e9", 12),
            ("Beyonce", "Beyonce", 2),
            ("Prince", "Prince", 9),
            ("Princess", "Princess", 1),
        ]
    )
    research = ResearchEvidence(
        by_value={"Souxsie and the Banshees": Counter({"siouxsie": 1})},
        names={"siouxsie": "Siouxsie and the Banshees"},
    )
    aliases = AliasGraph(
        ids_by_alias={
            alias_graph_key("BTO"): frozenset({"bto-mbid"}),
            alias_graph_key(BTO): frozenset({"bto-mbid"}),
        }
    )
    model = build_model(library=library, research=research, aliases=aliases)

    bto = _variants(model, "bachmanturneroverdrive")
    assert bto[("artist", "BTO")] == (BTO, "review")
    siouxsie = model.identities["siouxsieandthebanshees"]
    typo = next(variant for variant in siouxsie.variants if variant.value.startswith("Souxsie"))
    assert (typo.variant_class, typo.target, typo.proof) == (
        "review",
        "Siouxsie and the Banshees",
        ("research_musicbrainz_artist", "siouxsie"),
    )
    beyonce = _variants(model, "beyonc\u00e9")
    assert beyonce[("artist", "Beyonce")] == ("Beyonc\u00e9", "review")
    assert model.identities["princess"].variants == []  # no proof, no relation
    # Review is never part of a plain unification, only when it is asked for.
    assert plan_file(model, artist="BTO", album_artist="BTO", classes=["auto", "featured"]) == {}
    review = plan_file(model, artist="BTO", album_artist="BTO", classes=["review"])
    assert {field: plan.target for field, plan in review.items()} == {
        "artist": BTO,
        "album_artist": BTO,
    }


def test_a_recorded_spelling_stays_canonical_and_unknown_spellings_still_plan() -> None:
    library = _library([("Eagles", "Eagles", 20), ("The Eagles", "The Eagles", 30)])
    recorded = {
        "eagles": AuthorityEntry(
            spelling_key="eagles",
            canonical_name="Eagles",
            source="plex",
            musicbrainz_artist_id=None,
            plex_guid="plex://artist/eagles",
            note=None,
            operation_id="a" * 32,
            updated_at=__import__("datetime").datetime(2026, 10, 3),
        )
    }
    model = build_model(library=library, authority=recorded)

    decision = model.identities["eagles"].decision
    assert (decision.canonical, decision.source) == ("Eagles", "plex")
    assert decision.alternatives["computed"] == "The Eagles"
    planned = plan_file(model, artist="EAGLES", album_artist="The  Eagles", classes=["auto"])
    assert {field: plan.target for field, plan in planned.items()} == {
        "artist": "Eagles",
        "album_artist": "Eagles",
    }
    assert plan_file(model, artist="Eagles; Linda", album_artist=None, classes=["auto"]) == {}
    assert artist_spelling_key("The  Eagles") == "eagles"


def test_research_evidence_reads_the_chosen_recordings_artist(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """The current run's best MusicBrainz candidate names the file's artist (when it agrees)."""

    import json
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import select, text

    from beatneat.application.artist_names import (
        read_alias_graph,
        read_library_spellings,
        read_research_evidence,
    )
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService
    from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0746-research")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            inventory.artist = "MP3 Cleaner UAT"
            inventory.current_identification_run_id = candidate.identification_run_id
            candidate.provider = "acoustid+musicbrainz"
            candidate.provider_recording_id = "recording-1"
            candidate.status = "proposed"
            payload = {
                "artist_identities": [
                    {
                        "artist_id": "artist-mbid",
                        "credited_name": "MP3 Cleaner UAT",
                        "canonical_name": "MP3 Cleaner U.A.T.",
                    }
                ]
            }
            session.execute(
                text(
                    "INSERT INTO provider_results (id, identification_run_id, provider, "
                    "result_kind, external_id, payload, from_cache, retrieved_at) VALUES "
                    "(:id, :run, 'musicbrainz', 'recording', 'recording-1', :payload, 0, :at)"
                ),
                {
                    "id": str(uuid4()),
                    "run": candidate.identification_run_id,
                    "payload": json.dumps(payload),
                    "at": datetime(2026, 10, 3, tzinfo=UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
                },
            )
            session.execute(
                text(
                    "INSERT INTO provider_artist_aliases (provider, provider_artist_id, "
                    "normalized_alias, alias, retrieved_at) VALUES ('musicbrainz', "
                    "'artist-mbid', 'mp3cleaneruat', 'MP3 Cleaner UAT', :at)"
                ),
                {"at": "2026-10-03 00:00:00.000000"},
            )
        library = read_library_spellings(service.session_factory, intake_folders=())
        evidence = read_research_evidence(service.session_factory, library.rows)
        aliases = read_alias_graph(service.session_factory)
    finally:
        service.close()

    assert library.counts["artist"]["MP3 Cleaner UAT"] == 1
    assert evidence.by_value == {"MP3 Cleaner UAT": Counter({"artist-mbid": 1})}
    assert evidence.names == {"artist-mbid": "MP3 Cleaner U.A.T."}
    assert evidence.rows_with_research == 1
    assert aliases.unique_artist("MP3 Cleaner UAT") == "artist-mbid"
    model = build_model(library=library, research=evidence, aliases=aliases)
    decision = model.identities["mp3cleaneruat"].decision
    # MusicBrainz's name is a spelling of the same identity: it is canonical without Plex.
    assert (decision.canonical, decision.source) == ("MP3 Cleaner U.A.T.", "musicbrainz")
