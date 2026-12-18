/* SPDX-License-Identifier: GPL-2.0-only */
/* Y2-v1.0.0 AudioMachineDevice::AnalogOpen(13), built-in mux 8.
 * AudioDigitalControl::SetI2SAdcIn (48 kHz) and SetI2SAdcEnable.
 * Stock Do_input_start selects VUL. The interconnect table gives
 * I03 -> O09 bit 0 and I04 -> O10 bit 3 of AFE_CONN3.
 * See docs/knowledge/y2-microphone.md.
 */
#ifndef Y2_MIC_H
#define Y2_MIC_H

struct y2_mic_step {
	unsigned reg, mask, value;
	bool analog;
};

/* AudioPlatformDevice::AnalogOpen(13), 48 kHz, before AnalogOpen
 * on the machine device. Clear the active-high PDN in TOP_CKPDN1
 * itself, equivalent to the stock 0x10c clear alias. The ABB bank
 * must be clocked before reading or restoring its fields.
 */
enum { MIC_SQUARE, MIC_GATE, MIC_IF, MIC_RATE, MIC_TRIGGER, MIC_UL };
static const struct y2_mic_step y2_mic_steps[] = {
	{ 0x102, 0x0001, 0x0001, true }, /* Audio clock square */
	{ 0x108, 0x0100, 0, true },
	{ 0x4028, 0xffff, 0x3c2f, true },
	{ 0x4002, 0x0010, 0x0010, true },
	{ 0x4016, 0x0100, 0, true }, /* value depends on status bit 0 */
	{ 0x4000, 0x0002, 0x0002, true },
	{ 0x700, 0x7f80, 0x7800, true },
	{ 0x704, 0x00ff, 0x00f0, true },
	{ 0x706, 0x0300, 0x0200, true },
	{ 0x700, 0x000f, 0x0000, true },
	{ 0x702, 0x00f0, 0x0040, true },
	{ 0x702, 0x0700, 0x0200, true },
	{ 0x700, 0x0070, 0x0020, true },
	{ 0x710, 0x0008, 0x0008, true },
	{ 0x700, 0x0180, 0x0180, true },
	{ 0x704, 0x0003, 0x0003, true },
	{ 0x120, 0x1, 0, false }, /* Internal ADC */
	{ 0x114, 0x1e0000, 0x1e0000, false },
	{ 0x138, 0xffffffff, 0x03f87201, false },
	{ 0x13c, 0xc00, 0xc00, false },
	{ 0x114, 1, 1, false },
	{ 0x124, 1, 1, false },
	{ AFE_CONN3, VUL_ROUTE, VUL_ROUTE, false },
};

struct y2_mic {
	struct regmap *pmic;
	unsigned saved[ARRAY_SIZE(y2_mic_steps)];
	unsigned long pending;
};

/* The vendor TopCtlChangeTrigger writes the complement of status bit 0
 * to request bit 8. On close, re-latch the saved rate before clock-off.
 */
static int y2_mic_write(struct y2_mic *mic, struct regmap *afe, unsigned i, bool restore)
{
	const struct y2_mic_step *s = &y2_mic_steps[i];
	unsigned value = restore ? mic->saved[i] : s->value;

	if (s->analog && i == MIC_TRIGGER) {
		value = (mic->saved[i] & 1) ^ !restore;
		return regmap_write_bits(mic->pmic, s->reg, s->mask, value << 8);
	}
	return regmap_update_bits(s->analog ? mic->pmic : afe, s->reg, s->mask, value);
}

/* Restore the analog and AFE fields first. Keep clocks available if an
 * ABB restore fails so hw_free can retry without accessing a gated bank.
 */
static int y2_mic_off(struct y2_mic *mic, struct regmap *afe)
{
	static const unsigned close_order[] = {
		MIC_UL, MIC_RATE, MIC_IF, MIC_TRIGGER, MIC_GATE, MIC_SQUARE
	};
	int i, ret, err = 0;
	int first = MIC_UL + 1;

	for (i = (int)ARRAY_SIZE(y2_mic_steps) - 1; i >= first; i--) {
		if (!(mic->pending & BIT(i)))
			continue;
		ret = y2_mic_write(mic, afe, i, true);
		if (ret)
			err = ret;
		else
			mic->pending &= ~BIT(i);
	}
	for (i = 0; i < first; i++) {
		unsigned idx = close_order[i];

		if (!(mic->pending & BIT(idx)))
			continue;
		ret = y2_mic_write(mic, afe, idx, true);
		if (ret)
			return ret;
		mic->pending &= ~BIT(idx);
	}
	return err;
}

static int y2_mic_on(struct y2_mic *mic, struct regmap *afe)
{
	unsigned i, clocks = MIC_GATE + 1;
	int ret;

	if (!mic->pmic)
		return -ENODEV;
	if (mic->pending)
		return -EBUSY;
	for (i = 0; i < ARRAY_SIZE(y2_mic_steps); i++) {
		const struct y2_mic_step *s = &y2_mic_steps[i];
		struct regmap *map = s->analog ? mic->pmic : afe;

		ret = regmap_read(map, s->reg, &mic->saved[i]);
		if (ret)
			goto fail;
		if (i < clocks) {
			mic->pending |= BIT(i);
			ret = y2_mic_write(mic, afe, i, false);
			if (ret)
				goto fail;
		}
	}
	/* Snapshot all overlapping power fields before changing any. */
	for (i = clocks; i < ARRAY_SIZE(y2_mic_steps); i++) {
		mic->pending |= BIT(i);
		ret = y2_mic_write(mic, afe, i, false);
		if (ret)
			goto fail;
	}
	return 0;
fail:
	y2_mic_off(mic, afe);
	return ret;
}

#endif
