/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef Y2_USB_UART_SWITCH_H
#define Y2_USB_UART_SWITCH_H
/* F47 (Y2Linux #169, #179): undo the stock preloader's UART-over-USB switch.
 *
 * When D+/D- look like a serial cable at power-up (Apple and many
 * nonstandard chargers hold both high), the Y2 preloader prints
 * "Prolific/FTDI UART cable inserted!" / "Switch to UART Mode" and runs
 * 0x20b024 (fm-preloader.elf): PHY 0x6b |= 0x5c, 0x6e |= 0x07, 0x22 |= 0x02,
 * 0x68 |= 0x08, 0x6a |= 0x04, then UART0 (0x11002000) + 0x90 = 1, which takes
 * UART0's lines from the USB pins. recover.h clears only 0x6b bit 2 and 0x6e
 * bit 0, and nothing cleared UART0 + 0x90: every boot that started this way
 * had the SPM's UART clock-off ACK refused for the whole boot (5 of 5 such
 * boots in the field, 2 of 316 others), so the player never slept.
 *
 * Run before recover.h, which then finishes the PHY as on every other boot.
 * The PHY bits are cleared only when the PHY is in UART mode; the UART select
 * is cleared whenever it is set. */
#define Y2_UART0_USB_SELECT 0x90U
#define Y2_PHY_UART_MODE 0x5cU /* 0x6b: force_uart_en and ru_uart_mode */
enum {
	Y2_UART_SWITCH_SELECT = 1U << 0, /* UART0 + 0x90 was set and is now 0 */
	Y2_UART_SWITCH_PHY = 1U << 1,    /* PHY UART-mode bits were set and are now clear */
	Y2_UART_SWITCH_FAILED = 1U << 2, /* a byte did not read back as written */
};
struct y2_uart_switch_io {
	void *context;
	unsigned (*phy_read)(void *context, unsigned offset);
	void (*phy_write)(void *context, unsigned offset, unsigned value);
	unsigned (*select_read)(void *context);
	void (*select_write)(void *context, unsigned value);
};
struct y2_uart_switch_record {
	unsigned select, phy_6b, phy_6e, result; /* inherited values, Y2_UART_SWITCH_* */
};
static inline bool y2_uart_switch_phy_clear(const struct y2_uart_switch_io *io,
					    unsigned offset, unsigned bits)
{
	unsigned value = io->phy_read(io->context, offset) & ~bits & 0xff;
	io->phy_write(io->context, offset, value);
	return io->phy_read(io->context, offset) == value;
}
static inline void y2_uart_switch_undo(const struct y2_uart_switch_io *io,
				       struct y2_uart_switch_record *record)
{
	bool ok = true;
	record->select = io->select_read(io->context);
	record->phy_6b = io->phy_read(io->context, 0x6b);
	record->phy_6e = io->phy_read(io->context, 0x6e);
	record->result = 0;
	/* Lines back to the UART pads first, then the PHY back to USB. */
	if (record->select) {
		io->select_write(io->context, 0);
		ok = io->select_read(io->context) == 0;
		record->result |= Y2_UART_SWITCH_SELECT;
	}
	if ((record->phy_6b & Y2_PHY_UART_MODE) == Y2_PHY_UART_MODE) {
		ok = y2_uart_switch_phy_clear(io, 0x6e, 0x07) && ok;
		ok = y2_uart_switch_phy_clear(io, 0x6b, Y2_PHY_UART_MODE) && ok;
		ok = y2_uart_switch_phy_clear(io, 0x22, 0x02) && ok;
		ok = y2_uart_switch_phy_clear(io, 0x68, 0x08) && ok;
		record->result |= Y2_UART_SWITCH_PHY;
	}
	if (!ok) record->result |= Y2_UART_SWITCH_FAILED;
}
#endif
