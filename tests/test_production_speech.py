"""Exercise voice build inputs without network access."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.production import speech


class Speech(unittest.TestCase):
    def test_download_and_cache_are_both_verified(self):
        with tempfile.TemporaryDirectory() as work:
            cache = Path(work)
            src = cache / "source"
            digest = hashlib.sha256(b"approved").hexdigest()
            with patch.dict(speech.INPUTS, {"test": (src.as_uri(), digest)}):
                src.write_bytes(b"wrong")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    speech.fetch(cache, "test")
                self.assertFalse((cache / digest).exists())
                src.write_bytes(b"approved")
                cached = speech.fetch(cache, "test")
                src.unlink()
                self.assertEqual(speech.fetch(cache, "test").read_bytes(), b"approved")
                cached.write_bytes(b"wrong")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    speech.fetch(cache, "test")

    def test_older_reborn_does_not_reuse_stale_voice_files(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "voice-root").mkdir()
            speech.stage(root, root / "cache", root, "unused")
            self.assertFalse((root / "voice-root").exists())
            self.assertFalse((root / "cache").exists())
