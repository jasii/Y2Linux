"""Build the two optional Spotify processes against the same ARM SDK as Reborn."""
import hashlib
import os
from pathlib import Path
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

ASSETS = Path(__file__).resolve().with_name("spotifyd")
PATCHES = ("0001-add-playcontexttrack-dbus-method.patch", "0002-sdk-openssl.patch")
REV = "c5b94367014856a8c541dea565cbd332e034fb9e"  # spotifyd 0.4.2
SHA = "d711e441d709e76f93b4ab297782d01dee6aa166e4015746fd5230d61fcaba71"
TARGET = "armv7-unknown-linux-gnueabihf"


def supported(reborn):
    return (reborn / "crates/reborn-platform/src/spotify.rs").is_file()


def source(cache, work):
    archive = cache / SHA
    if not archive.exists():
        with urlopen(f"https://codeload.github.com/Spotifyd/spotifyd/tar.gz/{REV}", timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != SHA:
            raise ValueError("Unexpected spotifyd source archive")
        archive.write_bytes(data)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA:
        raise ValueError(f"Corrupt spotifyd cache at {archive}")
    with tarfile.open(archive) as tar:
        tar.extractall(work, filter="data")
    daemon = work / f"spotifyd-{REV}"
    for patch in PATCHES:
        subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], cwd=daemon,
                       input=(ASSETS / patch).read_text(), text=True, check=True)
    return daemon


def stage(reborn, cache, out, ppd):
    root = out / "spotify-root"
    if root.exists():
        shutil.rmtree(root)
    if not supported(reborn):
        return
    metadata = reborn / "tools/spotify-metadata"
    sdk = out / "buildroot" / ("per-package/reborn/host" if ppd else "host")
    cc = sdk / "bin/arm-linux-gcc"
    sysroot = subprocess.check_output([cc, "-print-sysroot"], text=True).strip()
    cache.mkdir(parents=True, exist_ok=True)
    target = out / "spotify-target"
    # Match Buildroot's REBORN_CARGO even under a non-interactive CI shell.
    cargo = Path.home() / ".cargo/bin/cargo"
    cargo = str(cargo) if cargo.is_file() else "cargo"
    env = dict(os.environ, CC_armv7_unknown_linux_gnueabihf=str(cc),
               AR_armv7_unknown_linux_gnueabihf=str(sdk / "bin/arm-linux-ar"),
               CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER=str(cc),
               CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_RUSTFLAGS=(
                   "-C target-cpu=cortex-a7 -C link-arg=-Wl,-z,relro,-z,now"),
               # aws-lc 0.33 treats the SDK compiler's const warning as an error.
               CFLAGS_armv7_unknown_linux_gnueabihf=(
                   "-Wno-error=discarded-qualifiers -mtune=cortex-a7 -mfpu=neon-vfpv4 -mfloat-abi=hard"),
               CARGO_TARGET_DIR=str(target), CARGO_PROFILE_RELEASE_STRIP="symbols",
               # aws-lc runs libclang separately from the Buildroot GCC wrapper.
               BINDGEN_EXTRA_CLANG_ARGS_armv7_unknown_linux_gnueabihf=(
                   f"--sysroot={sysroot} -isystem {sysroot}/usr/include"),
               PKG_CONFIG_ALLOW_CROSS="1", PKG_CONFIG_SYSROOT_DIR=sysroot,
               PKG_CONFIG_LIBDIR=f"{sysroot}/usr/lib/pkgconfig:{sysroot}/usr/share/pkgconfig",
               PKG_CONFIG_PATH="", RUSTUP_TOOLCHAIN=toolchain(reborn))
    # Cargo discovers config from cwd. Keep these locked manifests separate
    # from Reborn's own offline source replacement and from the platform's.
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        daemon = source(cache, work)
        staged = work / "root/usr"
        (staged / "bin").mkdir(parents=True)
        for project, binary, flags in (
            (metadata, "reborn-spotify-metadata", ["-p", "reborn-spotify-metadata"]),
            (daemon, "spotifyd", ["--no-default-features", "--features", "dbus_mpris"]),
        ):
            manifest = ["--manifest-path", project / "Cargo.toml", "--locked"]
            # ARM-only fetch can miss host dependencies of build scripts and
            # proc macros. Populate the locked graph before going offline.
            subprocess.run([cargo, "fetch", *manifest],
                           cwd=work, env=env, check=True)
            subprocess.run([cargo, "build", *manifest, "--offline", "--release",
                            "--target", TARGET, *flags], cwd=work, env=env, check=True)
            shutil.copy(target / TARGET / "release" / binary, staged / "bin")
        policy = staged / "share/dbus-1/system.d"
        policy.mkdir(parents=True)
        shutil.copy(ASSETS / "rs.spotifyd.conf", policy)
        licenses = staged / "share/licenses/y2-spotify"
        licenses.mkdir(parents=True)
        shutil.copy(daemon / "LICENSE", licenses / "spotifyd")
        shutil.copy(metadata / "vendor/housecat/LICENSE", licenses / "housecat")
        shutil.copy(metadata / "vendor/housecat/NOTICE.md", licenses)
        staged.parent.rename(root)


def toolchain(reborn):
    for line in (reborn / "rust-toolchain.toml").read_text().splitlines():
        if line.strip().startswith("channel"):
            return line.split("=", 1)[1].strip().strip('"')
    raise ValueError("Missing Reborn Rust toolchain")
