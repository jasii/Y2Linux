# Y2Linux 1.0 Beta 9.3.63: the first sleep after a restart is a real sleep, and no more false battery reports

Release `1.0.0-beta.9.3.63`, Y2Reborn `1.0.0-beta.9.3.63`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.63`, update
sequence 22100, root `2026.08-platform-v1.339`. GitHub release `baseline-316` (build 316). Previous release:
[Beta 9.3.62](Y2-LINUX-1.0-BETA-9.3.62.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In one paragraph

Since Beta 9.3.55 the player sends an error report when a night's sleep uses too much battery, and many of you
have sent one. They pointed to two bugs, both fixed here. First: after every start or restart, **the first sleep
kept the screen powered**. It was dark, but it was not switched off, and it drew about 28 mA instead of about
1 mA until you woke the player. This bug goes back to Beta 8 at least. Second: about a third of the reports were
**false alarms**. The player counted time it was awake, or a correction of its own battery estimate, as battery
used in sleep.

## Thank you

**Thank you for your error reports.** I went through all 328 reports that were waiting, 161 of them from Beta 9.3.55 onwards. Each one carries the player's own logs of the night, and only side by side did they show what no single player could: that the bad night was always the first one after a restart. Your reports are how I find bugs like these two and make the software better for everyone, so please keep sending them (Settings → System → Error Reports).

## The two bugs

### 1. The first sleep after a restart kept the screen powered

When the player starts, the screen is already on: the start-up screen lit it. Linux takes it over less than
a second after starting. The setting that allows the screen to be switched off fully is turned on only once the
player's menus have appeared, about 20 seconds later. Until then the screen driver would not take charge of the
lit screen, so Linux treated it as "never switched on". The first time the screen went dark, Linux saw nothing
to switch off and only turned the backlight off. The screen itself stayed powered all night, until you next
woke the player. From then on every sleep was fine, until the next restart.

What it cost, measured from the sleep times the system itself logs in your error reports:

| Screen type | First sleep, screen still powered | Sleep with the screen switched off |
| --- | --- | --- |
| GC9503V (most players) | **28.1 mA** (23 nights) | **0.9 mA** |
| ST7701S | about **9 mA** | **1.7 mA** |

With the 1300 mAh battery, an 8-hour night after a restart cost about **17 %** of the battery on a GC9503V player,
instead of under **1 %**. At that rate a full battery would have lasted about two days asleep instead of weeks.
On an ST7701S player the same night cost about 5 % instead of 1 %.

Now the screen driver takes charge of the lit screen at once, without sending it anything (the picture stays as
it is). When the screen goes dark, it is switched off the same way as on every later sleep.

### 2. False "sleep drain" reports

Of the 161 error reports from Beta 9.3.55 to 9.3.62, **139** were sleep-drain reports. In **46** of them the
player had counted awake time as sleep. The system reads two clocks, one that stops during sleep and one that
doesn't, one after the other. The microseconds between the two readings looked like a tiny sleep, again and
again, so the player believed it was still in a run of sleeps while it played music with the screen on. The
battery used for that music was then booked as "sleep drain".

Two smaller errors made the figure too high in other reports:

- After a restart the battery percentage starts from the value saved before. The first long sleep then moves it
  to what the battery voltage really says, and that step was counted as drain. In one report the estimate fell
  from 85 % to 43 % while the voltage stayed the same (3.712 V before, 3.717 V after). That looked like a heavy
  drain but was only a correction.
- While asleep, the percentage only ever goes down. Small voltage dips at each wake therefore added up: about
  4 mA by the estimate where the voltage itself says about 1.4 mA.

Now a sleep counts only if it lasts at least a second. The drain of a night is worked out from the battery
voltage itself: the voltage at two quiet moments, each just before the player goes back to sleep, converted to
charge with the battery's own curve. A report needs at least three hours measured this way. A night with the
screen still powered (28 mA) is still reported; normal nights are not.

## How it was tested

- **Tests**: the platform gate, the Reborn tests and the 589 release image tests passed. New tests run the real
  screen driver on a computer through a start, a screen-off, a wake and a second screen-off, for both screen
  types and for a screen the start-up screen could not identify. They fail on the old driver. Further tests replay
  each false-report pattern: the tiny "sleeps" between clock readings, and the estimate dropping at the first long
  sleep.
- **On a player**: the release is installed on the developer's player (ST7701S screen; update Acknowledged). After
  the restart, the first screen-off no longer logs "Skipping unprepare of already unprepared panel", the
  message that marked the bug. The next wake ran the screen's full start-up, which happens only after a real
  switch-off, and the picture came back. A second screen-off and wake behaved the same.
- The GC9503V screen was tested by the tests above; the developer's player has the other screen type.

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- A sleep-drain report from a version before 9.3.63 may be a false alarm; there is no need to send another one.
- Everything listed for [Beta 9.3.62](Y2-LINUX-1.0-BETA-9.3.62.md#known-issues) still applies.

## Technical appendix

- Ledger F86 (Linux `d56374d0`): `gc9503v_prepare()` returned `-EOPNOTSUPP` for LK's lit panel while the
  `panel.power_down` parameter was still off. The first modeset is at 0.7 s; the platform arms `power_down` for
  the two confirmed panels at Reborn's first frame. `drm_panel_prepare()` therefore left `panel->prepared` false,
  and `drm_panel_unprepare()` skipped the first screen-off. Now prepare keeps the LK panel without DCS writes and
  returns 0. Unprepare reads `power_down` at each screen-off, and before any command it identifies the panel (LK's
  `lcm=`, the platform's record, or the GC9503V ID read). An unidentified panel stays lit, as before. Fleet
  figures come from `Y2SPM: suspend result=0 … ticks32k` in the kernel logs of 113 classified sleep runs.
  Test: `tests/test_power_final_27.py` `FirstSleepAfterBoot` compiles `kernel/platform/panel.c` against stub
  headers and drm_panel.c's prepared bookkeeping.
- Ledger F85 (Linux `f4c2a871`, found on [Y2Reborn #262](https://github.com/SchulzCode/Y2Reborn/issues/262)):
  `energy.rs` derived asleep = Δboottime − Δmonotonic, and read skew made it a few µs on awake samples. Each one
  restarted the run's 180-s awake limit. A sleep is now ≥ 1 s (`MIN_SLEEP_S`). `SleepRun.ma` is now
  curve(V before the 2nd sleep) − curve(V before the latest sleep), × 1300 mAh, over `measured_seconds`. The
  estimate's fall stays in `gauge_mah`. The sleep-drain trigger needs `measured_hours() ≥ 3` and ≥ 10 mA.
  Maintenance wakes come every 30 minutes (median) to 4 hours.
- Images built from Linux `0699ce9d`, Reborn `497bbe7`.
