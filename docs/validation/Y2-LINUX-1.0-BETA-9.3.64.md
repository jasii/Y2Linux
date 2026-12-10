# Y2Linux 1.0 Beta 9.3.64: skipping songs no longer keeps all four processor cores awake

Release `1.0.0-beta.9.3.64`, Y2Reborn `1.0.0-beta.9.3.64`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.64`, update
sequence 22200, root `2026.08-platform-v1.340`. GitHub release `baseline-317` (build 317). Previous release:
[Beta 9.3.63](Y2-LINUX-1.0-BETA-9.3.63.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In one paragraph

While music plays with the screen off, the player normally switches three of its four processor cores off and plays
on one. If the sound ever runs dry for a moment (an "underrun"), the player takes that as a sign that one core
is too few. It then keeps all four cores on, at a higher minimum speed, for five minutes. But skipping songs
quickly also causes short underruns, because each new song has to fill its buffer first. More cores don't
help with that. One player in the error reports skipped about one song a second at times, and spent 5.1 of its
9.3 hours of screen-off playback on four cores. Now an underrun in the first 2 seconds of a song no longer counts.

## What happened on that player

- 47 of its 50 underruns came less than 2 seconds after a new song started, during fast skipping.
- 44 of them happened with all four cores already on, so more cores could not have prevented them.
- Each one kept four cores on for another five minutes. The cores went off and on again 247 times in one day.
- Four cores on also stops the first core from using its deepest idle states (SLIDLE and DORMANT). So that player
  also spent only 0.1 % of its idle time in DORMANT.

Most players are not affected. In the median of 88 reported days with at least half an hour of screen-off music,
the four-core mode never came on, and the player played on one core 65 % of the time. In 7 of the 88 it covered
more than a quarter of the screen-off music. Only the one above was caused by skipping.

An underrun in the middle of a song still turns on four cores for five minutes, as before.

## How it was tested

- The platform gate, the Reborn tests and the 589 release image tests passed.
- A new test skips once a second for a minute, with an underrun on every second skip: four cores never come on.
  One underrun 30 s into a song still turns them on.
- On the developer's player, the release is installed. With the screen off, 60 skips (118 song starts)
  in a minute left it on one core, in the normal playback mode, and it stayed on one core afterwards. That player had no
  underruns during the test, so the new rule was not triggered on the device; the test above covers it.

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- Everything listed for [Beta 9.3.63](Y2-LINUX-1.0-BETA-9.3.63.md#known-issues) still applies.

## Technical appendix

- Y2Reborn `18235bd`: `XrunGuard::heavy(xruns, starts, now)` in `crates/reborn-platform/src/workload.rs` also
  reads the `playback_tracks_started` metric (sampled once a second in `main_loop.rs`). An `audio_xruns` increase
  within `STREAM_START_GRACE` (2 s) of a start increase no longer sets `XRUN_HEAVY` (300 s of `PlaybackHeavy`: four
  cores restored, 747.5 MHz floor, 1 ms CPU latency QoS). Test:
  `underruns_while_skipping_are_no_shortage_of_cores`.
- Evidence: report 6ac2f379 (9.3.58): `lease_seconds.PlaybackHeavy` 5.1 h of `dark_playing` 9.3 h, `park_count`
  247, cpu0 DORMANT 72.6 s of about 16 h idle. Fleet: 88 boots with ≥ 0.5 h `dark_playing`.
- Images built from Linux `925d7f82`, Reborn `93f6aa0`.
