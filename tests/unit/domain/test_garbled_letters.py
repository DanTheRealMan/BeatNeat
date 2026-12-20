"""An exact match and a reversible, unambiguous UTF-8 error are both necessary."""

import pytest

from beatneat.domain.garbled_letters import proven_letters


@pytest.mark.parametrize("byte", [0x81, 0x8D, 0x8F, 0x90, 0x9D])
def test_windows_1252_retains_the_five_unassigned_bytes(byte):
    # A smart quote needs the Windows mapping too, so Latin-1 alone cannot recover it.
    correct = "L\u2019été " + bytes((0xC3, byte)).decode()
    damaged = "L\u2019été ".encode().decode("cp1252") + "Ã" + chr(byte)
    assert proven_letters(damaged, correct) == correct
    assert proven_letters(damaged[:-1] + "\ufffd", correct) is None


@pytest.mark.parametrize(
    ("correct", "read_as"),
    [
        ("Café", "latin1"),
        ("L'été à l\u2019ombre", "cp1252"),
        ("春の空", "latin1"),
        ("青空", "cp932"),
        ("Летний свет", "latin1"),
        ("Синий сад", "cp1251"),
        ("Στο φως", "latin1"),
        ("Στο φως", "cp1253"),
    ],
)
def test_the_exact_researched_spelling_survives_both_directions(correct: str, read_as: str):
    garbled = correct.encode("utf-8").decode(read_as)
    assert proven_letters(garbled, correct) == correct
    if correct.upper() != correct:
        assert proven_letters(garbled, correct.upper()) is None
    assert proven_letters(garbled, correct + " ") is None
    assert proven_letters(correct, correct) is None


@pytest.mark.parametrize(
    ("existing", "research"),
    [
        ("CafÃ©", "Cafe"),
        ("CafÃ©", "Cafe\u0301"),
        ("CafÃ©", None),
        ("Café", "CafÃ©"),
        ("CafÃ©", "CafÃ©"),
        ("CafÃƒÂ©", "Café"),
        ("CafÃƒÂ©", "CafÃ©"),
        ("Cafï¿½", "Caf�"),
        ("CafÃ©\n", "Café\n"),
        ("\ud800", "Café"),
        ("CafÃ©\x00", "Café\x00"),
        ("CafÃ© " * 1000, "Café " * 1000),
    ],
)
def test_no_heuristics_repeated_decoding_or_lossy_and_unsafe_text(existing, research):
    assert proven_letters(existing, research) is None
