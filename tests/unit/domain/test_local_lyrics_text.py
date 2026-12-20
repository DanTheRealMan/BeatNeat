"""The offline lyrics path never invents or removes time codes."""

from __future__ import annotations

import codecs

import pytest

from beatneat.domain.local_lyrics import LocalLyricsError, decode_companion, export_lyrics
from beatneat.domain.lyrics import MAX_LYRIC_CHARACTERS


@pytest.mark.parametrize(
    ("text", "suffix"),
    [
        ("In the rain\nEncore une fois\n", ".txt"),
        ("  [Chorus]\n雨の中 🎵\n", ".txt"),
        ("[00:05.2]Été\n\n[1:45][02:05.125]雨\n", ".lrc"),
    ],
)
def test_words_keep_spaces_blank_lines_and_timing(text: str, suffix: str) -> None:
    proposed = export_lyrics(text.replace("\n", "\r\n"))
    assert proposed.suffix == suffix
    assert proposed.text == text
    assert proposed.content == text.encode("utf-8")
    assert decode_companion(suffix, proposed.content) == proposed
    assert decode_companion(suffix.upper(), codecs.BOM_UTF8 + proposed.content) == proposed


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\t\r\n",
        "\x00song",
        "line\x7f",
        "\ud800",
        "\ufeffwords",
        "a" * (MAX_LYRIC_CHARACTERS + 1),
    ],
    ids=["empty", "spaces", "nul", "control", "surrogate", "bom", "long"],
)
def test_invalid_tag_text_is_never_truncated_or_repaired(text: str) -> None:
    with pytest.raises(LocalLyricsError):
        export_lyrics(text)


@pytest.mark.parametrize("content", [b"\xff\xfeh\x00", b"\xe9", b"\xc0\xaf", b"\x81"])
def test_invalid_bytes_explain_the_requested_encoding(content: bytes) -> None:
    with pytest.raises(LocalLyricsError, match="UTF-8"):
        decode_companion(".txt", content)


@pytest.mark.parametrize(
    "text", ["[00:01]One\nTwo", "[00:81]One", "[00:01]", " [0:07.5]One", "[1:2]Two"]
)
def test_ambiguous_timing_is_not_silently_declared_plain(text: str) -> None:
    with pytest.raises(LocalLyricsError):
        export_lyrics(text)


@pytest.mark.parametrize(
    ("suffix", "data"), [(".lrc", b"One"), (".txt", b"[00:01]One"), (".md", b"One")]
)
def test_text_must_match_the_chosen_file_kind(suffix: str, data: bytes) -> None:
    with pytest.raises(LocalLyricsError):
        decode_companion(suffix, data)


def test_lrc_preserves_headers_comments_blanks_and_repeated_times() -> None:
    text = (
        "[ti:First Light]\n[ar:Sun Group]\n[al:Album]\n[au:Author]\n[by:Editor]\n"
        "[length:03:20]\n[offset:-245]\n[re:Writer]\n[ve:2.0]\n[tool:Editor]\n"
        "[#: sing twice]\n\n[00:00]\n[0:20.55][01:04.123]  Étoile  \n\n"
        "[#: reprise]\n[2:00]雨\n"
    )
    words = decode_companion(".lrc", text.encode("utf-8"))
    assert words.text == text
    assert words.suffix == ".lrc"
    assert export_lyrics(words.text) == words
    assert words.content == text.encode("utf-8")
    with pytest.raises(LocalLyricsError):
        decode_companion(".txt", words.content)


@pytest.mark.parametrize(
    "bad_line",
    [
        "[00:75]Late",
        "[01:02][01:60]Late",
        "[01:02][01;59]Late",
        "[00:01.1234]Long",
        "No time",
        "[unknown:words]",
    ],
)
def test_bad_lyric_time_reports_physical_line_number(bad_line: str) -> None:
    text = f"[ti:Morning]\r\n[00:03]Words\r\n\r\n{bad_line}\r\n"
    with pytest.raises(LocalLyricsError, match=r"\bline 4\b"):
        decode_companion(".lrc", text.encode("utf-8"))
    with pytest.raises(LocalLyricsError, match=r"\bline 4\b"):
        export_lyrics(text)


def test_selected_lrc_reports_malformed_first_cue_even_without_a_valid_time() -> None:
    with pytest.raises(LocalLyricsError, match=r"\bline 3\b"):
        decode_companion(".lrc", b"[ti:Morning]\n\n[00;32]Words")


def test_lrc_with_only_headers_and_silent_cues_still_needs_words() -> None:
    with pytest.raises(LocalLyricsError, match="words"):
        decode_companion(".lrc", b"[ar:Group]\n[#: note]\n[00:02][00:14]\n")


def test_bom_does_not_use_up_a_character_or_turn_up_in_an_export() -> None:
    words = "🎵" * MAX_LYRIC_CHARACTERS
    data = codecs.BOM_UTF8 + words.encode("utf-8")
    assert decode_companion(".txt", data).content == words.encode("utf-8")
    with pytest.raises(LocalLyricsError):
        decode_companion(".txt", data + b"a")
