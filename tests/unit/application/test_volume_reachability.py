"""Synthetic namespace tests for volume outage routing on any test host."""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from beatneat.application import volume_reachability

_MOUNTINFO = (
    b"43 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
    b"45 43 8:1 /music /media/Music\\040Library rw shared:7 - ext4 /dev/sda1 rw\n"
    b"46 45 0:50 / /media/Music\\040Library/discs rw - nfs server:/discs rw\n"
    b"47 43 8:1 /notes /media/Music\\134Notes rw - ext4 /dev/sda1 rw\n"
    b"48 43 8:1 /clip.mp3 /media/Clip.mp3 ro - ext4 /dev/sda1 rw\n"
)


def _fake_linux(monkeypatch: pytest.MonkeyPatch, mountinfo: bytes | None) -> list[None]:
    reads: list[None] = []

    def read_mountinfo() -> bytes | None:
        reads.append(None)
        return mountinfo

    monkeypatch.setattr(volume_reachability, "_PLATFORM", "linux", raising=False)
    monkeypatch.setattr(volume_reachability, "_read_linux_mountinfo", read_mountinfo, raising=False)
    monkeypatch.setattr(volume_reachability.os.path, "ismount", lambda _path: False)
    return reads


def test_linux_bind_mount_is_probed_when_a_file_disappears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = _fake_linux(monkeypatch, _MOUNTINFO)
    probed = []

    def answers(root: Path) -> bool:
        probed.append(root)
        return root == Path("/")

    missing = FileNotFoundError(errno.ENOENT, "No such file")
    assert volume_reachability.unreachable_failure(
        "/media/Music Library/Album/missing.mp3", missing, answers=answers
    )
    assert probed == [Path("/media/Music Library")]
    assert len(reads) == 1


def test_linux_mount_lookup_uses_components_and_reads_one_table_per_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = _fake_linux(monkeypatch, _MOUNTINFO)
    assert volume_reachability.volume_roots(
        (
            "/media/Music Library/A/one.mp3",
            "//media/Music Library/B/two.mp3",
            "/media/Music Library/discs/three.mp3",
            "/media/Music Library Backup/four.mp3",
            "/media/Music\\Notes/five.mp3",
        )
    ) == [
        Path("/media/Music Library"),
        Path("/media/Music Library/discs"),
        Path("/"),
        Path("/media/Music\\Notes"),
    ]
    assert len(reads) == 1


def test_linux_ignores_submounts_hidden_by_a_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_linux(
        monkeypatch,
        _MOUNTINFO + b"55 45 0:51 / /media/Music\\040Library rw - tmpfs none rw\n"
        b"56 55 0:52 / /media/Music\\040Library/releases rw - nfs server:/releases rw\n",
    )
    assert volume_reachability.volume_root("/media/Music Library/discs/song.mp3") == Path(
        "/media/Music Library"
    )
    assert volume_reachability.volume_root("/media/Music Library/releases/song.mp3") == Path(
        "/media/Music Library/releases"
    )


@pytest.mark.parametrize("mountinfo", [None, b"43 0 8:1 / / rw - ext4\n"])
def test_linux_unavailable_mount_table_uses_native_fallback(
    monkeypatch: pytest.MonkeyPatch, mountinfo: bytes | None
) -> None:
    reads = _fake_linux(monkeypatch, mountinfo)
    mount = Path("/media/Music Library")
    monkeypatch.setattr(volume_reachability.os.path, "ismount", lambda path: path == mount)
    assert volume_reachability.volume_root("/media/Music Library/Album/song.mp3") == mount
    assert len(reads) == 1


def test_linux_mount_table_reader_allows_the_limit_and_rejects_partial_input(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    table = tmp_path / "mountinfo"
    table.write_bytes(_MOUNTINFO)
    monkeypatch.setattr(volume_reachability, "_PLATFORM", "linux", raising=False)
    monkeypatch.setattr(volume_reachability, "_MOUNTINFO", table, raising=False)
    monkeypatch.setattr(volume_reachability, "_MOUNTINFO_LIMIT", len(_MOUNTINFO), raising=False)
    monkeypatch.setattr(volume_reachability.os.path, "ismount", lambda _path: False)
    song = "/media/Music Library/Album/song.mp3"

    assert volume_reachability.volume_root(song) == Path("/media/Music Library")
    with table.open("ab") as stream:
        stream.write(b"x")
    assert volume_reachability.volume_root(song) == Path("/")
    table.unlink()
    assert volume_reachability.volume_root(song) == Path("/")


def test_volume_probe_accepts_a_regular_file_bind_mount(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_linux(monkeypatch, _MOUNTINFO)
    clip = tmp_path / "Clip.mp3"
    clip.write_bytes(b"synthetic clip")
    assert volume_reachability.volume_root("/media/Clip.mp3") == Path("/media/Clip.mp3")
    assert volume_reachability.volume_answers(clip)


def test_linux_mount_locality_uses_the_visible_filesystem_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_linux(
        monkeypatch,
        b"43 0 0:1 / / rw - overlay overlay rw\n"
        b"44 43 8:1 /library /opt/Local\\040Library rw - ext4 /dev/sda1 rw\n"
        b"45 43 0:50 / /mnt/Network rw - cifs //host/music rw\n"
        b"46 43 0:51 /subtree /mnt/NfsBind rw - nfs4 host:/music rw\n"
        b"47 43 0:52 / /mnt/Fuse rw - fuse.sshfs host:/media rw\n"
        b"48 45 0:53 / /mnt/Network/Local rw - tmpfs none rw\n"
        b"49 43 8:2 / /mnt/Custom rw - customfs /dev/sdb1 rw\n"
        b"50 43 0:54 / /mnt/Smb rw - smb3 //host/music rw\n",
    )

    def unexpected_probe(_path: str) -> bool:
        pytest.fail("Locality should come only from the process mount table.")

    monkeypatch.setattr(volume_reachability.os.path, "ismount", unexpected_probe)
    classify = volume_reachability.linux_mount_locality
    assert classify("/opt/Local Library/library.sqlite3") == "local"
    assert classify("/mnt/Network/library.sqlite3") == "remote"
    assert classify("/mnt/Smb/library.sqlite3") == "remote"
    assert classify("/mnt/NfsBind/library.sqlite3") == "remote"
    assert classify("/mnt/Network/Local/library.sqlite3") == "local"
    assert classify("/mnt/Fuse/library.sqlite3") == "unknown"
    assert classify("/mnt/Custom/library.sqlite3") == "unknown"
    assert classify("/mnt/Network Backup/library.sqlite3") == "unknown"
    assert classify("/cache/library.sqlite3") == "unknown"
    assert classify("/opt/Local Library/../library.sqlite3") == "unknown"
    assert classify("relative/library.sqlite3") == "unknown"

    # A table missing a mount's parent cannot prove that the local root owns this path.
    monkeypatch.setattr(
        volume_reachability,
        "_read_linux_mountinfo",
        lambda: (
            b"43 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
            b"45 99 0:50 / /mnt/Network rw - cifs //host/music rw\n"
        ),
    )
    assert classify("/mnt/Network/library.sqlite3") == "unknown"
