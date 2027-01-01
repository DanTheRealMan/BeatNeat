"""A busy scan in Quiet must keep a second tool from starting another song."""

import hashlib
from concurrent.futures import Future, ThreadPoolExecutor, wait
from threading import Barrier, Event
from types import SimpleNamespace as NS

import pytest

from beatneat.application import backup_comparison, credits_audit, library_manifest
from beatneat.application import parallel_work as work
from beatneat.application.audio_trim_find import TrimFinder
from beatneat.application.duplicate_copies import FileReader
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio import aac_global_gain, lossless_codec, mp3_frame_gain, quality_analysis
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.automation import mood_batch as mood
from beatneat.automation import tempo_key_batch as tempo
from beatneat.automation import tranche_operations
from beatneat.config import UserSettings


@pytest.fixture
def quiet():
    settings = UserSettings(nas_read_lanes=1)
    work.configure_worker_processes(settings)
    try:
        yield settings
    finally:
        work.configure_worker_processes(UserSettings())


def check_waits(read, while_waiting=None):
    started = Event()

    def other_tool():
        started.set()
        return read()

    with ThreadPoolExecutor(1) as executor:
        with work.read_slot():
            pending = executor.submit(other_tool)
            assert started.wait(2)
            assert not wait([pending], timeout=0.12).done
            if while_waiting:
                while_waiting()
        return pending.result(timeout=3)


@pytest.mark.parametrize("tool", ["mood", "workers", "tempo", "trim"])
def test_measurements_share_the_scan_slot(tmp_path, quiet, monkeypatch, tool):
    tracks = [tempo.BatchTrack(i, tmp_path / f"{i}.mp3", 1, 1, True, 3.0, i) for i in range(3)]
    if tool == "workers":
        submitted = []

        def submit(_fn, track):
            future = Future()
            submitted.append(track.ordinal)
            future.set_result(track.ordinal)
            return future

        pool = NS(size=2, acquire=lambda _: NS(submit=submit), release=lambda *a, **kw: None)
        stream = mood.measure_in_workers(
            tracks, (), (), "", 2, worker=lambda: None, pool=pool, scratch=tmp_path
        )
        assert check_waits(lambda: list(stream)) == [0, 1, 2]
        assert submitted == [0, 1, 2]
    elif tool == "mood":
        monkeypatch.setattr(mood, "_track_mood", lambda t, *_: t.ordinal)
        measure = mood._MoodMeasurer(quiet, (), lambda: False)
        measure._here = (None, "")
        assert check_waits(lambda: list(measure(tracks, 1))) == [0, 1, 2]
    elif tool == "tempo":
        monkeypatch.setattr(tempo, "_measure_track", lambda t, **_: t.ordinal)
        stream = tempo._measure_tracks(tracks, (), None, "", 1, lambda: False)
        assert check_waits(lambda: list(stream)) == [0, 1, 2]
    else:
        finder = NS(
            _options=NS(processes=1, ffmpeg=""),
            _cancelled=lambda: False,
            _after_read=lambda _: None,
        )
        stream = TrimFinder._read(finder, lambda t, **_: t.ordinal, tracks, tracks)
        assert [i for _, i in check_waits(lambda: list(stream))] == [0, 1, 2]


@pytest.mark.parametrize(
    "tool",
    [
        "fingerprint",
        "quality",
        "codec",
        "identity",
        "duplicate",
        "manifest",
        "backup",
        "credits",
        "tranche",
        "mp3",
        "aac",
        "mp3_hash",
        "aac_hash",
    ],
)
def test_whole_file_readers_wait(tmp_path, quiet, monkeypatch, tool):
    path = tmp_path / "song.mp3"
    path.write_bytes(b"synthetic")
    if tool in ("quality", "codec", "fingerprint"):

        class ReachedReader(Exception):
            pass

        def start(*args, **kwargs):
            raise ReachedReader

        monkeypatch.setattr(lossless_codec.subprocess, "Popen", start)
        adapter = ChromaprintAdapter(which=lambda _: "reader", runner=start)
        read = {
            "fingerprint": lambda: adapter.fingerprint(path, full_track=True),
            "quality": lambda: quality_analysis._run(
                [], timeout=1, max_stdout=1, is_cancelled=None
            ),
            "codec": lambda: lossless_codec.run_streaming(
                [], timeout=1, on_stdout=None, is_cancelled=None
            ),
        }[tool]
        with pytest.raises(ReachedReader):
            check_waits(read)
    else:
        read = {
            "identity": capture_source_identity,
            "duplicate": lambda p: FileReader._hash_file(None, str(p), None),
            "manifest": library_manifest.sha256_of,
            "backup": backup_comparison.sha256_of,
            "credits": lambda p: credits_audit.sha256_file(str(p)),
            "tranche": tranche_operations._sha256_file,
            "mp3": mp3_frame_gain._read_media,
            "aac": aac_global_gain._read_media,
            "mp3_hash": lambda p: (
                mp3_frame_gain._require_hash(p, 9, hashlib.sha256(b"synthetic").hexdigest(), None)
                is None
            ),
            "aac_hash": lambda p: (
                aac_global_gain._require_hash(p, 9, hashlib.sha256(b"synthetic").hexdigest(), None)
                is None
            ),
        }[tool]
        assert check_waits(lambda: read(path))


def test_quiet_cancels_waiting_without_taking_the_scans_slot(quiet):
    with ThreadPoolExecutor(1) as executor, work.read_slot():

        def cancel():
            with work.read_slot(lambda: True) as entered:
                return entered

        assert not executor.submit(cancel).result(timeout=2)
        # A helper nested in the same read must not wait on itself.
        with work.read_slot(lambda: True) as nested:
            assert nested
        assert work.submit_read(Future, lambda: True) is None


def test_mood_keeps_the_lane_until_each_worker_finishes(tmp_path, quiet):
    tracks = [tempo.BatchTrack(i, tmp_path / f"{i}.mp3", 1, 1, True, 3.0, i) for i in range(3)]
    first = Future()
    submitted = Event()

    def submit(_fn, track):
        if track.ordinal == 0:
            submitted.set()
            return first
        future = Future()
        future.set_result(track.ordinal)
        return future

    pool = NS(size=2, acquire=lambda _: NS(submit=submit), release=lambda *a, **kw: None)
    stream = mood.measure_in_workers(
        tracks, (), (), "", 2, worker=lambda: None, pool=pool, scratch=tmp_path
    )
    with ThreadPoolExecutor(1) as executor:
        reading = executor.submit(list, stream)
        try:
            assert submitted.wait(2)
            assert work.submit_read(Future, lambda: True) is None
        finally:
            first.set_result(0)
        assert reading.result(timeout=2) == [0, 1, 2]


@pytest.mark.parametrize("module", [aac_global_gain, mp3_frame_gain])
def test_quiet_allows_a_song_and_its_proof_to_finish_together(module, quiet, monkeypatch, tmp_path):
    both = Barrier(2)
    plan = 1.0 if module is aac_global_gain else NS(expected_sample_frames=1, channels=1, steps=0)

    def decode(path, ffmpeg, consume, stop):
        with work.read_slot(lambda: True) as entered:
            both.wait(timeout=2)
            assert entered, "the two halves of one check waited for each other"
            consume(bytes(module._PCM_WIDTH))

    monkeypatch.setattr(module, "_decode_pcm", decode)
    result = module._compare_pcm(tmp_path / "source", tmp_path / "stage", plan, "", None)
    assert result[0] == 0


@pytest.mark.parametrize(
    "reader",
    [
        "exact",
        "descriptor",
        "content",
        "stage",
        "decode",
        "copy",
        "name",
        "backup",
        "payload",
        "frame",
        "stereo",
    ],
)
def test_proofs_and_repairs_share_the_same_limit(tmp_path, quiet, monkeypatch, reader):
    from beatneat.application import (
        exact_duplicate_service,
        exact_files,
        interrupted_stage,
        sound_new_file,
        taken_names,
        truncated_frame_repair,
    )
    from beatneat.audio import backup_audio, decode_verify, media, stereo_signal
    from beatneat.filesystem import file_identity

    path = tmp_path / "song.mp3"
    path.write_bytes(b"synthetic" * 100)
    stamp = path.stat()
    candidate = NS(path=path, size_bytes=stamp.st_size, modified_time_ns=stamp.st_mtime_ns)
    monkeypatch.setattr(stereo_signal.subprocess, "run", lambda *a, **kw: True)
    with path.open("rb") as source:
        read = {
            "exact": lambda: exact_duplicate_service._hash_current_candidate(
                candidate, lambda: False
            ),
            "descriptor": lambda: file_identity.descriptor_digest(source.fileno(), path),
            "content": lambda: exact_files.descriptor_content(source.fileno()),
            "stage": lambda: interrupted_stage._content_digest(path),
            "decode": lambda: decode_verify._digest(path),
            "copy": lambda: sound_new_file.sha256_of(path),
            "name": lambda: taken_names._sha256_file(path),
            "backup": lambda: backup_audio._encoded_audio(path),
            "payload": lambda: media.media_audio_payload_digest(path),
            "frame": lambda: truncated_frame_repair._sha256(path),
            "stereo": lambda: stereo_signal._run([]),
        }[reader]
        assert check_waits(read)


@pytest.mark.parametrize(
    "kind",
    [
        "sound",
        "restore",
        "recover",
        "rollback",
        "file",
        "artwork",
        "stage",
        "cover",
        "review",
        "trim",
    ],
)
def test_song_proofs_share_the_scan_slot(tmp_path, quiet, monkeypatch, kind):
    from beatneat.application import (
        artwork_recovery,
        file_recovery,
        recovery_attention,
        review_recording,
        saved_cover_writes,
        sound_match,
        superseded_after_promotion,
        truncated_frame_repair,
    )
    from beatneat.automation import restore_undo_proof

    song = tmp_path / "song.mp3"
    data = b"synthetic" * 100
    song.write_bytes(data)
    other = tmp_path / "copy.mp3"
    other.write_bytes(data)
    stamp = song.stat()
    saved = NS(path=song, sealed_file=None, size_bytes=None)
    proof = (len(data), hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(
        review_recording, "chromaprint_adapter", lambda _: NS(fingerprint=lambda p: p)
    )
    with song.open("rb") as source:
        held = NS(path=song, info=stamp, fd=source.fileno())
        read = {
            "sound": lambda: sound_match._sound_digest(song),
            "restore": lambda: restore_undo_proof._bare_mp3_digest(song),
            "recover": lambda: recovery_attention._sha256(song),
            "rollback": lambda: file_recovery._content_digest(song),
            "file": lambda: file_recovery._inspect_copy(other, of=song, size=len(data), full=True),
            "artwork": lambda: artwork_recovery._is_partial_copy(
                other, of=song, size=len(data), strict=False
            ),
            "stage": lambda: superseded_after_promotion._own_staged_copy(song, proof),
            "cover": lambda: saved_cover_writes.require_as_applied(saved),
            "review": lambda: review_recording._measure(quiet, held),
            "trim": lambda: truncated_frame_repair.trim_truncated_final_frame_in_staged_copy(
                other, song, before_sha256="0" * 64
            ),
        }[kind]
        if kind == "trim":
            with pytest.raises(truncated_frame_repair.TruncatedFrameRepairError):
                check_waits(read)
            assert other.read_bytes() == data
        else:
            check_waits(read)


@pytest.mark.parametrize("kind", ["tags", "tags_open", "artwork", "level", "rescue", "pcm"])
def test_copying_a_song_uses_the_shared_lane(tmp_path, quiet, kind):
    from io import BytesIO

    from beatneat.application import (
        artwork_mutation,
        exact_files,
        interrupted_stage,
        metadata_mutation,
    )
    from beatneat.audio import pcm_trim
    from beatneat.automation import audio_leveling_writes

    song = tmp_path / "song.mp3"
    data = b"synthetic" * 100
    song.write_bytes(data)
    stage = tmp_path / "stage.mp3"
    folder = tmp_path / "saved"
    folder.mkdir()
    with song.open("rb") as source:
        opened = exact_files.Opened(source.fileno())
        output = BytesIO()
        copy = {
            "tags": lambda: metadata_mutation._copy_from_stable_handle(song, stage),
            "tags_open": lambda: metadata_mutation._copy_from_open_handle(song, opened, stage),
            "artwork": lambda: artwork_mutation._copy_from_open_handle(song, opened, stage),
            "level": lambda: audio_leveling_writes._copy_stage(song, stage),
            "rescue": lambda: interrupted_stage._copy_into(
                folder, song, len(data), hashlib.sha256(data).hexdigest()
            ),
            "pcm": lambda: pcm_trim._copy(source, output, 0, len(data)),
        }[kind]

        def still_waiting():
            assert not stage.exists() and not list(folder.iterdir()) and not output.getvalue()

        result = check_waits(copy, still_waiting)
        if kind == "rescue":
            stage = result
        assert (output.getvalue() if kind == "pcm" else stage.read_bytes()) == data
        assert song.read_bytes() == data


@pytest.mark.parametrize(
    "kind", ["mp3", "flac", "wav", "ogg", "m4a", "ape", "wma", "mka", "gain", "bpm"]
)
def test_tag_copy_itself_holds_a_lane(tmp_path, quiet, monkeypatch, kind):
    import shutil

    from tests.unit.application.test_v0760_bounded_staging import _values, _write_source

    from beatneat.audio import id3_writer, loudness_tags, musical_tags, synthetic_media

    suffix = "mp3" if kind in ("gain", "bpm") else kind
    song = tmp_path / f"song.{suffix}"
    stage = tmp_path / f"stage.{suffix}"
    make = {
        "mp3": _write_source,
        "flac": synthetic_media.write_flac,
        "wav": synthetic_media.write_wav,
        "ogg": synthetic_media.write_ogg_vorbis,
        "m4a": lambda path: synthetic_media.write_m4a(path, title="Old title"),
        "ape": synthetic_media.write_ape,
        "wma": synthetic_media.write_wma,
        "mka": synthetic_media.write_matroska,
    }
    make[suffix](song)
    before = song.read_bytes()
    occupied = []

    def watch(original):
        def copy(*args, **kw):
            occupied.append(work._READS._busy)
            return original(*args, **kw)

        return copy

    for name in ("copy2", "copyfileobj"):
        monkeypatch.setattr(shutil, name, watch(getattr(shutil, name)))
    if kind == "gain":
        loudness_tags.stage_loudness_copy(
            song, stage, None, clear=frozenset({"REPLAYGAIN_TRACK_GAIN"})
        )
    elif kind == "bpm":
        musical_tags.stage_musical_tag_copy(song, stage, bpm=120)
    else:
        id3_writer.stage_id3_copy(song, stage, _values())
    assert song.read_bytes() == before
    assert occupied and set(occupied) == {1}


def test_begun_undo_copy_is_checked_in_a_lane(tmp_path, quiet, monkeypatch):
    from beatneat.application import file_recovery

    original = tmp_path / "song.mp3"
    original.write_bytes(b"synthetic")
    staged = tmp_path / "stage.mp3"
    copy = tmp_path / f".{staged.name}.{'a' * 32}.tmp"
    copy.write_bytes(original.read_bytes())
    checks = []

    def inspect(path, check):
        with path.open("rb") as stream:
            checks.append(check(stream.fileno()))

    monkeypatch.setattr(file_recovery, "remove_verified_file_by_handle", inspect)
    check_waits(
        lambda: file_recovery._remove_begun_undo_copy(
            NS(payload={"staged": str(staged)}), NS(backup_path=original)
        )
    )
    assert checks == [True]


@pytest.mark.parametrize("kind", ["move", "crc"])
def test_matroska_cluster_reads_wait(tmp_path, quiet, kind):
    from beatneat.audio import matroska_layout as layout

    stage = tmp_path / "stage.mka"
    stage.write_bytes(b"synthetic")
    if kind == "move":
        plan = layout.Plan((layout.Piece(0, 8, old_start=1),), new_size=8, moved=True)
        check_waits(lambda: layout.apply_plan(stage, plan))
        assert stage.read_bytes() == b"ynthetic"
    else:
        with stage.open("rb") as stream:
            assert check_waits(lambda: layout._crc_range(stream, 0, 9, 0))


def test_sound_preparation_waits_for_the_scan_and_releases_before_yield(tmp_path, quiet):
    from beatneat.audio.sound_engine import FfmpegSoundEngine, whole_file

    song = tmp_path / "song.mp3"
    song.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 256)
    graph = whole_file(song, 256 * 1152, 44100, codec="mp3")
    codec = NS(availability=lambda: NS(available=True, ffmpeg="unused"))
    engine = FfmpegSoundEngine(codec=codec, fingerprints=None)

    def prepare():
        with engine._steady(graph, 2, None) as ready:
            return ready.pieces[0].path

    def take_lane():
        with work.read_slot() as acquired:
            return acquired

    assert check_waits(prepare) == song
    with ThreadPoolExecutor(1) as pool, engine._steady(graph, 2, None):
        assert pool.submit(take_lane).result(timeout=2)


def test_cancelling_a_queued_glitch_check_does_not_start_a_late_read(quiet, monkeypatch):
    from beatneat.automation import decode_verify_runs as runs

    waiting = Event()
    cancelled = Event()
    opened = Event()
    take = work._READS.take

    def entering(should_stop):
        waiting.set()
        return take(should_stop)

    def check(path, size, mtime):
        opened.set()
        return path, None, 0, "unavailable"

    item = ("queued.mp3", 1, 1)
    monkeypatch.setattr(runs, "check_stream_detached", check)
    with ThreadPoolExecutor(1) as executor:
        with work.read_slot():
            monkeypatch.setattr(work._READS, "take", entering)
            outcomes = runs.DecodeVerifyRuns._stream_outcomes([item], 1, cancelled.is_set)
            task = executor.submit(list, outcomes)
            assert waiting.wait(3)
            cancelled.set()
            assert wait([task], timeout=3).done, "Cancel must not wait for another tool"
            assert task.result() == []
        helper = runs._WALK_HELPERS[runs._walk_key(item[0])]
        helper.join(3)
        assert not helper.is_alive() and not opened.is_set()


def test_quiet_glitch_check_can_finish_with_a_single_read_slot(tmp_path, quiet):
    from beatneat.automation.decode_verify_runs import DecodeVerifyRuns

    song = tmp_path / "single.mp3"
    song.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 1000)
    stamp = song.stat()
    item = (str(song), stamp.st_size, stamp.st_mtime_ns)
    cancel = Event()
    with ThreadPoolExecutor(1) as executor:
        task = executor.submit(list, DecodeVerifyRuns._stream_outcomes([item], 1, cancel.is_set))
        try:
            assert wait([task], timeout=3).done, "The waiting caller must not hold the only slot"
            [(path, result, read, error)] = task.result()
            assert path == str(song) and error is None and read > 0
            assert result.state == "checked"
        finally:
            cancel.set()


@pytest.mark.parametrize("kind", ["wav", "duration", "continuity", "detached"])
def test_direct_sample_and_frame_walks_wait(tmp_path, quiet, kind):
    import wave

    from beatneat.audio import decode_verify, mpeg_duration, song_sound

    if kind == "wav":
        song = tmp_path / "song.wav"
        with wave.open(str(song), "wb") as data:
            data.setparams((2, 2, 44100, 0, "NONE", ""))
            data.writeframes(bytes(4096))
        assert check_waits(lambda: song_sound._read_wav(song, 2, 44100, None, None))
        return
    song = tmp_path / "song.mp3"
    song.write_bytes((bytes.fromhex("fffb9064") + bytes(413)) * 1000)
    stamp = song.stat()
    read = {
        "duration": lambda: mpeg_duration.measure_mpeg_duration(
            song, header_seconds=5.0, header_bitrate=96000, frame_offset=0, has_vbr_header=False
        ),
        "continuity": lambda: decode_verify._continuity(song, "mp3", None),
        "detached": lambda: decode_verify.check_stream_detached(
            str(song), stamp.st_size, stamp.st_mtime_ns
        ),
    }[kind]
    assert check_waits(read)


@pytest.mark.parametrize(
    "kind", ["flac", "mp3", "mp4", "ape", "asf", "ogg", "aiff", "wav", "wv", "mka", "kept"]
)
def test_direct_audio_checks_wait_before_opening_the_file(tmp_path, quiet, kind):
    from beatneat.audio import aiff_media, matroska_layout, wav_media, wavpack_media
    from beatneat.audio.ape_media import ape_audio_payload_digest
    from beatneat.audio.asf_media import asf_audio_payload_digest
    from beatneat.audio.flac_media import flac_audio_payload_digest
    from beatneat.audio.id3_writer import ID3WriteError, mp3_audio_payload_digest
    from beatneat.audio.mp4_writer import mp4_media_payload_digest
    from beatneat.audio.ogg_media import ogg_audio_payload_digest

    reader = {
        "ape": ape_audio_payload_digest,
        "asf": asf_audio_payload_digest,
        "ogg": ogg_audio_payload_digest,
        "aiff": aiff_media.BACKEND.audio_payload_digest,
        "wav": wav_media.BACKEND.audio_payload_digest,
        "wv": wavpack_media.BACKEND.audio_payload_digest,
        "mka": matroska_layout.audio_digest,
        "kept": matroska_layout.kept_digest,
        "flac": flac_audio_payload_digest,
        "mp3": mp3_audio_payload_digest,
        "mp4": mp4_media_payload_digest,
    }[kind]
    with pytest.raises((OSError, ID3WriteError)):
        check_waits(lambda: reader(tmp_path / f"missing.{kind}"))
