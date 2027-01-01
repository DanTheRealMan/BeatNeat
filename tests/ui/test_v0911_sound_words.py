from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.charts import format_bytes


def test_step_facts_and_sizes_use_the_language_of_the_question():
    from beatneat.ui.sound_words import step_detail

    with using_catalog(load_catalog("fr")):
        assert "1,6 s" in step_detail("1.6 s at the start, 3.0 s at the end")
        assert "at the" not in step_detail("1.6 s at the start")
        assert "about" not in step_detail("MP3, about 245 kbps, 44.1 kHz")
        assert "44,1" in step_detail("MP3, about 245 kbps, 44.1 kHz")
        assert "Mo" in format_bytes(1234567)
        assert step_detail("Other detail") == "Other detail"


def test_sound_instructions_name_the_program_and_channel_limit():
    assert "FFmpeg" in words.SOUND_STEP_MISSING.text
    assert "FFmpeg" in words.SOUND_STEPS_MISSING.text
    assert "no more channels" not in words.SOUND_CHANNELS_NOTE.text


def test_cut_editor_follows_the_selected_language(qtbot):
    from beatneat.ui.sound_editors import CutEditor

    with using_catalog(load_catalog("fr")):
        edit = CutEditor()
        qtbot.addWidget(edit)
        edit.least.setValue(3)
        assert "3,0" in edit.least.text()


def test_recovery_folder_is_named_consistently():
    from pathlib import Path

    import beatneat.automation

    source = Path(beatneat.automation.__file__).parent / "format_conversion_operations.py"
    assert "managed recovery" not in source.read_text(encoding="utf8")
