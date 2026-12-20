# Y2Linux 1.0 Beta 9.3.69: no more freezes after start, skin fixes

Release `1.0.0-beta.9.3.69`, Y2Reborn `1.0.0-beta.9.3.69`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.69`, update
sequence 22700, root `2026.08-platform-v1.345`. GitHub release `baseline-322` (build 322). Previous release:
[Beta 9.3.67](Y2-LINUX-1.0-BETA-9.3.67.md). Version 9.3.68 was a test build only (build 321); everything in it is
in this release.

This report is written for people who use the player. A short technical appendix is at the end.

## In short

- **Some players froze and restarted soon after starting** (since 9.3.63). On some starts the screen's connection
  answers slowly, and the player then reads everything from it twice. On those starts the first time the screen
  went dark, the player sent the screen its "turn off" commands while the connection couldn't take them, and on
  players with one of the two screen types the whole player froze until it restarted itself, often two or three
  times in a row. Error reports showed it on 19 of 28 players running 9.3.63 to 9.3.67. Now, on such a start, the
  player switches the screen off by holding it in reset instead, without sending it anything, and the next screen-on
  starts it fresh. If a freeze still happens, the next error report now says where it hung.
- **Classic's Home cover** (Y2Linux #181) drifts smoothly instead of jumping a couple of pixels every third of a
  second, fills the right half of the screen, and no longer flashes the grey note between two songs. The song
  restored after a restart shows its cover again.
- **Fast Scrolling letters in Albums** (Y2Reborn #288). With **Letters in Album Views** off (Settings → Buttons &
  Wheel → Fast Scrolling), a fast spin through Cover Flow still showed a letter, and it was the album title's letter
  even when the albums are sorted by artist, so it jumped around. With the setting off, no letter shows now. Turn it
  on to get the artist's letters.
- **A skin's "no cover" picture everywhere** (Y2Reborn #289). A skin's own picture for a song without a cover was
  only used on Now Playing. It now also stands in Cover Flow, the song and album lists, the album grid and an
  artist's page. A cover that is still loading keeps the plain tile, so the picture never flashes over real covers.
- **A skin's Play All and Shuffle All pictures in Cover Flow** (Y2Reborn #290), for example on a genre's albums.
  They were a plain colour there.
- **Moving text moves together** (Y2Reborn #291). Long titles, artists and albums now rest together, set off
  together, and a shorter line waits at its start until the longest has come round, instead of each line keeping its
  own rhythm.

## How it was tested

- The platform gate, the Reborn tests and the release image tests passed. New tests: the panel ends dark and wakes
  lit when the first screen-off refuses the panel commands; with album letters off a fast spin shows no letter;
  Cover Flow and the song list draw the skin's "no cover", Play All and Shuffle All pictures, and keep the plain tile
  while a cover loads; two moving lines of different lengths start together and the shorter waits.
- On the developer's player, with this release:
  - the first start after installing was one of the slow-reading starts. At the first screen-off the panel commands
    were skipped as planned, the screen went to reset and came back on, and the player kept running (it has the other
    screen type, so it never froze before either).
  - with a test skin, a genre's Cover Flow showed the skin's Shuffle All picture and its "no cover" picture for an
    album without a cover; the Songs list showed the "no cover" picture for songs without one, real covers as before.
- Not tried on a player: a slow-reading start on the screen type that froze (the developer's player doesn't have
  it), the album letters with the setting off, and moving text in sync (both covered by tests).

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- Everything listed for [Beta 9.3.67](Y2-LINUX-1.0-BETA-9.3.67.md#known-issues) still applies.
- On a genre's albums the **All Songs** tile in Cover Flow is still a plain colour: it opens the songs rather than
  playing them, so it has no skin picture.
- A skin's "no cover" picture shows for a song once the player has looked for its cover and found none, so on the
  first visit after a start a few tiles turn into the picture a moment later.

## Technical appendix

- F89, Linux `c059a2ac` (`kernel/patches/0017-mt6582-dsi.patch`): on `y2_dsi_twice` boots `host_transfer` fails at
  once in video mode ("DCS 0x.. skipped: video mode on a double-read boot; panel goes to reset low"), so
  `gc9503v_unprepare`/ST7701S fall back to reset low without DSI traffic; a timed-out cmd-mode switch sets
  `y2_cmd_stuck` until the next power-on. Soft-lockup reports (no panic) and a buddy hard-lockup panic put a stack in
  pstore. Cause: d56374d0 (F86, 9.3.63) made the first screen-off run the panel power-down; 22 of 26 double-read boots
  on 9.3.63–9.3.67 froze against 2 of 24 normal ones (26 `unclean_restart` reports, 19 of 28 installs). Test:
  `FirstSleepAfterBoot` in `tests/test_power_final_27.py`. Device: boot 2026-12-12 on ST7701S, 9.3.69, double-read,
  DCS 0x03/0x01/0x28 skipped at 68.7 s and 0x28 at 180.8 s, relit both times.
- Y2Linux #181, Reborn `31579dd`: float crop source through the C ABI (`rb_graphics_quad`/`quad_warp`), `hold_art`
  keeps the old cover until the new picture, an empty Artwork event or 3 s, restored-song cover waits on
  `AppModel::current_is_stub()`; Classic 2.2 art at x180 y0 size 360.
- Y2Reborn #288, Reborn `81d920a5`: `actions.rs` no longer sets `fast_scroll_until` when `albums_by_row` (Letters in
  Album Views off); `letter_bubble` had fallen back to `initial(row.label)`. Evidence: report from 1D665332
  (9.3.67): `album_order` artist, `fast_scroll.album_views` false.
- Y2Reborn #289 #290 #291, Reborn `e90359a5`: `Ui::covers_missing` (filled from thumbnail replies without a cover),
  `Ui::skin_no_cover`, `Ui::skin_header_picture`, used by `components::cover_rounded` and Cover Flow's warps
  (`Tex::Skin` with the picture's source); moving texts share one round (`Marquees` in `skin/draw.rs`: the newest
  text's start, as long as the longest travel; each line clamps at its own travel).
- Images built from Linux `eca587bd`, Reborn `db91c21b`.
