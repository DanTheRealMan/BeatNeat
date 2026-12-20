"""Only known naming problems change in a draft. Patterns and exceptions stay intact."""

import pytest

from beatneat.domain.naming import (
    NamingError,
    NamingMetadata,
    render_relative_mp3_path,
    validate_naming_template,
)
from beatneat.domain.naming_parts import NAMING_PARTS, parse_naming_pattern, pattern_note
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.settings_form import _settings_problems
from beatneat.ui.settings_tracking import SettingsInputError, problem_text


def _refusal(pattern: str) -> NamingError:
    with pytest.raises(NamingError) as refused:
        validate_naming_template(pattern)
    return refused.value


@pytest.mark.parametrize(
    ("language", "beginning"),
    [
        ("de", "{year} kann fehlen."),
        ("fr", "{year} peut manquer."),
        ("es", "Puede faltar {year}."),
    ],
)
def test_live_and_save_problems_use_the_same_advice(language: str, beginning: str) -> None:
    with using_catalog(load_catalog(language)):
        error = _refusal("{album} ({year})/{title}.mp3")
        assert str(error).startswith("{year} can be missing.")
        refusal = SettingsInputError(error, "naming_template")
        [(field, detail)] = _settings_problems(error, field=refusal.field)
        assert field == "naming_template"
        assert detail.startswith(beginning)
        assert "< ({year})>" in detail
        assert problem_text(refusal) == f"Path template: {detail}"
        assert _settings_problems(error, field="another") == [("another", str(error))]
        assert refusal.error is error
    assert problem_text(refusal) == f"Path template: {error}"


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_template_parts_and_unknown_input_are_data(language: str) -> None:
    from beatneat.ui.naming_errors import naming_error_text

    known = ", ".join(part.field for part in NAMING_PARTS)
    with using_catalog(load_catalog(language)):
        for field in ("{}", "{Rêve  Azul[i]}", "{title.__class__}", "{data[{raw}]}"):
            error = _refusal(f"{field}.mp3")
            detail = naming_error_text(str(error))
            assert detail != str(error)
            assert field in detail and known in detail
            assert problem_text(SettingsInputError(error, "naming_template")).endswith(detail)
            combined = f"{error} / {error}"
            assert naming_error_text(combined) == combined
        for part in NAMING_PARTS:
            wrong = _refusal("{" + part.name + "!r}.mp3")
            assert part.field in naming_error_text(str(wrong)) != str(wrong)
            if part.optional:
                if part.name in {"edition", "release_type"}:
                    misplaced = _refusal(f"{part.insert} - {{title}}.mp3")
                    assert part.field in naming_error_text(str(misplaced)) != str(misplaced)
                    missing = _refusal(f"{{album}} {part.field}/{{title}}.mp3")
                else:
                    missing = _refusal(f"{part.field} - {{title}}.mp3")
                assert part.insert in naming_error_text(str(missing)) != str(missing)
            if part.file_name_only or part.name == "disc_track":
                misplaced = _refusal(f"<{part.field}>/{{title}}.mp3")
                assert part.field in naming_error_text(str(misplaced)) != str(misplaced)


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_exact_pattern_errors_and_notes_leave_other_diagnostics_alone(language: str) -> None:
    from beatneat.ui.naming_errors import naming_error_text

    cases = (
        (" {title}.mp3", ""),
        ("C:/{title}.mp3", "/"),
        ("{album}//{title}.mp3", "//"),
        ("{title.mp3", "{"),
        ("<<{year}>>{title}.mp3", "<"),
        ("{year}>{title}.mp3", ">"),
        ("<{year}{title}.mp3", "<"),
        ("<x><{year}>{title}.mp3", "{year}"),
        ("{album} (<{year}>)/{title}.mp3", "< ({year})>"),
        ("<{year}>.mp3", "{title}"),
        ("{album}< ({year})>/{title}", ".mp3"),
        ("{title}", ".mp3"),
        ("x" * 1000 + ".mp3", "Windows"),
    )
    with pytest.raises(NamingError) as no_text:
        parse_naming_pattern(None)
    with pytest.raises(NamingError) as unsettled:
        render_relative_mp3_path(
            "{album}< ({year})>/{title}.mp3",
            NamingMetadata("Artist", "Album", "Title", 1, 1, 1, 1),
        )
    sources = [(str(_refusal(pattern)), token) for pattern, token in cases]
    sources.extend([(str(no_text.value), ""), (str(unsettled.value), "")])
    for sign in ("<", ">", "<<", "<x>"):
        note = pattern_note(f"{{title}}{sign}.mp3")
        assert note
        sources.append((note, "_"))
    folder_note = pattern_note("{artist}/<{genre}>/{album}/{title}.mp3")
    assert folder_note
    sources.append((folder_note, ""))
    for source, token in sources:
        assert naming_error_text(source) == source
        with using_catalog(load_catalog(language)):
            detail = naming_error_text(source)
            assert detail != source and token in detail
            assert naming_error_text(source + " (trace)") == source + " (trace)"
            assert naming_error_text("Recorded: " + source) == "Recorded: " + source
