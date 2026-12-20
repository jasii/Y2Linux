"""Compatibility with older players and failure handling for Spotify staging."""
from pathlib import Path
import tempfile
import unittest

from tools.production import spotify


class SpotifyStage(unittest.TestCase):
    def test_daemon_inputs_ship_with_the_platform(self):
        directory = Path(__file__).resolve().parents[1] / "tools/production/spotifyd"
        self.assertEqual(spotify.ASSETS, directory)
        for name in (*spotify.PATCHES, "rs.spotifyd.conf"):
            with self.subTest(name=name):
                self.assertTrue((directory / name).is_file())

    def test_old_reborn_removes_helpers_without_sdk_or_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            root = out / "spotify-root"
            root.mkdir()
            (root / "obsolete").touch()
            spotify.stage(out, out / "cache", out, True)
            self.assertFalse(root.exists())
            self.assertFalse((out / "cache").exists())

    def test_supported_player_requires_working_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            module = out / "crates/reborn-platform/src/spotify.rs"
            module.parent.mkdir(parents=True)
            module.touch()
            with self.assertRaises(FileNotFoundError):
                spotify.stage(out, out / "cache", out, False)
            self.assertFalse((out / "spotify-root").exists())

    def test_reject_corrupt_archive_before_unpacking(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / spotify.SHA).write_bytes(b"bad download")
            with self.assertRaisesRegex(ValueError, "Corrupt spotifyd cache"):
                spotify.source(out, out)
            self.assertFalse((out / ("spotifyd-" + spotify.REV)).exists())
