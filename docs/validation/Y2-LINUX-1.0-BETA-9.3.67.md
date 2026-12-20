# Y2Linux 1.0 Beta 9.3.67: Wi-Fi and Bluetooth setup and long USB copies

Release `1.0.0-beta.9.3.67`, Y2Reborn `1.0.0-beta.9.3.67`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.67`, update
sequence 22500, root `2026.08-platform-v1.343`. GitHub release `baseline-320` (build 320). Previous release:
[Beta 9.3.66](Y2-LINUX-1.0-BETA-9.3.66.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In short

- **system.img was ignored** (Y2Linux #180). On a new install the player's clock starts at the date the release
  was built, because it can't get the time from the internet without Wi-Fi. A `system.img` copied later carries
  the computer's date, so it looked like it came from the future. The player then thought the copy was still being
  written and waited forever. It now takes the copy as soon as it stops changing, whatever its date.
- **Wi-Fi and Bluetooth stayed off on some new players** (Y2Reborn #286). A Y2 from a recent batch has factory data
  in a storage area that was empty on every earlier player. Y2Linux didn't know that data and refused to start the
  radios rather than guess. Now they start with the same standard settings every other player uses. The factory
  data is left exactly as it is (Y2Linux only ever reads it), and its layout is noted in the log so it can be
  understood later.
- **Long USB copies broke off** (Y2Linux #117). During a big copy the player sometimes dropped the connection and the
  computer lost the drive. For each copy the player needs a 64 KB piece of free memory in one block. When the memory
  was full of recently copied files, there was briefly none, and the copy program gave up. It now waits a moment and
  tries again. Nothing from the computer is lost by waiting.

## How it was tested

- The platform gate, the Reborn tests and the 589 release image tests passed. New tests: a copy dated 33 hours ahead
  is taken on the second look; a filled factory area starts the radios, stays unchanged, and only its layout is
  logged.
- On the developer's player, with this release:
  - a stock `system.img` dated 33 hours ahead of the player's clock, put in the Firmware folder, was judged and
    removed on the second look.
  - a 518 MB copy over USB (MTP) from Linux finished in 25 s.
  - Wi-Fi and Bluetooth started as before.
- Not tested on a device: the moment the memory runs out during a copy (it can't be caused on demand), and a player
  with filled factory data (the developer's player doesn't have it).

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

A player without Wi-Fi yet can't update over the air: install this release with the Innioasis Updater CE or SP
Flash Tool, then copy `system.img` again.

## Known issues

- Everything listed for [Beta 9.3.65](Y2-LINUX-1.0-BETA-9.3.65.md#known-issues) still applies.
- A player with filled factory data runs its radios on standard settings, not its own factory calibration, until
  that format is decoded.

## Technical appendix

- #180, Linux `aed2c98f`: `radiofw/copy.rs` `seen()` counted `now - mtime < 5 s` as arriving, which is always true
  for an mtime ahead of the clock (clock `build_floor`, copy dated by the computer). Arriving is now `0 ≤ age < 5 s`;
  the unchanged `[size, mtime]` between two passes still gates the scan. Evidence: reports 425a8884/10aea8be
  (9.3.64): `radio-firmware.json` `Missing` with `seen` = 859 832 320 bytes at 2026-12-11 07:53 UTC, clock
  2026-12-09 22:40 (`build_floor`). Test: `a_copy_dated_ahead_of_the_player_clock_is_taken_on_the_second_pass`.
- #117, Linux `23c62e9f`, `buildroot/package/y2-mtp/0008-y2-mtp-wait-for-memory.patch`: FunctionFS `ffs_epfile_io`
  allocates the read bounce buffer (`slot_size`, 64 KiB, order 4) before `usb_ep_queue`, so `-ENOMEM` consumes
  nothing. `y2_rx` retries the same size every 20 ms for up to 15 s instead of setting `failed`; a shorter read
  would end a known-size SendObject (`length < capacity`). Evidence: `y2_rx: page allocation failure: order:4` then
  `gadget_unbound` on 552e2b34 (9.3.65); the failure appears on 6 installs, 9.3.30–9.3.65 (0e2c6817 on 9.3.30).
- Y2Reborn #286, Linux `e1d8fb6c`: `tools/connectivity/factory.c` no longer fails on a nonempty NVRAM backup. It
  uses `WIFI.defaults`/`BT.defaults`, writes `factory_backup=unknown_unused` to the provider status and logs
  `NVRAM backup not empty and not decoded` with runs of nonzero 512-byte sectors and a run's first four bytes only
  when they are `[A-Za-z0-9_]`. Evidence: report c60854cd (7be2f864, 9.3.65): `nonempty/unknown factory backup:
  records must be mapped first`, radio core never activated.
- Images built from Linux `f95ab003`, Reborn `f50be32`.
