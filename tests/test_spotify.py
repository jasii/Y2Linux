"""Compatibility with older players and failure handling for Spotify staging."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_fetch_includes_host_dependencies_before_offline_arm_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "rust-toolchain.toml").write_text('channel = "stable"')
            (out / "crates/reborn-platform/src").mkdir(parents=True)
            (out / "crates/reborn-platform/src/spotify.rs").touch()
            with patch.object(spotify, "source", return_value=out), \
                    patch.object(spotify.shutil, "copy"), \
                    patch.object(spotify.subprocess, "check_output", return_value="/sdk"), \
                    patch.object(spotify.subprocess, "run") as run:
                spotify.stage(out, out / "cache", out, True)
            for build in run.call_args_list[1::2]:
                env = build.kwargs["env"]
                self.assertEqual(env["BINDGEN_EXTRA_CLANG_ARGS_armv7_unknown_linux_gnueabihf"],
                                 "--sysroot=/sdk -isystem /sdk/usr/include")
            commands = [call.args[0][1:] for call in run.call_args_list]
            self.assertEqual([cmd[0] for cmd in commands], ["fetch", "build"] * 2)
            for fetch, build in zip(commands[::2], commands[1::2]):
                self.assertEqual(fetch, ["fetch", "--manifest-path", build[2], "--locked"])
                self.assertIn("--locked", build)
                self.assertIn("--offline", build)
                self.assertEqual(build[build.index("--target") + 1], spotify.TARGET)
