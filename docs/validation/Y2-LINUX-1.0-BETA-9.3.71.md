# Y2Linux 1.0 Beta 9.3.71: internet radio keeps playing with the screen off

Release `1.0.0-beta.9.3.71`, Y2Reborn `1.0.0-beta.9.3.71`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.71`, update
sequence 22900, root `2026.08-platform-v1.347`. GitHub release `baseline-324` (build 324). Previous release:
[Beta 9.3.70](Y2-LINUX-1.0-BETA-9.3.70.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In short

- **Internet radio no longer stops after two or three minutes.** With the screen off, a station often went silent
  a few minutes in and Now Playing showed an error, although Wi-Fi was still connected. When a station's stream paused
  for a few seconds (a short network hiccup, or the player reconnecting to the station), the player took the gap for
  headphones that had stopped taking sound, and stopped. Now it waits for the station and plays on when the sound
  comes back. Thanks to the user whose error report showed it.

## How it was tested

- The platform gate, the Reborn tests and the release image tests passed. New tests: sound that comes back after the
  stream ran dry plays on; a headphone output that takes nothing of the waiting sound for 3 seconds still counts as
  stuck, as before; nothing waiting is never stuck.
- Not yet tried on the developer's player: it needs a station playing with the screen off for several minutes.

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- Everything listed for [Beta 9.3.70](Y2-LINUX-1.0-BETA-9.3.70.md#known-issues) still applies.
- Why a station's stream pauses a couple of minutes after the screen goes off is not known yet; the player now rides
  over those pauses instead of stopping.

## Technical appendix

- Report 97765100 (install 53e2c42e, 9.3.70, wired, on battery): its Reborn diagnostics show three stations each end
  110–170 s after `screen_blank` with `alsa xrun` (-32, recovered) and `alsa closed` at the same moment; playback
  `state: error` at 168 s; `playback_errors` 0, `audio_recoveries` = `audio_xruns` = 6; Wi-Fi `COMPLETED`, no
  `idle_power_down` (radio counts as in use).
- Cause, Reborn `playback/output.rs` (since the 2026-10-30 split, `a3c7c90d`): "audio write made no progress for 3s"
  was measured from the last successful write. After the decoder ran dry (the fetcher reconnecting, `BACKOFF_S`), the
  first write of the next block hit the underrun, `rb_sink_recover` returned 0 frames, and the clock was already past
  3 s: `PlaybackError`, sink dropped. Local files never run dry, so only radio was hit.
- Fix, Reborn `09b82050`: `Playing::accept` starts the clock when a block is taken in; `Playing::write_stuck` checks
  a pending block against `WRITE_STUCK` (3 s); `Playing::new` replaces the inline construction. Tests
  `audio_after_a_stream_ran_dry_starts_the_no_progress_clock_over`,
  `a_sink_that_takes_nothing_of_a_waiting_block_is_still_stuck`, `nothing_waiting_is_never_stuck`.
- Open: the cause of the stall itself (no fetcher reconnect events are logged; the syslog did not cover that boot).
- Images built from Linux `025c310b`, Reborn `49c05d3b`.
