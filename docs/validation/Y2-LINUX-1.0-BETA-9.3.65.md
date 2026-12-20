# Y2Linux 1.0 Beta 9.3.65: click-wheel skins, moving titles and panning covers

Release `1.0.0-beta.9.3.65`, Y2Reborn `1.0.0-beta.9.3.65`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.65`, update
sequence 22300, root `2026.08-platform-v1.341`. GitHub release `baseline-318` (build 318). Previous release:
[Beta 9.3.64](Y2-LINUX-1.0-BETA-9.3.64.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In one paragraph

Four skins now follow the click-wheel players from 2004 to 2009, one look each: **Mono** (the grey screen, a pixel
font), **Colour** (the first colour screens), **Video** (the 2005 players) and a new **Classic**. Classic is the
design Monty Anderson made in his fork [y2k](https://github.com/montyanderson/y2k), with thanks. Skins can now let
a title that is too long move along to show the rest instead of cutting it with "…" (Y2Reborn #165, #125), let a
cover drift slowly as in a slideshow, and show the highlighted row's cover. And a skin made for a newer Reborn now
loads on this one: what this version does not know is left out with a warning instead of refusing the whole skin.

## What is new

- **Mono, Colour, Video and Classic** in Settings → Display & Skin → Skin. Album pages show each song's length.
  Now Playing shows an icon for where the sound goes (headphones, speaker or Bluetooth). Long titles, artists,
  albums and the highlighted menu entry move. On Classic's Home screen the cover drifts slowly across.
- **For skin makers** ([skin guide](https://github.com/SchulzCode/Y2Reborn/blob/main/docs/skins.md)):
  - `scroll` on text: one line that does not fit rests at its start for two seconds, slides left until its start
    comes round again, and rests again.
  - `pan` on art: a closer view of the cover drifts across it.
  - `"source": "focused"` on art: the cover of the highlighted row, or of the song playing when that row has none.
  - `{row_duration}`: a song's length in a list row.
  - The `scrub` screen: Now Playing's seek screen. Assign **Scrub Track** to a button, turn the wheel to pick a
    time, then press Select to go there or Back to leave.
  - The `storage_usage` screen: a Storage Usage page under Storage, only in a skin that draws it.
  - Names this Reborn does not know (a field, value, condition, element type, icon or screen) are now warnings,
    and the first one is shown when you pick the skin. An unknown condition counts as false. Real mistakes (a bad
    colour, a missing picture, text that cannot be read) still refuse the skin. A skin that uses any of the new
    names is still refused by Beta 9.3.64 and earlier.

## How it was tested

- The platform gate, the Reborn tests and the release image tests passed. New tests cover moving text (it stays
  inside its box; a line that fits stays still), the panning crop, the cover following the highlight, the seek
  screen and a skin with unknown names loading with warnings.
- On the developer's player the release is installed. All 22 skins load with no problems. Mono, Colour, Video and
  Classic show no warnings. Long titles and album names move and are cut cleanly at their box. Classic's Home
  cover drifts (three screenshots 3 s apart).
- The seek screen was not tried on a player: Scrub Track is not on any button unless you assign it.

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- Everything listed for [Beta 9.3.64](Y2-LINUX-1.0-BETA-9.3.64.md#known-issues) still applies.
- Moving text and a panning cover redraw the screen while they move (about 29 frames a second, like a spinning
  cover). It stops when the screen goes dark.
- Centred text starts at the left while it moves.

## Technical appendix

- Y2Reborn `a1cd5f6`: `Canvas::clip_x` (cuts glyph quads and their texels to a column range) and `marquee` in
  `skin/draw.rs` (30 px/s, 2 s rest, 48 px gap; start per text, box and appearance in a thread-local map).
  `pan_art` sets a crop on `Art`/`CollectionArt`/`Thumb` quads (`src` in `CROP_UNIT` = 4096ths; zero is the whole
  picture). `reborn_graphics::cropped` applies it to the level source, and `drawn_edge` picks the level for the
  zoomed edge. `ArtSource::Focused` uses `Scene::focused_cover`. `Spec`/`Manifest` collect unknown fields with
  `serde(flatten)` into `IgnoredAny`; `condition`/`template`/`compile` push warnings, and `Node::never` stands for
  an unknown element. `scrub.rs`, `Effect::SeekTo`, `Command::Scrub` and `pages::STORAGE_USAGE` are from the y2k
  fork (MIT).
- Y2Reborn `73daa04`: Mono, Colour and Video from `tools/assets/build_skins.py` (now takes skin ids).
- Images built from Linux `bb3abf06`, Reborn `014a903`.
