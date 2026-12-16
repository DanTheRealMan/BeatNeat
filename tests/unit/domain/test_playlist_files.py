from __future__ import annotations

import locale
from codecs import BOM_UTF8, BOM_UTF16_LE
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_moves_relative_and_absolute_paths_without_changing_other_bytes(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    playlist = tmp_path / "Lists" / "Set.m3u8"
    source = tmp_path / "Albums" / "Old.mp3"
    target = tmp_path / "New" / "Café.mp3"
    before = (
        BOM_UTF8
        + (
            "#EXTM3U\r\n#EXTINF:51,Artist \u2013 Title\r\n../Albums/Old.mp3\r\n"
            f"{source}\nhttps://example.invalid/Old.mp3\n# Keep this comment\r\n"
            "../Albums/Old.mp3.live.mp3"
        ).encode()
    )
    result = rewrite_playlist(playlist, before, {source: target})

    assert result is not None
    assert (
        result.data
        == BOM_UTF8
        + (
            "#EXTM3U\r\n#EXTINF:51,Artist \u2013 Title\r\n../New/Café.mp3\r\n"
            f"{target}\nhttps://example.invalid/Old.mp3\n# Keep this comment\r\n"
            "../Albums/Old.mp3.live.mp3"
        ).encode()
    )
    assert [(entry.line, entry.before, entry.after) for entry in result.entries] == [
        (3, "../Albums/Old.mp3", "../New/Café.mp3"),
        (4, str(source), str(target)),
    ]


@pytest.mark.parametrize(
    ("codec", "bom"), [("cp1252", b""), ("utf-16-le", BOM_UTF16_LE)], ids=["legacy", "utf16"]
)
def test_legacy_playlist_keeps_its_encoding_and_line_endings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, codec: str, bom: bytes
) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    playlist = tmp_path / "Mix.m3u"
    source = tmp_path / "Café.mp3"
    result = rewrite_playlist(
        playlist,
        bom + "# Résumé\r.\\Café.mp3\r\nOutro.mp3".encode(codec),
        {source: tmp_path / "Été.mp3"},
    )

    assert result is not None
    assert result.data == bom + "# Résumé\r.\\Été.mp3\r\nOutro.mp3".encode(codec)


def test_remove_all_occurrences_and_their_per_track_metadata(tmp_path: Path) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    playlist = tmp_path / "Mix.m3u8"
    source = tmp_path / "Old.mp3"
    before = (
        b"#EXTM3U\r\n# Keep this comment\r\n#EXTINF:51,Old\r\n"
        b"#EXTVLCOPT:volume=20\r\n./Old.mp3\r\n#EXTINF:20,Other\r\nOther.mp3\r\nOld.mp3"
    )
    result = rewrite_playlist(playlist, before, {source: None})

    assert result is not None
    assert result.data == b"#EXTM3U\r\n# Keep this comment\r\n#EXTINF:20,Other\r\nOther.mp3\r\n"
    assert [(entry.line, entry.before, entry.after) for entry in result.entries] == [
        (5, "./Old.mp3", None),
        (8, "Old.mp3", None),
    ]


@pytest.mark.parametrize(
    "body",
    [
        b"Old.mp3.other\r\n",
        b"https://example.invalid/Old.mp3\n",
        b"#EXTM3U\n#EXT-X-VERSION:3\nOld.mp3\n",
        b"# unexpected\0bytes\nOld.mp3\n",
        b"# invalid UTF-8 \xff\nOld.mp3\n",
    ],
)
def test_unrelated_or_unrecognized_m3u8_bytes_are_left_alone(tmp_path: Path, body: bytes) -> None:
    from beatneat.domain.playlist_files import rewrite_playlist

    assert rewrite_playlist(tmp_path / "Mix.m3u8", body, {tmp_path / "Old.mp3": None}) is None


@pytest.mark.parametrize(
    ("codec", "source_name", "target_name"),
    [
        ("cp1252", "Old.mp3", "01 - S\u00f3ng.mp3"),
        ("cp1251", "\u041f\u0435\u0441\u043d\u044f.mp3", "\u041f\u0435\u0432\u0435\u0446.mp3"),
    ],
)
def test_windows_m3u_uses_system_ansi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    codec: str,
    source_name: str,
    target_name: str,
) -> None:
    from beatneat.domain import playlist_files

    host = playlist_files.os
    monkeypatch.setattr(
        playlist_files, "os", SimpleNamespace(name="nt", path=host.path, sep=host.sep)
    )
    monkeypatch.setattr(locale, "getencoding", lambda: codec)
    original = f"#EXTM3U\r\n{source_name}\r\nOther.mp3".encode(codec)
    rewrite = playlist_files.rewrite_playlist(
        tmp_path / "Mix.m3u", original, {tmp_path / source_name: tmp_path / target_name}
    )

    assert rewrite is not None
    assert rewrite.data == f"#EXTM3U\r\n{target_name}\r\nOther.mp3".encode(codec)


def test_windows_m3u_refuses_to_change_unrelated_ansi_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.domain import playlist_files

    host = playlist_files.os
    monkeypatch.setattr(
        playlist_files, "os", SimpleNamespace(name="nt", path=host.path, sep=host.sep)
    )
    monkeypatch.setattr(locale, "getencoding", lambda: "cp932")
    # 0xfa40 decodes to the same character as the encoder's preferred 0xeeef.
    original = b"# A comment \xfa\x40\r\nOld.mp3\r\n"
    with pytest.raises(playlist_files.PlaylistFormatError, match="existing playlist bytes"):
        playlist_files.rewrite_playlist(
            tmp_path / "Mix.m3u", original, {tmp_path / "Old.mp3": tmp_path / "New.mp3"}
        )


def test_windows_m3u_refuses_an_ansi_alias_of_the_reviewed_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.domain import playlist_files

    host = playlist_files.os
    monkeypatch.setattr(
        playlist_files, "os", SimpleNamespace(name="nt", path=host.path, sep=host.sep)
    )
    monkeypatch.setattr(locale, "getencoding", lambda: "cp932")
    # cp932 can encode U+301C but decodes those same bytes as U+FF5E.
    with pytest.raises(playlist_files.PlaylistFormatError, match="existing playlist encoding"):
        playlist_files.rewrite_playlist(
            tmp_path / "Mix.m3u",
            b"Old.mp3\r\n",
            {tmp_path / "Old.mp3": tmp_path / "Wave\u301c.mp3"},
        )


def test_move_refuses_an_unrepresentable_target_in_a_legacy_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.domain.playlist_files import PlaylistFormatError, rewrite_playlist

    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    with pytest.raises(PlaylistFormatError, match="existing playlist encoding"):
        rewrite_playlist(
            tmp_path / "Mix.m3u",
            b"# R\xe9sum\xe9\r\nOld.mp3\r\n",
            {tmp_path / "Old.mp3": tmp_path / "\u97f3\u697d.mp3"},
        )
