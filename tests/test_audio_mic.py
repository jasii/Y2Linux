"""Exercise the analog microphone sequence against fault-injected regmaps."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Microphone(unittest.TestCase):
    def test_masked_rollback(self):
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / 'mic'
            for option in [[], ['-DCONFIG_SND_SOC_Y2_MIC']]:
                subprocess.run(['clang', '-Wall', '-Wextra', '-Werror',
                                '-I' + str(ROOT / 'kernel/audio'),
                                '-I' + str(ROOT / 'kernel/platform'), *option,
                                str(ROOT / 'tests/mic_sequence.c'), '-o', exe], check=True)
                subprocess.run([exe], check=True)

    def test_level_check(self):
        import os
        import struct

        script = (ROOT / 'tools/audio/y2-mic-check').read_text()
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            script = script.replace('/proc/asound/pcm', 'pcm').replace('/proc/mounts', 'mounts')
            script = script.replace('mktemp /tmp/', 'mktemp ./')
            (root / 'check').write_text(script)
            (root / 'mounts').write_text('tmpfs /tmp tmpfs rw 0 0\n')
            (root / 'arecord').write_text(
                '#!/bin/sh\n[ "$3" = "hw:0,3" ] || exit 9\ncat stream\n')
            (root / 'arecord').chmod(0o700)
            pcm = root / 'pcm'
            fm = '00-02: Y2 FM Capture (*) :  : capture 1\n'
            mic = '00-03: Y2 Mic Capture (*) :  : capture 1\n'
            pcm.write_text(fm + mic)
            stream = root / 'stream'
            signal = bytes(192000) + struct.pack('<hhhh', -900, 0, 900, 0) * 72000
            stream.write_bytes(signal)

            def run(*args):
                result = subprocess.run(['sh', 'check', *args], cwd=root, text=True,
                                        capture_output=True,
                                        env=dict(os.environ, PATH=work + ':' + os.environ['PATH']))
                self.assertEqual(list(root.glob('y2-mic.*')), [])
                return result

            self.assertEqual(run().returncode, 2)
            result = run('--record')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('speech 900.0', result.stdout)
            for data in (b'', bytes(768000), struct.pack('<hh', 32767, -32768) * 192000):
                stream.write_bytes(data)
                self.assertNotEqual(run('--record').returncode, 0)
            stream.write_bytes(signal)
            for devices in (fm, fm + mic + mic):
                pcm.write_text(devices)
                self.assertNotEqual(run('--record').returncode, 0)
