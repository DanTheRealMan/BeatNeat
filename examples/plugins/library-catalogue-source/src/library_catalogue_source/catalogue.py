"""The German National Library's SRU catalogue: the question, the answer, the match.

Pure Python, standard library only. :func:`query_url` asks the SRU interface for an album by
its title and artist (``tit`` and ``per``, MARC 21 records, at most ten). :func:`records` reads
the answer within limits (at most :data:`MAX_BODY` characters and :data:`MAX_RECORDS` records,
no external entities): for each record its id, title, creators, year, label and track count.
:func:`matching` keeps the records whose title and creator are the album's and its artist.

The query's shape follows the library's SRU documentation; the live check of it is made by hand
(see the README), never by a test.
"""

from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ElementTree  # nosec B405 # bounded text, no external entities
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import quote

MAX_BODY = 2_000_000
MAX_RECORDS = 10
_YEAR = re.compile(r"(1[89]\d\d|20\d\d)")
_TRACKS = re.compile(r"(\d{1,3})\s*(?:Titel|Tracks?|St[üu]cke|Songs?)", re.IGNORECASE)


@dataclass(frozen=True)
class Record:
    """One catalogue record of a recording."""

    id: str
    title: str
    creators: tuple[str, ...]
    year: int | None
    label: str | None
    tracks: int | None

    def document(self) -> list[object]:
        return [self.id, self.title, list(self.creators), self.year, self.label, self.tracks]

    @classmethod
    def from_document(cls, document: Sequence[object]) -> Record:
        identifier, title, creators, year, label, tracks = document
        return cls(
            str(identifier),
            str(title),
            tuple(str(item) for item in creators if isinstance(item, str))
            if isinstance(creators, list)
            else (),
            year if isinstance(year, int) else None,
            label if isinstance(label, str) else None,
            tracks if isinstance(tracks, int) else None,
        )


def _clean(text: str) -> str:
    return text.replace('"', " ").replace("\\", " ").strip()


def query_url(host: str, album: str, artist: str) -> str:
    """The SRU question for one album."""

    question = f'tit="{_clean(album)}" and per="{_clean(artist)}"'
    return (
        f"https://{host}/sru/dnb?version=1.1&operation=searchRetrieve"
        f"&recordSchema=MARC21-xml&maximumRecords={MAX_RECORDS}&query={quote(question)}"
    )


def record_url(host: str, identifier: str) -> str:
    """Where a person can look the record up (on the same, declared host)."""

    return (
        f"https://{host}/sru/dnb?version=1.1&operation=searchRetrieve"
        f"&recordSchema=MARC21-xml&query={quote('idn=' + identifier)}"
    )


def normalized(text: str | None) -> str:
    """For comparing: no accents, no case, letters and digits only."""

    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w]+", " ", plain.casefold()).split())


def same_name(one: str, other: str) -> bool:
    """Whether two names are the same, also as "Last, First" against "First Last"."""

    first, second = normalized(one), normalized(other)
    return bool(first) and (first == second or sorted(first.split()) == sorted(second.split()))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _subfields(field: ElementTree.Element, code: str) -> list[str]:
    return [
        (item.text or "").strip()
        for item in field
        if _local(item.tag) == "subfield" and item.get("code") == code and item.text
    ]


def _trimmed(text: str) -> str:
    return text.strip().rstrip("/:;,. ").strip()


def _record(element: ElementTree.Element) -> Record | None:
    fields: dict[str, list[ElementTree.Element]] = {}
    control: dict[str, str] = {}
    for item in element:
        tag = _local(item.tag)
        if tag == "datafield":
            fields.setdefault(str(item.get("tag")), []).append(item)
        elif tag == "controlfield":
            control[str(item.get("tag"))] = (item.text or "").strip()
    identifier = control.get("001")
    titles = [value for field in fields.get("245", []) for value in _subfields(field, "a")]
    if not identifier or not titles:
        return None
    creators = tuple(
        _trimmed(value)
        for tag in ("100", "110", "700", "710")
        for field in fields.get(tag, [])
        for value in _subfields(field, "a")
    )
    dates = [
        value
        for tag in ("264", "260")
        for field in fields.get(tag, [])
        for value in _subfields(field, "c")
    ]
    year = None
    for text in [*dates, control.get("008", "")[7:11]]:
        match = _YEAR.search(text)
        if match:
            year = int(match.group(1))
            break
    labels = [
        _trimmed(value)
        for tag in ("028", "264", "260")
        for field in fields.get(tag, [])
        for value in _subfields(field, "b")
    ]
    tracks = sum(len(_subfields(field, "t")) for field in fields.get("505", [])) or None
    if tracks is None:
        for field in fields.get("300", []):
            for value in _subfields(field, "a"):
                match = _TRACKS.search(value)
                if match:
                    tracks = int(match.group(1))
    return Record(
        id=identifier,
        title=_trimmed(titles[0]),
        creators=creators,
        year=year,
        label=labels[0] if labels else None,
        tracks=tracks,
    )


class CatalogueAnswerError(ValueError):
    """An answer this plugin cannot read: no evidence."""


def records(body: str) -> list[Record]:
    """The records of an SRU answer; :class:`CatalogueAnswerError` when it cannot be read."""

    if len(body) > MAX_BODY:
        raise CatalogueAnswerError("The answer is too large to read.")
    if "<!DOCTYPE" in body or "<!ENTITY" in body:
        raise CatalogueAnswerError("The answer declares entities; it is not read.")
    try:
        root = ElementTree.fromstring(body)  # nosec B314 # bounded, no DTD (checked above)
    except ElementTree.ParseError as exc:
        raise CatalogueAnswerError("The answer is not well-formed XML.") from exc
    found: list[Record] = []
    for element in root.iter():
        if _local(element.tag) != "record":
            continue
        if not any(_local(child.tag) == "datafield" for child in element):
            continue
        record = _record(element)
        if record is not None:
            found.append(record)
        if len(found) >= MAX_RECORDS:
            break
    return found


def matching(found: Iterable[Record], album: str, artist: str) -> list[Record]:
    """The records whose title is the album's and whose creators include the artist."""

    title = normalized(album)
    return [
        record
        for record in found
        if normalized(record.title) == title
        and any(same_name(creator, artist) for creator in record.creators)
    ]


__all__ = [
    "MAX_BODY",
    "MAX_RECORDS",
    "CatalogueAnswerError",
    "Record",
    "matching",
    "normalized",
    "query_url",
    "record_url",
    "records",
    "same_name",
]
