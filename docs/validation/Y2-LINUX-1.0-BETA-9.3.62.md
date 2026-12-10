# Y2Linux 1.0 Beta 9.3.62: more for skins, a clearer Quick Menu, search by section

Release `1.0.0-beta.9.3.62`, Y2Reborn `1.0.0-beta.9.3.62`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.62`, update
sequence 22000, root `2026.08-platform-v1.338`. GitHub release `baseline-315` (build 315). Previous release:
[Beta 9.3.58](Y2-LINUX-1.0-BETA-9.3.58.md) (9.3.59 to 9.3.61 were test builds only and were not published).

This report is written for people who use the player. A short technical appendix is at the end.

## In one paragraph

Skins can do more: a cover can spin like a record, bars can be real VU meters that move with the music, icons can
show where the sound goes and whether a computer is connected, and the Play All and Shuffle All rows can have their
own pictures ([Y2Linux #170](https://github.com/SchulzCode/Y2Linux/issues/170),
[Y2Reborn #267](https://github.com/SchulzCode/Y2Reborn/issues/267),
[#268](https://github.com/SchulzCode/Y2Reborn/issues/268), [#253](https://github.com/SchulzCode/Y2Reborn/issues/253)).
In the Quick Menu, Wi-Fi and Bluetooth now light only their icon while on, so an "on" tile no longer looks selected
([Y2Reborn #218](https://github.com/SchulzCode/Y2Reborn/issues/218)). Search lists the best matches for each section
first ([Y2Reborn #236](https://github.com/SchulzCode/Y2Reborn/issues/236)).

## What changed

- **Spinning covers**: a skin can let the cover turn like a record (`spin`, in turns a minute). It follows the
  song: it stops when you pause and turns back when you rewind. A radio station's logo keeps still.
- **VU meters**: a bar can show the music as you hear it, as one meter (`level`) or as bass, mid and treble
  (`level_bass`, `level_mid`, `level_high`). The meters rise at once and fall back slowly, and are empty while
  nothing plays.
- **Where the sound goes**: the conditions `output_headphones`, `output_speaker` and `output_bluetooth` let a skin
  show an icon instead of the `{output}` text.
- **A connected computer**: `usb` (a computer is connected and sees the files) and `usb_copying` (it is copying)
  let a skin place its own USB icon next to its Bluetooth, Wi-Fi and charging icons.
- **Play All and Shuffle All pictures**: pictures named `play_all` and `shuffle_all` replace the music note on these
  rows, and conditions of the same names let a skin style the rows, for example in its accent colour.
- **Quick Menu**: with Wi-Fi or Bluetooth on, only the round icon fills with the accent colour; the tile stays
  plain, so the selected tile is easy to tell apart.
- **Search**: each section lists its own matches first: names that begin with what you typed, then names with a
  word that does, then those found through another name, each A to Z. Typing "a" now puts "A Walk in the Park"
  above "Bob's Song".

All 19 skins that come with the player look as before. The [skin guide](https://github.com/SchulzCode/Y2Reborn/blob/main/docs/skins.md)
explains every new part, and its example skins Ember and Console use each of them.

## How it was tested

- **Tests**: the Reborn tests (new ones for each skin addition), clippy, the platform gate and the 584 release image
  tests passed.
- **On a player**: the release image is installed on the developer's player (update Acknowledged, Reborn started).
  With the example skin Ember and Console, the output icon, the USB icon, the Play All and Shuffle All pictures on
  an artist page, the accent-coloured header rows, the band meters and the level meter moving with the music, and
  the Quick Menu's Wi-Fi tile were checked on screen (test build 312). A round spinning cover needed three more test
  builds before it stayed a clean circle at every angle on the player; build 315 is.

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- A skin that uses `spin`, a meter or one of the new conditions is greyed out on a player older than 9.3.62.
- Everything listed for [Beta 9.3.58](Y2-LINUX-1.0-BETA-9.3.58.md#known-issues) still applies.

## Technical appendix

- Skin engine (Reborn `6314d28`): flags `output_headphones|speaker|bluetooth` from `m.output` and
  `m.speaker_active`; `usb`/`usb_copying` from the platform snapshot's USB state (Ready, Copying); row-only flags
  `play_all`/`shuffle_all` for `play_options::PLAY_ALL`, `catalog::SEARCH_PLAY_ALL` and `play_options::SHUFFLE_ALL`;
  bar values `Level::Heard(Option<Band>)` from `Ui::wave_levels()` (post-volume, set from the render loop), a bar
  marks the canvas animated while levels exist; art `spin` (-120..120 rpm) turns the art's quads by
  `rpm / 60 × position`, the position carried by a clock between updates, animated only while playing.
  `format` stays 1; every addition is optional.
- Round spinning cover: GPU bilinear filtering blended the turned corner masks' edge texels with empty atlas
  neighbours and the cover's square border showed through (build 312). Masks kept still let the turned corners out
  (313, `c7aed36`); masks read one texel in stretched the curve into an octagon (314, `80e1058`). Build 315
  (`2c049f5`): exact turned masks plus eight background strips over the square edges, short of the tangent points.
- Quick Menu (#218): `radio_tile` keeps `TILE_FILL`; disc `mix(GLASS, accent, on)`, ink and detail mixed likewise.
- Search (#236, Reborn `9609b54`): per-section ranking prefix, word prefix, other-name match, A to Z within each.
- Images built from Linux `81e563ff`, Reborn `077057d`.
