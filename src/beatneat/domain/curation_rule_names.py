"""The name of each curation rule, as every client reads it (0.8.36).

Each curation rule has an internal identifier: a rule code such as ``(cf)``
(``ui/setting_details/rule_codes.RULE_CODES``) or a short identifier such as ``A8`` or
``VA originals`` (``application/rule_conflicts.RULES``). The identifiers stay inside the code
(constants, the rule-conflict pairs, comments). No API, MCP, HTTP or CLI result, argument, message
or operation description carries one: a client reads the rule's **name** and/or its setting key.

The name is what the desktop shows for the rule: the setting's details title, else its Settings
label (``ui/rule_names.rule_label`` without its quotation marks). This layer cannot read the
desktop's settings reference, so the names are listed here;
``tests/unit/application/test_v0836_rule_names.py`` keeps every name equal to the desktop's.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

RULE_NAMES: Final[Mapping[str, str]] = {
    "(a)": "Bonus-track album",
    "(b)": "Duet",
    "(c)": "New song on a hits collection",
    "(d)": "Lead single before its soundtrack",
    "(e)": "Soundtrack credited to the artist",
    "(f)": "Soundtrack credited to composers",
    "(g)": "Archival score album",
    "(h)": "Soundtrack credited to several names",
    "(i)": "Soundtrack credited to an artist and Various Artists",
    "(j)": "Single before a hits collection",
    "(k)": "New recording on a collection",
    "(l)": "Film soundtrack by one composer",
    "(m)": "Compilation credited to an artist",
    "(n)": "Single named like an album",
    "(o)": "EP after a single",
    "(p)": "Song only on an edition",
    "(q)": "Single and soundtrack the same day",
    "(r)": "Album years after the single",
    "(s)": "Band's release, singer in the file",
    "(t)": "Classical artist",
    "(u)": "Duet without the primary artist's album",
    "(v)": "Longer take",
    "(w)": "Remix on a hits collection",
    "(x)": "Promotional releases",
    "(y)": "Soundtrack of a singer and a composer",
    "(z)": "EP or budget LP of earlier releases",
    "(aa)": "Debut LP titled as a best-of",
    "(ab)": "File name and tags name two acts",
    "(ac)": "Duet credit order",
    "(ad)": "Another region's title",
    "(ae)": "Retitled reissue",
    "(af)": "Band's preferred spellings",
    "(ag)": "Charity ensembles",
    "(ah)": "Various Artists soundtrack's lead act",
    "(ai)": "Credited artists' albums",
    "(aj)": "Album edition after a soundtrack",
    "(ak)": "Release date sources",
    "(al)": "Single and soundtrack the day cannot order",
    "(am)": "Concept albums",
    "(an)": "Cover country",
    "(ao)": "Duet on both albums the same day",
    "(ap)": "Solo single tagged as the band",
    "(ar)": "Mixed covers: compilation albums",
    "(as)": "Replace a kept row's cover",
    "(at)": "Fuller date no source contradicts",
    "(av)": "Library copy's fingerprint as identity",
    "(aw)": "Library twin's album title",
    "(ay)": "Approved copies a later decision contradicts",
    "(az)": "Single and hits collection, unorderable",
    "(ba)": "Song added on a later main edition",
    "(bb)": "Machine-renamed file name",
    "(bc)": "Instrumental in the file name",
    "(bd)": "Credited name or performer",
    "(be)": "Label showcase album",
    "(bf)": "B-side before a soundtrack",
    "(bg)": "Albums of two countries",
    "(bh)": "Re-release with a new mix",
    "(bi)": "Approved copy on a VA compilation",
    "(bj)": "Single and VA compilation, unorderable",
    "(bk)": "Debut LP of collected singles",
    "(bl)": "Album before the single",
    "(bm)": "Only a later CD catalogued",
    "(bn)": "Orchestra in the album artist",
    "(bo)": "Title song on a composer's soundtrack",
    "(bp)": "Single before a soundtrack of edits",
    "(bq)": "Studio-cast album",
    "(br)": "Soundtrack edit of a B-side",
    "(bs)": "Long version",
    "(bt)": "Classical excerpt on a VA copy",
    "(bu)": "Soundtrack mix close to the album version",
    "(bv)": "Album of the act's earlier themes",
    "(bw)": "Single split between two acts",
    "(bx)": "Hits collection's bonus disc",
    "(by)": "Soundtrack original and its re-recording",
    "(bz)": "Act's own demo album",
    "(ca)": "Score cue on a song soundtrack",
    "(cb)": "BBC recording first on a soundtrack",
    "(cc)": "Remix album after a remix single",
    "(cd)": "Radio edit of a collection's later track",
    "(ce)": "Song only on a foreign edition",
    "(cf)": "B-side first on a bonus disc",
    "(cg)": "Act billed shorter than Plex",
    "(ch)": "Ruled edition with another recording",
    "(ci)": "Fingerprint names another act",
    "(cj)": "Joint album's album artist",
    "(ck)": "Representative covers: film or TV tie-ins",
    "(cl)": "Compilation frames on an album write",
    "(cm)": "Radio edit on a collection",
    "(cn)": "Non-music content",
    "(co)": "Non-music grouping shape",
    "(cp)": "Non-music grouping date",
    "(cq)": "Comedy genre",
    "(cr)": "Unidentified sound bites",
    "(cs)": "[no artist] sound-effects releases",
    "(ct)": "Personal recordings",
    "(cu)": "Film and TV clip credit",
    "(cv)": "Length and fingerprint over tags",
    "(cw)": "Long version on an LP and a 12-inch",
    "(cx)": "Closest album version titled a remix",
    "(cy)": "Approved copies in album rips",
    "(cz)": "Longer tape rips",
    "(da)": "Independent debut replaced later",
    "(db)": "Soundtrack song added on a reissue",
    "(dc)": "Outtake on a remaster",
    "(dd)": "Approved regional twins",
    "(de)": "Album title from the original edition",
    "(df)": "MusicBrainz date that looks wrong",
    "(dg)": "Single in a composer soundtrack's month",
    "(dh)": "Repeated titles",
    "(dj)": "MPEG Layer II under .mp3",
    "(dc) quality": "Duplicate quality: remasters",
    "A7": "Album artist of a joint track credit",
    "A8": "Fingerprint names another act",
    "Album spelling": "Album artist convergence: spelling",
    "Album title source": "Album title source",
    "Aligned identity": "Contradiction audit recordings",
    "Cover kinds": "Representative covers: kinds",
    "Filename collisions": "Taken file names",
    "Junk genres": "Junk genres",
    "Field policy: Album": "Field policy: Album",
    "Field policy: Artist": "Field policy: Artist",
    "Field policy: Date": "Field policy: Date",
    "Field policy: Genre": "Field policy: Genre",
    "Film premiere": "Film premiere dates",
    "Plex name": "Artist name spelling",
    "Release credit over VA": "Artist album left as Various Artists",
    "Reviewer values": "Reviewer values",
    "Singles": "Single later on an album",
    "Stereo re-recording": "Stereo re-recordings",
    "VA originals": "Soundtrack or compilation original",
}


def rule_name(identifier: str) -> str:
    """The name of the rule ``identifier`` stands for ("(cf)" -> "B-side first on a bonus disc").
    An entry that is no coded rule (a precedence tier's "override" or "Catalog genre") is its own
    name."""

    return RULE_NAMES.get(identifier, identifier)


def joined_names(identifiers: Iterable[str]) -> str:
    """The rules' names as running text: "A", "A and B", "A, B and C"."""

    names = [rule_name(identifier) for identifier in identifiers]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# The setting a stored ``title_repeat`` record's rule is governed by.
_TITLE_REPEAT_SETTING: Final = "title_repeat_suffix"


def named_decision(document: Mapping[str, Any]) -> dict[str, Any]:
    """A stored tranche decision as clients read it: the rule codes versions before 0.8.36
    recorded (a ``depends_on`` entry's ``ruling``, a ``title_repeat``'s ``ruling``) become the
    rule's name (``rule``), a ``title_repeat`` also its ``setting``. The stored document is not
    changed; one without codes is returned as it is."""

    named = dict(document)
    depends = document.get("depends_on")
    if isinstance(depends, list) and any(
        isinstance(entry, Mapping) and "ruling" in entry for entry in depends
    ):
        named["depends_on"] = [
            {
                **{key: value for key, value in entry.items() if key != "ruling"},
                "rule": rule_name(str(entry["ruling"])),
            }
            if isinstance(entry, Mapping) and "ruling" in entry
            else entry
            for entry in depends
        ]
    repeat = document.get("title_repeat")
    if isinstance(repeat, Mapping) and "ruling" in repeat:
        named["title_repeat"] = {
            **{key: value for key, value in repeat.items() if key != "ruling"},
            "setting": _TITLE_REPEAT_SETTING,
            "rule": rule_name(str(repeat["ruling"])),
        }
    return named


__all__ = ["RULE_NAMES", "joined_names", "named_decision", "rule_name"]
