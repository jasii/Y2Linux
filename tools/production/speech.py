"""Prepare pinned offline English speech recognition for compatible Reborn builds."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SHERPA = "https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v2.0.4"
ORT = "https://raw.githubusercontent.com/microsoft/onnxruntime/v1.28.2"
SDK = "sherpa-onnx-v2.0.4-linux-arm-gnueabihf-shared"
MODEL = "sherpa-onnx-moonshine-tiny-en-quantized-2026-02-27"
HEADER = "sherpa-onnx/c-api/c-api.h"
INPUTS = {
    SDK: (f"{RELEASES}/v2.0.4/{SDK}.tar.bz2",
          "ee9d6eb4ed7c07992b03870181d41c7f488c6eef956810578c8746c8a464a8e8"),
    MODEL: (f"{RELEASES}/asr-models/{MODEL}.tar.bz2",
            "9ec31b342d8fa3240c3b81b8f82e1cf7e3ac467c93ca5a999b741d5887164f8d"),
    HEADER: (f"{SHERPA}/{HEADER}",
             "584fab7e0a2e5efc2655fcf181f5949bf2fb506fbec0994c042cdf57b3ed277b"),
    "LICENSE-sherpa": (f"{SHERPA}/LICENSE",
                       "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
    "LICENSE-onnx": (f"{ORT}/LICENSE",
                     "2f07c72751aed99790b8a4869cf2311df85a860b22ded05fa22803587a48922c"),
    "ThirdPartyNotices.txt": (f"{ORT}/ThirdPartyNotices.txt",
                              "0e07b95f3a8d6230037707c5c4a2b554d12c4cb67369669ac255635528ffcee2"),
}


def fetch(cache, name):
    url, digest = INPUTS[name]
    path = cache / digest
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=cache) as work:
            partial = Path(work) / "download"
            with urlopen(url, timeout=120) as response, partial.open("wb") as dest:
                shutil.copyfileobj(response, dest)
            verify(partial, name, digest)
            partial.replace(path)
    else:
        verify(path, name, digest)
    return path


def verify(path, name, digest):
    checksum = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            checksum.update(block)
    if checksum.hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {name} in {path}")


def unpack(path, prefix, names, dest):
    with tarfile.open(path, "r:bz2") as archive:
        for name in names:
            member = archive.getmember(f"{prefix}/{name}")
            if not member.isfile():
                raise ValueError(f"Expected regular speech asset {name}")
            with archive.extractfile(member) as src, (dest / name).open("wb") as out:
                shutil.copyfileobj(src, out)


def stage(reborn, cache, out, cc):
    script = reborn / "tools/build/stage-voice.sh"
    root = out / "voice-root"
    if root.exists():
        shutil.rmtree(root)
    if not script.is_file():
        print("Reborn has no stage-voice.sh, building without voice search", flush=True)
        return
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as work:
        assets = Path(work)
        unpack(fetch(cache, SDK), SDK + "/lib",
               ("libonnxruntime.so", "libsherpa-onnx-c-api.so"), assets)
        unpack(fetch(cache, MODEL), MODEL,
               ("encoder_model.ort", "decoder_model_merged.ort", "tokens.txt", "LICENSE"), assets)
        (assets / HEADER).parent.mkdir(parents=True)
        for name in (HEADER, "LICENSE-sherpa", "LICENSE-onnx", "ThirdPartyNotices.txt"):
            shutil.copyfile(fetch(cache, name), assets / name)
        staged = assets / "root"
        subprocess.run(["sh", script, assets, assets, staged], check=True,
                       env=dict(os.environ, VOICE_CC=cc, Y2_MIC_DIAGNOSTIC="0"))
        if not (staged / "usr/lib/y2-speech/transcribe").is_file():
            raise ValueError("Missing speech recognizer")
        staged.rename(root)
