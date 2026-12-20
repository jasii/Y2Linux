#!/bin/sh
set -eu
target=$1
project=$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)
# Re-running Buildroot may retain these exact production-owned symlinks.
for pair in 'etc/dropbear:/data/ssh/host-keys' 'root/.ssh:/data/ssh/authorized_keys.d'; do
    name=${pair%%:*}; expected=${pair#*:}
    if [ -L "$target/$name" ] && [ "$(readlink "$target/$name")" = "$expected" ]; then
        unlink "$target/$name"
        mkdir -p "$target/$name"
    fi
done
# Use canonical base package/service/module installation, with no developer key.
unset Y2_PUBLIC_KEY_FILE
sh "$project/buildroot/board/y2/post-build.sh" "$target"
# Fresh output required: never sanitize or reuse a live system tree.
[ ! -e "$target/root/.ssh/authorized_keys" ]
rmdir "$target/etc/dropbear" "$target/root/.ssh"
ln -s /data/ssh/host-keys "$target/etc/dropbear"
ln -s /data/ssh/authorized_keys.d "$target/root/.ssh"
mkdir -p "$target/data" "$target/media/sd" "$target/etc/y2linux"
printf '%s\n' 1 > "$target/etc/y2linux/layout-version"
if [ -x "$target/usr/libexec/reborn-splash" ]; then
    printf '%s\n' "${Y2_BUILD_ID:?Explicit build identity required}" > "$target/etc/y2linux/build-id"
    sed -i 's@::sysinit:/etc/init.d/rcS@::sysinit:/usr/libexec/reborn-boot-services@' "$target/etc/inittab"
elif [ -x "$target/usr/bin/reborn" ]; then
    printf '%s\n' Y2LINUX-REBORN-BASELINE-01 > "$target/etc/y2linux/build-id"
else
    printf '%s\n' Y2LINUX-GPU-02 > "$target/etc/y2linux/build-id"
fi
cp "$Y2_ARTIFACT_DIR/versions.json" "$target/etc/y2linux/versions.json"
git -C "$project" show -s --format=%ct HEAD > "$target/etc/y2linux/build-epoch"
rm -f "$target/etc/resolv.conf"
ln -s /run/y2/resolv.conf "$target/etc/resolv.conf"
# Data is already identity-checked and mounted before switch_root. Generate
# per-device seeds there; never ship a seed shared by multiple devices.
mkdir -p "$target/etc/default"
printf '%s\n' 'SEEDRNG_ARGS="--seed-dir=/data/system/entropy"' > "$target/etc/default/seedrng"
mv "$target/etc/init.d/S01seedrng" "$target/etc/init.d/S03seedrng" 2>/dev/null || :
install -m 644 "$project/initramfs/production/storage.sh" "$target/usr/lib/y2-storage.sh"
# Never package host private keys, device calibration, or a universal login key.
# Older Reborn releases have no Spotify tools. Do not carry a stale executable
# or bus policy into their images when reusing a Buildroot output.
rm -f "${target:?}/usr/bin/spotifyd" "$target/usr/bin/reborn-spotify-metadata" \
    "$target/usr/share/dbus-1/system.d/rs.spotifyd.conf"
rm -rf "${target:?}/usr/share/licenses/y2-spotify"
if [ -d "$Y2_ARTIFACT_DIR/spotify-root" ]; then
    cp -a "$Y2_ARTIFACT_DIR/spotify-root/usr/." "$target/usr/"
fi
# Rebuild the private runtime on every userspace build, including resumed builds.
rm -rf "${target:?}/usr/lib/y2-speech"
if [ -d "$Y2_ARTIFACT_DIR/voice-root" ]; then
    test -e "$target/usr/bin/arecord" || test -L "$target/usr/bin/arecord"
    cp -a "$Y2_ARTIFACT_DIR/voice-root/usr/lib/y2-speech" "$target/usr/lib/"
fi
install -m 755 "$Y2_ARTIFACT_DIR/y2-platform-start" "$target/usr/sbin/y2-platform-start"
# The platform is the Rust y2-platform (package y2-platform, docs/planning/PLATFORM-RUST-PORT-PLAN.md);
# there is no Python on the player. Its other names are links it answers to by argv[0].
[ "$(head -c 4 "$target/usr/sbin/y2-platform" 2>/dev/null)" = "$(printf '\177ELF')" ] ||
    { echo 'post-build: /usr/sbin/y2-platform is not the Rust y2-platform binary' >&2; exit 1; }
rm -rf "$target/usr/lib/y2-platform"
for command in y2-status y2-health y2-suspend-record y2-power-audit; do
    ln -sfn y2-platform "$target/usr/sbin/$command"
done
install -m 644 "$project/platform/capabilities.json" "$target/etc/y2linux/capabilities.json"
codec_profile=sbc-only
if grep -qx 'BR2_PACKAGE_Y2_CODEC_EXPERIMENTS=y' "$Y2_ARTIFACT_DIR/buildroot/.config"; then
    # RELEASE-49: without aptX this is the public codec set (SBC, AAC, LDAC).
    if grep -qx 'BR2_PACKAGE_Y2_CODEC_APTX=y' "$Y2_ARTIFACT_DIR/buildroot/.config"; then
        codec_profile=owner-private-integration
    else
        codec_profile=public
    fi
fi
python3 "$project/tools/production/codec_manifest.py" "$Y2_ARTIFACT_DIR/buildroot/build/bluez-alsa-5.0.0" \
    --profile "$codec_profile" --daemon-args "$target/etc/y2linux/bluetooth-daemon.args" \
    > "$target/etc/y2linux/bluetooth-codecs.json"
for command in poweroff reboot; do
    rm -f "$target/sbin/$command"
    ln -s ../usr/sbin/y2-platform "$target/sbin/$command"
done
# No Python interpreter or library may remain (phase 6).
if [ -e "$target/usr/bin/python3" ] || ls -d "$target"/usr/lib/python3* >/dev/null 2>&1; then
    echo 'post-build: Python is still in the image' >&2; exit 1
fi
install -m 755 "$Y2_ARTIFACT_DIR/y2-usb-status" "$target/usr/sbin/y2-usb-status"
printf '%s\n' y2-platform-v1 > "$target/etc/y2linux/platform-contract"
# The one OpenSSH build directory of this configuration (version follows Buildroot's pin).
set -- "$Y2_ARTIFACT_DIR"/buildroot/build/openssh-[0-9]*/sftp-server
[ "$#" -eq 1 ] && [ -f "$1" ] || { echo "expected exactly one OpenSSH sftp-server build: $*" >&2; exit 1; }
install -m 755 "$1" "$target/usr/libexec/y2-sftp-server"
install -m 644 "$project/tools/update/trust.json" "$target/etc/y2linux/update-trust.json"
install -m 644 "$project/tools/update/channel.json" "$target/etc/y2linux/update-channel.json"
# Last.fm: the owner's app key when the build has one (tools/production/build.py).
rm -f "$target/usr/share/reborn/lastfm-api.json"
if [ -f "$Y2_ARTIFACT_DIR/lastfm-api.json" ]; then
    install -D -m 600 "$Y2_ARTIFACT_DIR/lastfm-api.json" "$target/usr/share/reborn/lastfm-api.json"
fi
# Error reports: the receiver's upload key when the build has one (tools/production/build.py).
rm -f "$target/usr/share/y2linux/report-upload.json"
if [ -f "$Y2_ARTIFACT_DIR/report-upload.json" ]; then
    install -D -m 600 "$Y2_ARTIFACT_DIR/report-upload.json" "$target/usr/share/y2linux/report-upload.json"
fi
python3 - "$target/etc/y2linux" <<'PYUPDATE'
import json, pathlib, sys
root=pathlib.Path(sys.argv[1]); versions=json.loads((root/'versions.json').read_text())
caps=json.loads((root/'capabilities.json').read_text())
caps['platform_version']=versions['release_version']
(root/'capabilities.json').write_text(json.dumps(caps, indent=2)+'\n')
# OTA-35: full-system packages; the installed release's own sequence is the
# downgrade floor until a recovery install records a higher accepted one.
(root/'update-compat.json').write_text(json.dumps(dict(schema=2, product='Y2',
    hardware_revision='innioasis-y2-mt6582', kernel=versions['kernel_version'],
    rootfs_contract='y2-platform-v1', layout_schema=1, data_schema=1, recovery_api=1,
    sequence=versions.get('update_sequence', 0),
    feature_contract_version=versions.get('feature_contract_version', 1),
    battery_profile_schema=versions.get('battery_profile_schema', 1),
    low_battery_policy_schema=versions.get('low_battery_policy_schema', 1)), separators=(',',':')))
PYUPDATE
# Keep bond writers stopped when an owner reset was interrupted. Match the
# pinned upstream service's explicit function, and reject an unknown structure.
python3 "$project/tools/production/service_guards.py" "$target/etc/init.d/S40bluetoothd"
# RELEASE-49: no MediaTek radio firmware in any image (it may not be
# redistributed). Each player keeps the reviewed files from its owner's copy on
# Y2DATA; the kernel and y2-factory find them through this link.
rm -rf "$target/lib/firmware/mediatek/mt6582"
mkdir -p "$target/lib/firmware/mediatek"
ln -s /data/firmware/mt6582 "$target/lib/firmware/mediatek/mt6582"
# D-Bus identity and all radio state are generated/persisted on Y2DATA.
[ ! -f "$target/var/lib/dbus/machine-id" ]
[ ! -f "$target/etc/machine-id" ]
