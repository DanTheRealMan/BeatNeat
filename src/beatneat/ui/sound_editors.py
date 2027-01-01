"""The settings of the Sound workshop's steps, and of where the result goes (0.9.11).

``StepSettings`` shows the settings of the one step that is open. ``changed`` brings that step as
the person made it; ``show_step`` shows one without ``changed``. ``PlaceSettings`` does the same
for the place. Neither knows the chain: the head does.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from PySide6.QtCore import QDir, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.audio_leveling import TARGETS_LUFS, LevelingMode
from beatneat.domain.format_conversion import ConversionTarget, Mp3Preset
from beatneat.domain.sound_chain import (
    TONES,
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundPlace,
    SoundStep,
    StepKind,
    ToneBand,
    ToneStep,
)
from beatneat.messages import Message, display_locale
from beatneat.ui import review_messages as labels
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.measuring_page import setting_name
from beatneat.ui.sound_words import (
    FORMATS,
    MP3_PRESETS,
    NEEDS_FOLDER,
    STEP_WORDS,
    number,
    tone_name,
)
from beatneat.ui.tone_curve import ToneCurve
from beatneat.ui.typed_path import typed_path

_LEFT: Final = Qt.AlignmentFlag.AlignLeft
_OWN: Final = "own"
# Bass, Middle and Treble of a person's own tone: where each bends, and how wide.
_OWN_BANDS: Final = (
    ("low_shelf", 100.0, 0.7),
    ("peak", 1_000.0, 0.5),
    ("high_shelf", 8_000.0, 0.7),
)
_BITRATES: Final[Mapping[ConversionTarget, tuple[int, ...]]] = {
    ConversionTarget.AAC: (256, 192, 128),
    ConversionTarget.OPUS: (192, 160, 128, 96),
}
_CAPS: Final = (44_100, 48_000, 88_200, 96_000)
_RAISES: Final = (88_200, 96_000, 176_400, 192_000)


class _Editor(QWidget):
    """The settings of one kind of step. ``_show`` fills the fields, ``_choose`` takes a choice."""

    changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.step: SoundStep | None = None
        self._showing = False
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(8)

    def show_step(self, step: SoundStep) -> None:
        self.step = step
        self._showing = True
        try:
            self._show(step)
        finally:
            self._showing = False

    def _show(self, step: Any) -> None:
        raise NotImplementedError

    def _choose(self, **values: Any) -> None:
        """The person chose these: the step with them, checked as the domain checks it."""

        if self._showing or self.step is None:
            return
        step = type(self.step).model_validate(self.step.model_dump() | values)
        if step != self.step:
            self.show_step(step)
            self.changed.emit(step)

    # The fields ---------------------------------------------------------------------------------

    def _note(self, text: str = "") -> QLabel:
        note = _note(text)
        self.column.addWidget(note)
        return note

    def _switch(self, name: str, label: str, choices: Sequence[tuple[str, str]]) -> Segmented:
        if label not in {name() for name in STEP_WORDS.values()}:  # that is the title already
            self.column.addWidget(setting_name(label))
        switch = Segmented(name, label, choices)
        self.column.addWidget(switch, 0, _LEFT)
        return switch

    def _number(
        self, name: str, label: str, span: tuple[float, float, float], unit: str, field: str
    ) -> QDoubleSpinBox:
        """A number beside its name. ``span`` is the least, the most and one step."""

        least, most, step = span
        box = QDoubleSpinBox()
        box.setLocale(display_locale())
        box.setObjectName(name)
        box.setAccessibleName(label)
        box.lineEdit().setAccessibleName(label)
        box.setRange(least, most)
        box.setSingleStep(step)
        box.setDecimals(0 if float(step).is_integer() else 1)
        box.setSuffix(f" {unit}")
        # A number counts once it is whole: "1" on the way to "12" chooses nothing.
        box.setKeyboardTracking(False)
        if field:
            box.valueChanged.connect(lambda value: self._choose(**{field: round(value, 1)}))
        self.column.addLayout(_beside(label, box))
        return box

    def _choices(self, name: str, label: str) -> QComboBox:
        box = QComboBox()
        box.setObjectName(name)
        box.setAccessibleName(label)
        self.column.addLayout(_beside(label, box))
        return box


class CutEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.least = self._number(
            "soundCutLeast", labels.SOUND_CUT_LEAST(), (1, 60, 0.5), "s", "least_seconds"
        )
        self.keep = self._number(
            "soundCutKeep", labels.SOUND_CUT_KEEP(), (0, 5, 0.1), "s", "keep_seconds"
        )
        self.level = self._number(
            "soundCutLevel", labels.SOUND_CUT_LEVEL(), (-80, -40, 1), "dB", "level_db"
        )
        self._note(labels.SOUND_CUT_NOTE())

    def _show(self, step: CutStep) -> None:
        self.least.setValue(step.least_seconds)
        self.keep.setValue(step.keep_seconds)
        self.level.setValue(step.level_db)


class ChannelsEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.channels = self._switch(
            "soundChannels",
            labels.SOUND_STEP_CHANNELS(),
            (("2", labels.SOUND_STEREO()), ("1", labels.SOUND_MONO())),
        )
        self.channels.changed.connect(lambda value: self._choose(channels=int(value)))
        self._note(labels.SOUND_CHANNELS_NOTE())

    def _show(self, step: ChannelsStep) -> None:
        self.channels.set_value(str(step.channels), quiet=True)


class RumbleEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.below = self._switch(
            "soundRumble",
            labels.SOUND_STEP_RUMBLE(),
            [(str(hz), labels.SOUND_BELOW_HZ(hz=hz)) for hz in (20, 35)],
        )
        self.below.changed.connect(lambda value: self._choose(below_hz=int(value)))
        self._note(labels.SOUND_RUMBLE_NOTE())

    def _show(self, step: RumbleStep) -> None:
        self.below.set_value(str(step.below_hz), quiet=True)


class ToneEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.tone = self._switch(
            "soundTone",
            labels.SOUND_STEP_TONE(),
            (
                ("less_bass", labels.SOUND_TONE_BASS()),
                ("warmer", labels.SOUND_TONE_WARMER()),
                ("clearer", labels.SOUND_TONE_CLEARER()),
                (_OWN, labels.SOUND_TONE_OWN()),
            ),
        )
        self.tone.changed.connect(self._tone_chosen)
        self.curve = ToneCurve()
        self.column.addWidget(self.curve)
        self.own = QWidget()
        own, self.column = self.column, QVBoxLayout(self.own)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(8)
        self.gains = tuple(
            self._number(name, label(), (-12, 12, 0.5), "dB", "")
            for name, label in (
                ("soundToneLow", labels.SOUND_TONE_LOW),
                ("soundToneMiddle", labels.SOUND_TONE_MIDDLE),
                ("soundToneHigh", labels.SOUND_TONE_HIGH),
            )
        )
        for box in self.gains:
            box.valueChanged.connect(self._bent)
        self.kept = self._note()
        self.column = own
        self.column.addWidget(self.own)

    def _tone_chosen(self, value: str) -> None:
        if value == _OWN:
            # The three start at 0 dB: the person's own curve begins as a straight line.
            self._choose(bands=_own_bands((0, 0, 0)))
        else:
            self._choose(bands=TONES[value])

    def _bent(self, _value: float) -> None:
        self._choose(bands=_own_bands([box.value() for box in self.gains]))

    def _show(self, step: ToneStep) -> None:
        name = tone_name(step)
        self.tone.set_value(name or _OWN, quiet=True)
        self.curve.show_bands(step.bands)
        self.own.setVisible(not name)
        gains = _own_gains(step.bands)
        for box, gain in zip(self.gains, gains or (0, 0, 0), strict=True):
            box.setValue(gain)
        self.kept.setVisible(gains is None and not name)
        self.kept.setText("" if gains else labels.SOUND_TONE_KEPT(n=len(step.bands)))


def _own_bands(gains: Iterable[float]) -> tuple[ToneBand, ...]:
    return tuple(
        ToneBand.model_validate({"shape": shape, "hz": hz, "gain_db": gain, "width": width})
        for (shape, hz, width), gain in zip(_OWN_BANDS, gains, strict=True)
    )


def _own_gains(bands: Sequence[ToneBand]) -> tuple[float, ...] | None:
    """Bass, Middle and Treble of a curve that this page made; None for another one."""

    places = tuple((band.shape, band.hz, band.width) for band in bands)
    return tuple(band.gain_db for band in bands) if places == _OWN_BANDS else None


class RangeEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.ratio = self._switch(
            "soundRange",
            labels.SOUND_RANGE_HOW(),
            (("2", labels.SOUND_RANGE_HALF()), ("3", labels.SOUND_RANGE_THIRD())),
        )
        self.ratio.changed.connect(lambda value: self._choose(ratio=int(value)))
        self.over = self._number(
            "soundRangeOver", labels.SOUND_RANGE_OVER(), (0, 30, 1), "LU", "over_lu"
        )
        self._note(labels.SOUND_RANGE_NOTE())

    def _show(self, step: RangeStep) -> None:
        self.ratio.set_value(str(step.ratio), quiet=True)
        self.over.setValue(step.over_lu)


class LoudnessEditor(_Editor):
    """The gain that goes into a new file. Alone and in place it is Audio leveling, which has its
    own page with every choice."""

    def __init__(self) -> None:
        super().__init__()
        self.mode = self._switch(
            "soundLoudnessBy",
            labels.TOOL_LEVEL_BY(),
            (("track", labels.AUDIO_LEVEL_TRACK()), ("album", labels.AUDIO_LEVEL_ALBUM())),
        )
        self.mode.changed.connect(lambda value: self._choose(mode=value))
        self.target = self._choices("soundLoudnessTarget", labels.AUDIO_LEVEL_TARGET())
        for target in TARGETS_LUFS:
            words = labels.TOOL_LEVEL_USUAL_TARGET if target == -18 else labels.TOOL_LEVEL_TARGET
            self.target.addItem(words(number=str(target)), target)
        self.target.currentIndexChanged.connect(
            lambda _index: self._choose(target_lufs=self.target.currentData())
        )
        self.off = self._number(
            "soundLoudnessOff", labels.SOUND_LOUDNESS_OFF(), (0, 6, 0.5), "LU", "off_by_lu"
        )
        self._note(labels.SOUND_LOUDNESS_NOTE())

    def _show(self, step: LoudnessStep) -> None:
        # Track and album together are tags only: a new file gets the gain of its album.
        self.mode.set_value("track" if step.mode is LevelingMode.TRACK else "album", quiet=True)
        self.target.setCurrentIndex(self.target.findData(step.target_lufs))
        self.off.setValue(step.off_by_lu)


class LimiterEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.ceiling = self._switch(
            "soundLimiter",
            labels.SOUND_STEP_LIMITER(),
            [(str(db), labels.SOUND_FACT_LIMITER(db=number(db))) for db in (-1, -2)],
        )
        self.ceiling.changed.connect(lambda value: self._choose(ceiling_dbtp=int(value)))
        self._note(labels.SOUND_LIMITER_NOTE())

    def _show(self, step: LimiterStep) -> None:
        self.ceiling.set_value(str(step.ceiling_dbtp), quiet=True)


class SaveEditor(_Editor):
    def __init__(self) -> None:
        super().__init__()
        self.format = self._choices("soundSaveFormat", labels.SOUND_SAVE_FORMAT())
        for target, name in FORMATS.items():
            self.format.addItem(name, target.value)
        self.format.currentIndexChanged.connect(lambda _index: self._format_chosen())
        self.quality = self._choices("soundSaveQuality", labels.SOUND_SAVE_QUALITY())
        self.rate = self._choices("soundSaveRate", labels.SOUND_SAVE_RATE())
        self.bits = self._choices("soundSaveBits", labels.SOUND_SAVE_BITS())
        for box in (self.quality, self.rate, self.bits):
            box.currentIndexChanged.connect(
                lambda _index, chosen=box: self._choose(**(chosen.currentData() or {}))
            )
        self.note = self._note()

    def _format_chosen(self) -> None:
        """Another format starts with its usual quality; what only it can't take goes."""

        target = ConversionTarget(self.format.currentData())
        values: dict[str, Any] = {
            "target": target,
            "quality": None,
            "bitrate_kbps": None,
            "mp3_preset": Mp3Preset.V0 if target is ConversionTarget.MP3 else None,
        }
        if not target.lossless:
            values |= {"raise_rate_to_hz": None, "sample_bits_cap": None}
        self._choose(**values)

    def _show(self, step: SaveStep) -> None:
        lossless = step.target.lossless
        self.format.setCurrentIndex(self.format.findData(step.target.value))
        self._fill(self.quality, _qualities(step))
        self._fill(self.rate, _rates(step))
        self._fill(self.bits, _bit_depths(step))
        self.note.setText(
            labels.SOUND_SAVE_RAISE_NOTE()
            if step.raise_rate_to_hz
            else labels.SOUND_SAVE_LOSSLESS_NOTE()
            if lossless
            else labels.SOUND_SAVE_LOSSY_NOTE()
        )

    def _fill(self, box: QComboBox, choices: Sequence[tuple[str, dict[str, Any]]]) -> None:
        """Offer these choices and show the step's own. A list of one choice is no choice."""

        step = self.step.model_dump() if self.step is not None else {}
        # A recipe that names no MP3 quality gets this one (``ConversionOptions``).
        step["mp3_preset"] = step.get("mp3_preset") or Mp3Preset.V2
        with QSignalBlocker(box):
            box.clear()
            for text, values in choices:
                box.addItem(text, values)
            chosen = next(
                (
                    at
                    for at, (_text, values) in enumerate(choices)
                    if all(step.get(name) == value for name, value in values.items())
                ),
                0,
            )
            box.setCurrentIndex(chosen)
        _show_row(box, len(choices) > 1)


def _qualities(step: SaveStep) -> list[tuple[str, dict[str, Any]]]:
    if step.target is ConversionTarget.MP3:
        return [(name, {"mp3_preset": preset}) for preset, name in MP3_PRESETS.items()]
    choices: list[tuple[str, dict[str, Any]]] = [
        (labels.SOUND_SAVE_USUAL(), {"quality": None, "bitrate_kbps": None})
    ]
    rates = set(_BITRATES.get(step.target, ()))
    if step.bitrate_kbps is not None:
        rates.add(step.bitrate_kbps)
    choices += [
        (labels.SOUND_SAVE_KBPS(rate=rate), {"quality": None, "bitrate_kbps": rate})
        for rate in sorted(rates, reverse=True)
    ]
    if step.quality is not None:
        # Chosen elsewhere, such as in a recipe: it stays until the person takes another one.
        choices.append((number(step.quality), {"quality": step.quality, "bitrate_kbps": None}))
    return choices


def _rates(step: SaveStep) -> list[tuple[str, dict[str, Any]]]:
    caps = sorted({*_CAPS, *filter(None, (step.sample_rate_cap_hz,))})
    choices: list[tuple[str, dict[str, Any]]] = [
        (labels.SOUND_SAVE_KEEP(), {"sample_rate_cap_hz": None, "raise_rate_to_hz": None})
    ]
    choices += [
        (_rate(labels.SOUND_SAVE_CAP, cap), {"sample_rate_cap_hz": cap, "raise_rate_to_hz": None})
        for cap in caps
    ]
    if step.target.lossless:
        choices += [
            (
                _rate(labels.SOUND_SAVE_RAISE, rate),
                {"sample_rate_cap_hz": None, "raise_rate_to_hz": rate},
            )
            for rate in _RAISES
        ]
    return choices


def _rate(words: Message, hz: int) -> str:
    return words(rate=number(hz / 1000))


def _bit_depths(step: SaveStep) -> list[tuple[str, dict[str, Any]]]:
    caps = {16, 24} if step.target.lossless else set()
    if step.sample_bits_cap:
        caps.add(step.sample_bits_cap)
    return [
        (labels.SOUND_SAVE_KEEP(), {"sample_bits_cap": None}),
        *(
            (labels.SOUND_SAVE_BITS_CAP(bits=bits), {"sample_bits_cap": bits})
            for bits in sorted(caps)
        ),
    ]


_EDITORS: Final[Mapping[StepKind, type[_Editor]]] = {
    StepKind.CUT: CutEditor,
    StepKind.CHANNELS: ChannelsEditor,
    StepKind.RUMBLE: RumbleEditor,
    StepKind.TONE: ToneEditor,
    StepKind.RANGE: RangeEditor,
    StepKind.LOUDNESS: LoudnessEditor,
    StepKind.LIMITER: LimiterEditor,
    StepKind.SAVE: SaveEditor,
}


class StepSettings(QWidget):
    """The settings of the open step. Each kind of step keeps its own fields once it was open."""

    changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("soundStepSettings")
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self.title = setting_name("")
        self._column.addWidget(self.title)
        self.editors: dict[StepKind, _Editor] = {}
        self.hide()

    def show_step(self, step: SoundStep | None) -> None:
        kind = StepKind(step.step) if step is not None else None
        if step is not None and kind is not None:
            if kind not in self.editors:
                editor = self.editors[kind] = _EDITORS[kind]()
                editor.changed.connect(self.changed)
                self._column.addWidget(editor)
            self.editors[kind].show_step(step)
            self.title.setText(STEP_WORDS[kind]())
        for other, editor in self.editors.items():
            editor.setVisible(other is kind)
        self.setVisible(kind is not None)


class PlaceSettings(QWidget):
    """Where the result goes: beside the originals, into a folder, or in place of them."""

    # (place, folder or None, by_album)
    changed = Signal(object, object, bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("soundPlace")
        self.setAccessibleName(labels.SOUND_WHERE())
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(setting_name(labels.SOUND_WHERE()))
        self.place = QComboBox()
        self.place.setObjectName("soundPlaceKind")
        self.place.setAccessibleName(labels.SOUND_WHERE())
        for place, (name, _note_words) in _PLACES.items():
            self.place.addItem(name(), place.value)
        self.place.currentIndexChanged.connect(lambda _index: self._chosen())
        column.addWidget(self.place)
        self.folder_row = QWidget()
        row = QHBoxLayout(self.folder_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.folder = QLineEdit()
        self.folder.setObjectName("soundPlaceFolder")
        self.folder.setPlaceholderText(labels.SOUND_FOLDER())
        self.folder.setAccessibleName(labels.SOUND_FOLDER())
        self.folder.setClearButtonEnabled(True)
        # A path is chosen once the person stops typing: each letter would count the songs again.
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(400)
        self._typed.timeout.connect(self._chosen)
        self.folder.textEdited.connect(lambda _text: self._typed.start())
        self.folder.editingFinished.connect(self._chosen)
        row.addWidget(self.folder, 1)
        self.browse_button = QPushButton(labels.TOOL_PAGE_BROWSE())
        self.browse_button.setObjectName("soundPlaceBrowse")
        self.browse_button.setProperty("actionIcon", "none")
        self.browse_button.setAccessibleName(labels.TOOL_PAGE_BROWSE_TITLE())
        self.browse_button.clicked.connect(self._browse)
        row.addWidget(self.browse_button)
        column.addWidget(self.folder_row)
        self.albums = QCheckBox(labels.SOUND_WHERE_ALBUMS())
        self.albums.setObjectName("soundPlaceAlbums")
        self.albums.toggled.connect(lambda _on: self._chosen())
        column.addWidget(self.albums)
        self.note = _note()
        column.addWidget(self.note)
        self._told: tuple[SoundPlace, str | None, bool] | None = None
        self.show_place(SoundChain())

    def value(self) -> tuple[SoundPlace, str | None, bool]:
        place = SoundPlace(self.place.currentData())
        folder = self.folder.text().strip().strip('"')
        by_album = place is SoundPlace.EXPORT_ONLY and self.albums.isChecked()
        return place, (folder or None) if place in NEEDS_FOLDER else None, by_album

    def show_place(self, chain: SoundChain) -> None:
        """Show the place of ``chain`` without ``changed``. The folder stays in its field while
        another place is chosen, so that it needs no typing again."""

        self._typed.stop()
        with (
            QSignalBlocker(self.place),
            QSignalBlocker(self.folder),
            QSignalBlocker(self.albums),
        ):
            self.place.setCurrentIndex(self.place.findData(chain.place.value))
            if chain.folder is not None and chain.folder != self.folder.text().strip():
                self.folder.setText(chain.folder)
            if chain.place is SoundPlace.EXPORT_ONLY:
                self.albums.setChecked(chain.by_album)
        self._show_fields()
        self._told = self.value()

    def _chosen(self) -> None:
        self._typed.stop()
        self._show_fields()
        value = self.value()
        if value != self._told:
            self._told = value
            self.changed.emit(*value)

    def _show_fields(self) -> None:
        place = SoundPlace(self.place.currentData())
        self.folder_row.setVisible(place in NEEDS_FOLDER)
        self.albums.setVisible(place is SoundPlace.EXPORT_ONLY)
        self.note.setText(_PLACES[place][1]())

    def _browse(self) -> None:
        start = self.folder.text().strip()
        folder = QFileDialog.getExistingDirectory(self, labels.SOUND_FOLDER(), start)
        if folder:
            self.folder.setText(QDir.toNativeSeparators(folder))
            self._chosen()


_PLACES: Final[Mapping[SoundPlace, tuple[Message, Message]]] = {
    SoundPlace.BESIDE: (labels.SOUND_WHERE_BESIDE, labels.SOUND_WHERE_BESIDE_NOTE),
    SoundPlace.MIRROR_TREE: (labels.SOUND_WHERE_FOLDER, labels.SOUND_WHERE_FOLDER_NOTE),
    SoundPlace.REPLACE: (labels.SOUND_WHERE_REPLACE, labels.SOUND_WHERE_REPLACE_NOTE),
    SoundPlace.EXPORT_ONLY: (labels.SOUND_WHERE_EXPORT, labels.SOUND_WHERE_EXPORT_NOTE),
}


def whole_path(folder: str | None) -> bool:
    """Whether this names a folder from its drive or server on."""

    return typed_path(folder or "") is not None


def _note(text: str = "") -> QLabel:
    note = QLabel(text)
    note.setObjectName("toolPageNote")
    note.setTextFormat(Qt.TextFormat.PlainText)
    note.setWordWrap(True)
    return note


def _beside(text: str, field: QWidget) -> QHBoxLayout:
    """A field with its name before it."""

    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    label = QLabel(text)
    label.setObjectName("soundSettingName")
    label.setWordWrap(True)
    label.setBuddy(field)
    row.addWidget(label, 1)
    row.addWidget(field)
    return row


def _show_row(field: QWidget, shown: bool) -> None:
    """Show or hide a field together with its name."""

    parent = field.parentWidget()
    if parent is not None:
        for label in parent.findChildren(QLabel, "soundSettingName"):
            if label.buddy() is field:
                label.setVisible(shown)
    field.setVisible(shown)


__all__ = ["PlaceSettings", "StepSettings", "whole_path"]
