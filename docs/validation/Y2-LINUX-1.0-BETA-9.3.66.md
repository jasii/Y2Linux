# Y2Linux 1.0 Beta 9.3.66: the player sleeps after starting on an Apple or "fast" phone charger

Release `1.0.0-beta.9.3.66`, Y2Reborn `1.0.0-beta.9.3.66`, kernel `6.18.56-y2linux-1.0.0-beta.9.3.66`, update
sequence 22400, root `2026.08-platform-v1.342`. GitHub release `baseline-319` (build 319). Previous release:
[Beta 9.3.65](Y2-LINUX-1.0-BETA-9.3.65.md).

This report is written for people who use the player. A short technical appendix is at the end.

## In one paragraph

Some players lost half their battery or more overnight while "asleep" (Y2Linux #169, #179). They never really
slept: every time, the processor refused to go to sleep and the player stayed awake in the dark, at about 60–70 mA
instead of 1–3 mA. It happened only when the player had been **started while on certain chargers**: Apple chargers
and many "fast" phone chargers. That's also why it often came right after an update, which restarts the player while
it charges. When the Y2 starts, the original MediaTek start-up code checks the USB connector for a serial cable used
in the factory. These chargers look like one to it, so it connects the processor's serial port to the USB socket.
Y2Linux undid only part of that, and the serial port then never agreed to sleep. Y2Linux now undoes all of it
when it starts.

## What the error reports showed

- On the player in #179 and #169, all seven starts that never slept were made on a charger of this kind, and every
  start on battery slept normally.
- Across all 656 error reports: of the starts on an Apple charger, 2 of 3 never slept. On "nonstandard" chargers it
  was 4 of 14. On ordinary wall chargers (0 of 87), computer USB ports (0 of 31) and battery (1 of 509, another
  cause) it practically never happened.
- Every start that never slept for this reason had inherited the same USB settings from the start-up code. That's
  the mode for a factory serial cable.
- Beta 9.3.50's change (waiting longer for the serial port's answer) did not help, and now we know why: the answer
  never came at all.

## How it was tested

- The platform gate, the Reborn tests and the 589 release image tests passed. New tests check that the switch is
  undone in full and that normal starts are left untouched.
- On the developer's player, with this release, the one setting the start-up code makes was set by hand: 3 of 3
  sleeps were refused, with the same log lines as in the reports. With the setting cleared again, the player slept
  right away (278 s in the hardware sleep state, same start).
- Not tested on a device: a real start on one of these chargers. Starting on one doesn't always trigger the mode
  (2 of 3 and 4 of 14 above). Error reports now show whether a start began in this mode and what was undone.

## Updating

Settings → System → Software Update → **Update Now**. Your music, playlists, settings, Wi-Fi networks and Bluetooth
pairings stay. **Restore Previous System** (Settings → System → About, tap Version seven times, then Diagnostics) goes
back to the version you had.

## Known issues

- Everything listed for [Beta 9.3.65](Y2-LINUX-1.0-BETA-9.3.65.md#known-issues) still applies.

## Technical appendix

- F47, Y2Linux `eafe44a1`: the stock preloader (`fm-preloader.elf` 0x20b024, "Prolific/FTDI UART cable inserted!",
  "Switch to UART Mode") sets USB PHY 0x6b |= 0x5c, 0x6e |= 0x07, 0x22 |= 0x02, 0x68 |= 0x08, 0x6a |= 0x04 and
  UART0 (0x11002000) + 0x90 = 1. `kernel/usb/recover.h` cleared only 0x6b bit 2 and 0x6e bit 0, so the SPM's UART
  clock-off ACK (R13 bit 20) never came and every suspend and DORMANT entry of that boot was refused (`UART_BUSY`).
  New `kernel/usb/uart-switch.h` runs in `y2_collect_usb` before `y2_usb_recover`: UART0 + 0x90 = 0, then the PHY
  UART-mode bits cleared when 0x6b has 0x5c. Record: `/sys/devices/platform/11200000.usb/uart_switch`
  (`inherited_select`, `phy_6b`, `phy_6e`, `result`; writing 1/0 sets UART0 + 0x90 for reproduction), now in error
  reports. The SPM UART-busy dump prints `usb_select=`. `tools/reports/summary.py` names boots that started in
  UART-over-USB mode from `initial_1121086b`.
- Evidence: report 140174a6 (fae53a8f, 9.3.62): 0 of 10 suspends, idle UART ACK 0 of 73, dark idle ≈63 mA,
  `initial_1121086b=5e`. Fleet: PHY 0x6b=0x5e at boot on 5 of 5 boots that never slept (installs fae53a8f, 97584135,
  4c912279), 0x02 on 314 of 316 that slept.
- Device check (developer's player, build 319): `uart_switch` = 1 → `suspend_uart_busy` 3, `usb_select=0x1`,
  `lsr=0xe1`; `uart_switch` = 0 → `suspend result=0 resumes=1`, ticks32k 9 121 252.
- Images built from Linux `838334ce`, Reborn `b35455b`.
