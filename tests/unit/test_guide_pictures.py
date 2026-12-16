"""Test the BeatNeat guide's capture plan and isolation without launching the desktop."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from scripts import guide_pictures as pictures


class GuidePicturesTest(unittest.TestCase):
    def test_every_guide_picture_has_a_daylight_and_midnight_capture(self) -> None:
        files = {
            p.name
            for p in (Path(__file__).parents[2] / "docs/images").glob("*.png")
            if p.name.endswith(("-midnight.png", "-daylight.png"))
            # 0.9.0: the README's drawn artwork (readme-*) is designed, not captured from the app.
            and not p.name.startswith("readme-")
        }
        plan = pictures.picture_names()
        self.assertEqual(len(plan), 36)
        for view in (
            "status-icon",
            "earlier-commands",
            "album-picture-undo",
            "home",
            "albums",
            "analytics",
            "genre-explorer",
            "settings",
            "guide",
        ):
            for theme in ("daylight", "midnight"):
                self.assertIn(f"{view}-{theme}.png", plan)
        self.assertEqual(set(plan), files)
        self.assertEqual(
            {name.removesuffix("-midnight.png") for name in plan if name.endswith("-midnight.png")},
            {name.removesuffix("-daylight.png") for name in plan if name.endswith("-daylight.png")},
        )

    def test_display_replaces_only_the_fictional_library_and_rejects_leaks(self) -> None:
        root = Path("hidden") / "capture"
        song = root / "library" / "Dawn.mp3"
        self.assertEqual(pictures.caption(str(song), root), r"C:\Music\Dawn.mp3")
        self.assertEqual(pictures.caption("The Paper Lanterns", root), "The Paper Lanterns")
        for bad in (root / "other", root / "library-old", root / "library" / ".." / "away"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pictures.caption(str(bad), root)

    def test_no_network_or_external_process_is_allowed(self) -> None:
        guard = pictures.CaptureGuard(Path.cwd())
        for event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen"):
            with self.subTest(event=event), self.assertRaises(PermissionError):
                guard.hook(event, (None, ("localhost", 12345)))

    def test_databases_and_writes_stay_in_the_new_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "output"
            root.mkdir()
            guard = pictures.CaptureGuard(root)
            allowed = root / "example"
            guard.hook("open", (allowed, "wb", os.O_WRONLY))
            guard.hook("sqlite3.connect", (allowed.as_uri() + "?mode=ro",))
            for outside in (root.with_name("output-2"), root / ".." / "other"):
                for event, args in (
                    ("open", (outside, "wb", os.O_WRONLY)),
                    ("os.rename", (allowed, outside)),
                    ("os.remove", (outside,)),
                    ("sqlite3.connect", (outside,)),
                    ("sqlite3.connect", (outside.as_uri(),)),
                    ("open", (outside.with_suffix(".mp3"), "rb", os.O_RDONLY)),
                    ("open", (os.fsencode(outside.with_suffix(".flac")), "rb", os.O_RDONLY)),
                    ("os.truncate", (outside, 0)),
                ):
                    with (
                        self.subTest(event=event, path=outside),
                        self.assertRaises(PermissionError),
                    ):
                        guard.hook(event, args)

    def test_every_attempt_gets_a_fresh_staging_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            first = pictures.new_output(project)
            first_file = first / "review-midnight.png"
            first_file.write_bytes(b"previous capture")
            again = pictures.new_output(project)
            self.assertNotEqual(again, first)
            self.assertEqual(again.parent, project / "build")
            self.assertFalse(any(again.iterdir()))
            self.assertEqual(first_file.read_bytes(), b"previous capture")
