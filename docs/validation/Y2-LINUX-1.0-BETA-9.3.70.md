# Y2Linux 1.0 Beta 9.3.70: Bluetooth volume and pairing fixes, lists keep their place, a heart for Favorites

Release `1.0.0-beta.9.3.70`, Y2Reborn `1.0.0-beta.9.3.70`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.70`, update
sequence 22800, root `2026.08-platform-v1.346`. GitHub release `baseline-323` (build 323). Previous release:
[Beta 9.3.69](Y2-LINUX-1.0-BETA-9.3.69.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In short

- **Volume on Bluetooth speakers that don't take volume from the player** (Y2Reborn #244). Some speakers and
  headphones (a JBL in the report) refuse the volume the player sends them. The player kept trying, and turning the
  wheel did nothing. Now the player notices the first refusal, remembers it for that speaker, and sets the volume
  itself, as it does for wired headphones.
- **Pairing a speaker again** (Y2Reborn #292). When a speaker had forgotten the player (for example after a reset
  or after being paired with a phone), it refused to connect, and choosing **Pair** on the player failed at once.
  Pair on a speaker the player already knows now forgets the old pairing, looks for the speaker again and pairs it
  fresh. Put the speaker in pairing mode first; if it can't be found within the usual time, the player says so.
- **Lists keep their place** (Y2Reborn #284). Music, Artists, Albums, Genres, Songs, Folders, an artist's or
  album's page, Audiobooks, Videos, Playlists and the radio lists now open on the row you left them on, also when
  you come back through Home rather than with Back. Settings and Search still start at the top, and the places are
  forgotten when the player restarts.
- **A heart on Favorites** (Y2Linux #178). In the hold menu of a song, Now Playing and a radio station, **Add to
  Favorites** shows an outlined heart and **Remove from Favorites** a filled one, in Now Playing's pink.
- **A skin's "no cover" picture no longer sticks** (follow-up to Y2Reborn #289). A cover that arrived late, a
  library update or waking the player now replaces the skin's "no cover" picture with the real cover.

## How it was tested

- The platform gate, the Reborn tests and the release image tests passed. New tests: a speaker that refuses volume
  falls back to the player's own volume, and Pair on a paired speaker forgets, finds and pairs it again (both
  against a simulated Bluetooth stack); lists going forward open on their remembered row; Favorites rows carry the
  heart; a found cover clears the "no cover" mark.
- On the developer's player, with this release: the update installed and was confirmed. Albums (Cover Flow, row 11
  of 355) and Songs opened on the same row after going Home and back in, and Music opened on the entry chosen last.
  A song's hold menu showed the outlined heart on Add to Favorites and the filled one after adding it.
- Not tried on a player: the two Bluetooth fixes, which need a speaker that refuses volume or one that forgot its
  pairing (covered by the simulated tests).

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- Everything listed for [Beta 9.3.69](Y2-LINUX-1.0-BETA-9.3.69.md#known-issues) still applies.
- A speaker marked as refusing volume keeps the player's own volume until it is forgotten and paired again.

## Technical appendix

- Y2Reborn #244, Linux `ddb313a6` (`platform/crates/y2-radiod/src/bt/`): `Kind::Volume(address)`; a MediaTransport1
  `Volume` set refused with `Operation not supported (-95)` sets `Record::no_absolute_volume` (journal
  `absolute_volume_refused`); `publish.rs` drops the device volume for such a record so Reborn's software volume
  applies, and `requests.rs volume()` refuses `no_absolute_volume`. Evidence: the reporter's journal had 723 failed of
  755 volume requests.
- Y2Reborn #292, same commit: `pair()` on a paired or bonded device calls `pair_again`: `forget`, scan, and
  `repair_found` pairs once the device reappears unpaired, or fails `pair_failed` after `PAIR_DEADLINE`. Evidence:
  the speaker's stale key (avdtp Permission denied (13)) and Pair on the bonded device picking LE,
  AuthenticationRejected after 55 ms. Fake BlueZ scenarios `a_refused_absolute_volume_falls_back_to_the_players` and
  `pair_on_paired_headphones_pairs_them_again`.
- Y2Reborn #284, Reborn `8f147e4e`: `NavigationState::remembered` (up to 32 screen-and-filter frames), stored on
  `go`/`back`/`home`, recalled by `go` for library screens; `go_to_origin` moves relative to the restored focus.
- Y2Linux #178, same commit: `SheetRow::icon`, `favorite_icon` for `fav_toggle` and the radio favourite keys,
  Heart/HeartOn at the row's right edge.
- Y2Reborn #289 follow-up, Reborn `021468d5`: `Ui::cover_found` after a thumbnail upload, `forget_missing_covers` on
  library publish, source change and graphics re-creation after sleep.
- Images built from Linux `6502b7e5`, Reborn `ddad8e05`.
