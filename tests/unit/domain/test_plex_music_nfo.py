from xml.etree import ElementTree

import pytest

from beatneat.domain.plex_music_nfo import AlbumNfo, ArtistNfo

_ARTIST = "a4f98d26-4e07-4bc5-a42b-08092930f33a"
_RELEASE = "217834ac-14eb-4561-85f7-fe5787888721"
_RELEASE_GROUP = "f34db806-6a89-4957-9ffa-dcc2a271ccc2"


def test_artist_nfo_escapes_names_and_writes_exact_kodi_field_names() -> None:
    artist = ArtistNfo(
        "Caf\u00e9 & <Lumi\u00e8re> \U0001f3b5", "Lumi\u00e8re, Caf\u00e9", _ARTIST.upper()
    )
    data = artist.to_bytes()

    assert data == artist.to_bytes()
    assert data.startswith(b"<?xml ")
    assert b"Caf\xc3\xa9 &amp; &lt;Lumi\xc3\xa8re&gt;" in data
    root = ElementTree.fromstring(data)
    assert root.tag == "artist"
    assert [(node.tag, node.text) for node in root] == [
        ("name", "Caf\u00e9 & <Lumi\u00e8re> \U0001f3b5"),
        ("sortname", "Lumi\u00e8re, Caf\u00e9"),
        ("musicBrainzArtistID", _ARTIST),
    ]
    assert artist.filename == "artist.nfo"


def test_album_nfo_keeps_release_and_release_group_distinct() -> None:
    album = AlbumNfo(
        "Sea & Sky", ArtistNfo("The Waves", "Waves, The", _ARTIST), _RELEASE, _RELEASE_GROUP
    )
    root = ElementTree.fromstring(album.to_bytes())

    assert root.tag == "album"
    assert root.findtext("title") == "Sea & Sky"
    assert root.findtext("musicbrainzalbumid") == _RELEASE
    assert root.findtext("musicbrainzreleasegroupid") == _RELEASE_GROUP
    assert root.findtext("albumArtistCredits/artist") == "The Waves"
    assert root.findtext("albumArtistCredits/musicBrainzArtistID") == _ARTIST
    assert root.find("sortname") is None
    assert album.filename == "album.nfo"


def test_optional_fields_are_omitted() -> None:
    artist = ArtistNfo("The Waves")
    artist_root = ElementTree.fromstring(artist.to_bytes())
    assert [child.tag for child in artist_root] == ["name"]
    album_root = ElementTree.fromstring(AlbumNfo("Sea & Sky", artist).to_bytes())
    assert [child.tag for child in album_root] == ["title", "albumArtistCredits"]
    assert [child.tag for child in album_root[1]] == ["artist"]


@pytest.mark.parametrize("name", [" ", "bad\x00data", "bad\ufffedata", "bad\ud800data", "x" * 1025])
def test_invalid_or_oversize_xml_text_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="artist name"):
        ArtistNfo(name)


def test_invalid_musicbrainz_identifiers_cannot_enter_xml() -> None:
    with pytest.raises(ValueError, match="MusicBrainz artist ID"):
        ArtistNfo("The Waves", musicbrainz_id="https://example.invalid/artist")
    with pytest.raises(ValueError, match="MusicBrainz release ID"):
        AlbumNfo("Sea and Sky", ArtistNfo("The Waves"), "bad")
