/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <string.h>
#include "policy.h"
#include "mt6582-afe.h"

#ifdef CONFIG_SND_SOC_Y2_MIC
#define BIT(n) (1U << (n))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
struct regmap { unsigned r[0x402a]; };
static struct regmap pmic, afe, before_pmic, before_afe;
static int fail, op;

static int regmap_read(struct regmap *map, unsigned reg, unsigned *value)
{
	assert(reg < ARRAY_SIZE(map->r));
	if (map == &pmic && reg >= 0x4000)
		assert((pmic.r[0x102] & 1) && !(pmic.r[0x108] & 0x100));
	*value = map->r[reg];
	return ++op == fail ? -EIO : 0;
}

static int regmap_update_bits(struct regmap *map, unsigned reg, unsigned mask, unsigned value)
{
	assert(reg < ARRAY_SIZE(map->r));
	if (map == &pmic && reg >= 0x4000)
		assert((pmic.r[0x102] & 1) && !(pmic.r[0x108] & 0x100));
	if (map == &pmic)
		assert(!(mask & ~y2_pmic_write_mask(reg)));
	map->r[reg] = (map->r[reg] & ~mask) | (value & mask);
	if (map == &pmic)
		assert(y2_pmic_value_allowed(reg, map->r[reg]));
	/* A write may reach the PMIC before the controller times out. */
	return ++op == fail ? -EIO : 0;
}

static int regmap_write_bits(struct regmap *map, unsigned reg, unsigned mask, unsigned value)
{
	int ret;

	assert(map == &pmic && reg == 0x4016 && mask == 0x100);
	ret = regmap_update_bits(map, reg, mask, value);
	map->r[reg] = (map->r[reg] & ~1U) | ((value >> 8) & 1);
	return ret;
}

#include "y2-mic.h"

static void exercise(int error)
{
	struct y2_mic mic = { .pmic = &pmic };
	int ret;

	op = 0;
	fail = error;
	ret = y2_mic_on(&mic, &afe);
	if (ret) {
		assert(ret == -EIO && op >= error);
	} else {
		assert(y2_mic_on(&mic, &afe) == -EBUSY);
		assert((afe.r[AFE_CONN3] & 9) == 9);
		assert((afe.r[AFE_CONN2] & FM_ROUTE) == 0);
		assert((pmic.r[0x710] & 8) != 0);
		if (!error) {
			assert((afe.r[AFE_CONN3] & 9) == 9);
			assert((pmic.r[0x4028] & 0xffff) == 0x3c2f);
			assert(pmic.r[0x4000] & 2);
			assert(pmic.r[0x4002] & 0x10);
		}
		if (y2_mic_off(&mic, &afe))
			assert(mic.pending);
	}
	assert(!y2_mic_off(&mic, &afe) && !mic.pending);
	assert(!memcmp(&pmic, &before_pmic, sizeof(pmic)));
	assert(!memcmp(&afe, &before_afe, sizeof(afe)));
}
#endif

int main(void)
{
#ifdef CONFIG_SND_SOC_Y2_MIC
	struct y2_mic missing = {0};

	assert(y2_mic_on(&missing, &afe) == -ENODEV);
	memset(&pmic, 0x52, sizeof(pmic));
	memset(&afe, 0xb2, sizeof(afe));
	afe.r[AFE_CONN2] &= ~FM_ROUTE;
	pmic.r[0x108] |= 0x100;
	pmic.r[0x4000] &= ~2U;
	pmic.r[0x4002] &= ~0x10U;
	before_pmic = pmic;
	before_afe = afe;
	for (unsigned i = 0; i <= 3 * ARRAY_SIZE(y2_mic_steps); i++)
		exercise(i);
	pmic.r[0x4016] |= 0x101;
	before_pmic = pmic;
	exercise(0);
#else
	assert(!(y2_pmic_write_mask(0x108) & 0x100));
	assert(!y2_pmic_write_mask(0x4000) && !y2_pmic_write_mask(0x4002));
	assert(!y2_pmic_write_mask(0x4016) && !y2_pmic_write_mask(0x4028));
	for (unsigned reg = 0x700; reg <= 0x712; reg += 2)
		assert(y2_pmic_write_mask(reg) == (reg == 0x70c ? 0x10 : 0));
#endif
	return 0;
}
