/* SPDX-License-Identifier: GPL-2.0-only */
/* Rescue-owned charging display. The kernel owns every charger operation.
 * No storage mounts, network, charger register IO, or fabricated percentage. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/kd.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/reboot.h>
#include <time.h>
#include <unistd.h>

#define BAT "/sys/class/power_supply/BAT0/"
#define SOURCE "/sys/class/power_supply/y2-usb-presence/online"
#define LIGHT "/sys/class/backlight/y2-backlight/brightness"
#define BOOT_UV 3400000 /* stock precharge→CC threshold; margin over LK's 3.2V */
#define SCREEN_MS 8000
#define HOLD_MS 2000 /* below the untouched PMIC emergency long-press interval */

static int logfd = -1, fb = -1, tty = -1;
static struct fb_fix_screeninfo fix;
static struct fb_var_screeninfo var;
static unsigned char *pixels;
static unsigned saved_light = 8;
static bool lit;
static unsigned parked_cpus;
static int read_number(const char *path, int *value);
static int write_text(const char *path, const char *value);

static void cpu_policy(bool offline)
{
    for (unsigned n = 1; n < 4; n++) {
        char path[96];
        snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%u/online", n);
        if (offline) {
            int online;
            if (!read_number(path, &online) && online == 1 &&
                !write_text(path, "0\n")) parked_cpus |= 1U << n;
        } else if (parked_cpus & (1U << n)) {
            if (write_text(path, "1\n") && logfd >= 0)
                dprintf(logfd, "Y2CHARGE: CPU%u restore failed\n", n);
        }
    }
}

static uint64_t milliseconds(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) _exit(2);
    return (uint64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static int read_text(const char *path, char *buf, size_t bytes)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, bytes - 1);
    close(fd);
    if (n <= 0) return -1;
    buf[n] = 0;
    return 0;
}
static int read_number(const char *path, int *value)
{
    char buf[64], *end;
    long n;
    if (read_text(path, buf, sizeof(buf))) return -1;
    errno = 0;
    n = strtol(buf, &end, 10);
    if (errno || end == buf || (*end && *end != '\n') || n < 0 || n > 10000000)
        return -1;
    *value = n;
    return 0;
}
static int write_text(const char *path, const char *value)
{
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    size_t n = strlen(value);
    ssize_t written = write(fd, value, n);
    int ret = written == (ssize_t)n ? 0 : -1;
    if (close(fd)) ret = -1;
    return ret;
}
static void brightness(unsigned value)
{
    char buf[20];
    snprintf(buf, sizeof(buf), "%u\n", value);
    if (write_text(LIGHT, buf) && logfd >= 0)
        dprintf(logfd, "Y2CHARGE: backlight write failed\n");
}
static int display_open(void)
{
    if (pixels) return 0;
    fb = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    if (fb < 0) return -1;
    if (ioctl(fb, FBIOGET_FSCREENINFO, &fix) || ioctl(fb, FBIOGET_VSCREENINFO, &var) ||
        var.xres != 480 || var.yres != 360 || (var.bits_per_pixel != 16 && var.bits_per_pixel != 32) ||
        fix.type != FB_TYPE_PACKED_PIXELS || fix.visual != FB_VISUAL_TRUECOLOR ||
        !fix.smem_len || fix.smem_len > 4 * 1024 * 1024 ||
        (uint64_t)(var.yoffset + var.yres) * fix.line_length > fix.smem_len ||
        (uint64_t)(var.xoffset + var.xres) * (var.bits_per_pixel / 8) > fix.line_length ||
        var.red.length > 8 || var.green.length > 8 || var.blue.length > 8 || var.transp.length > 8 ||
        var.red.offset + var.red.length > var.bits_per_pixel ||
        var.green.offset + var.green.length > var.bits_per_pixel ||
        var.blue.offset + var.blue.length > var.bits_per_pixel ||
        var.transp.offset + var.transp.length > var.bits_per_pixel)
        goto fail;
    pixels = mmap(NULL, fix.smem_len, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
    if (pixels == MAP_FAILED) { pixels = NULL; goto fail; }
    tty = open("/dev/tty0", O_RDWR | O_CLOEXEC);
    if (tty >= 0) ioctl(tty, KDSETMODE, KD_GRAPHICS);
    return 0;
fail:
    close(fb); fb = -1;
    return -1;
}
static unsigned component(unsigned v, struct fb_bitfield field)
{
    return field.length ? (v >> (8 - field.length)) << field.offset : 0;
}
static void rectangle(unsigned x, unsigned y, unsigned width, unsigned height, unsigned rgb)
{
    unsigned bytes = var.bits_per_pixel / 8;
    uint32_t pixel = component((rgb >> 16) & 255, var.red) |
        component((rgb >> 8) & 255, var.green) | component(rgb & 255, var.blue) |
        component(255, var.transp);
    if (!pixels || x + width > var.xres || y + height > var.yres) return;
    for (unsigned row = y; row < y + height; row++)
        for (unsigned col = x; col < x + width; col++) {
            size_t at = (row + var.yoffset) * fix.line_length + (col + var.xoffset) * bytes;
            for (unsigned k = 0; k < bytes; k++) pixels[at + k] = pixel >> (8 * k);
        }
}
#include "../graphics/offline-charge-art.h"

/* Draw one RGB888 run-length image rendered by Reborn (see offline-charge-art.h). */
static void blit(const chg_image *image)
{
    unsigned x = 0, y = 0, at = image->offset, end = image->offset + image->length;
    while (at + 3 < end && y < image->h) {
        unsigned count = chg_art_rle[at];
        unsigned rgb = (unsigned)chg_art_rle[at + 1] << 16 | (unsigned)chg_art_rle[at + 2] << 8 | chg_art_rle[at + 3];
        at += 4;
        while (count--) {
            rectangle(image->x + x, image->y + y, 1, 1, rgb);
            if (++x == image->w) { x = 0; y++; }
        }
    }
}
/* Clockwise "diamond angle" (0..4 per turn) from 12 o'clock; monotonic in the
 * true angle, so ordering needs no trigonometry or libm. */
static float diamond(float x, float up)
{
    if (x >= 0 && up > 0) return x / (x + up);
    if (x > 0 && up <= 0) return 1 + (-up) / (x - up);
    if (x <= 0 && up < 0) return 2 + (-x) / (-x - up);
    return 3 + up / (up - x + (up == 0 && x == 0 ? 1 : 0));
}
/* Diamond angles of 30-degree steps. */
static const float steps[13] = {0, .366f, .634f, 1, 1.366f, 1.634f, 2, 2.366f, 2.634f, 3, 3.366f, 3.634f, 4};
/* The lit part of the ring, `twelfths` of a turn from 12 o'clock, with 3x3
 * coverage at its edges. It states that charging is happening, never how much. */
static void lit_ring(unsigned twelfths)
{
    if (!twelfths) return;
    float outer = CHG_OUTER + 0.5f, inner = CHG_INNER - 0.5f;
    float limit = steps[twelfths > 12 ? 12 : twelfths];
    unsigned x0 = (unsigned)(CHG_CX - outer) - 1, x1 = (unsigned)(CHG_CX + outer) + 2;
    unsigned y0 = (unsigned)(CHG_CY - outer) - 1, y1 = (unsigned)(CHG_CY + outer) + 2;
    for (unsigned y = y0; y < y1; y++)
        for (unsigned x = x0; x < x1; x++) {
            unsigned hits = 0;
            for (unsigned sy = 0; sy < 3; sy++)
                for (unsigned sx = 0; sx < 3; sx++) {
                    float px = (float)x + (sx + 0.5f) / 3 - CHG_CX, py = (float)y + (sy + 0.5f) / 3 - CHG_CY;
                    float d2 = px * px + py * py;
                    if (d2 > outer * outer || d2 < inner * inner) continue;
                    if (twelfths >= 12 || diamond(px, -py) <= limit) hits++;
                }
            if (!hits) continue;
            /* Blend the track colour toward the lit colour by coverage. */
            unsigned a = hits * 255 / 9, rgb = 0;
            for (unsigned shift = 0; shift <= 16; shift += 8)
                rgb |= ((((CHG_TRACK >> shift) & 255) * (255 - a) + ((CHG_LIT >> shift) & 255) * a + 127) / 255) << shift;
            rectangle(x, y, 1, 1, rgb);
        }
}
#include "../update/font-ter16x32.h"

/* Rescue cannot mount the system profile. test_offline_charging checks this
 * compact copy against battery-profile.json (mV, percent, milliohms). */
static const struct { int mv, percent, resistance; } curve[] = {
    {3400,0,326}, {3431,1,306}, {3447,2,286}, {3457,3,267}, {3464,4,249},
    {3471,5,235}, {3477,6,226}, {3485,7,220}, {3495,8,219}, {3505,9,217},
    {3514,10,214}, {3522,11,210}, {3531,12,207}, {3541,13,208}, {3557,15,206},
    {3563,16,203}, {3570,17,201}, {3576,18,201}, {3583,19,199}, {3590,20,199},
    {3597,21,201}, {3603,22,201}, {3610,23,200}, {3616,24,202}, {3622,25,203},
    {3627,26,204}, {3632,27,204}, {3637,28,204}, {3642,29,204}, {3652,31,202},
    {3657,32,202}, {3662,33,201}, {3668,34,201}, {3674,35,200}, {3681,36,199},
    {3688,37,198}, {3695,38,197}, {3703,39,196}, {3711,40,196}, {3720,41,195},
    {3729,42,196}, {3738,43,196}, {3747,44,198}, {3762,46,204}, {3768,47,207},
    {3772,48,208}, {3776,49,210}, {3779,50,211}, {3782,51,213}, {3786,52,216},
    {3792,53,222}, {3799,54,231}, {3806,55,239}, {3810,56,244}, {3813,57,245},
    {3815,58,244}, {3817,59,240}, {3820,60,236}, {3828,62,232}, {3832,63,229},
    {3837,64,227}, {3842,65,225}, {3847,66,224}, {3853,67,222}, {3859,68,220},
    {3865,69,218}, {3871,70,218}, {3877,71,215}, {3884,72,213}, {3891,73,212},
    {3898,74,210}, {3905,75,209}, {3912,76,208}, {3927,78,205}, {3935,79,203},
    {3943,80,201}, {3951,81,201}, {3959,82,201}, {3967,83,201}, {3974,84,201},
    {3981,85,200}, {3989,86,196}, {3998,87,194}, {4009,88,193}, {4020,89,192},
    {4032,90,191}, {4045,91,192}, {4069,93,197}, {4079,94,196}, {4090,95,194},
    {4103,96,194}, {4118,97,196}, {4134,98,197}, {4153,99,198}, {4175,100,198},
};

static int interpolate(int uv, bool resistance)
{
    unsigned i = 1;
    while (i + 1 < sizeof(curve) / sizeof(curve[0]) && uv > curve[i].mv * 1000) i++;
    int lo = curve[i-1].mv * 1000, hi = curve[i].mv * 1000;
    int a = resistance ? curve[i-1].resistance : curve[i-1].percent;
    int b = resistance ? curve[i].resistance : curve[i].percent;
    if (uv <= lo) return a;
    if (uv >= hi) return b;
    return (a * (hi - uv) + b * (uv - lo) + (hi - lo) / 2) / (hi - lo);
}

/* Like the platform gauge, correct for the voltage rise under charge.
 * Without saved calibration or history this remains an estimate. */
static int charge_percent(const char *status, int uv, const char *state)
{
    if (uv < 2500000 || uv > 4400000) return -1;
    if (!strcmp(status, "Full\n")) return uv >= 4000000 ? 100 : -1;
    if (!strcmp(status, "Charging\n")) {
        const char key[] = "sense_current_est_ua=";
        const char *field = strstr(state, key);
        int drop = 75000;
        if (field) {
            const char *start = field + sizeof(key) - 1;
            char *end;
            long ua = strtol(start, &end, 10);
            if (end != start && (!*end || *end == ' ' || *end == '\n') &&
                ua >= 0 && ua <= 1200000)
                drop = ua * interpolate(uv, true) / 1000;
        }
        uv -= drop > 300000 ? 300000 : drop;
    } else if (strcmp(status, "Not charging\n")) return -1;
    int percent = interpolate(uv, false);
    return percent > 99 ? 99 : percent;
}

static int displayed_percent = -1;

static void draw_percent(int percent)
{
    char text[16];
    if (percent < 0 || percent > 100) return;
    snprintf(text, sizeof(text), "%d%%", percent);
    unsigned left = (480 - strlen(text) * FONT_W) / 2;
    rectangle(198, 94, 84, 60, CHG_BG);
    for (unsigned i = 0; text[i]; i++) {
        const unsigned char *glyph = font_ter16x32 + (text[i] - FONT_FIRST) * 64;
        for (unsigned y = 0; y < FONT_H; y++)
            for (unsigned x = 0; x < FONT_W; x++)
                if (glyph[y * 2 + x / 8] & (128 >> (x % 8)))
                    rectangle(left + i * FONT_W + x, 108 + y, 1, 1, 0xffffff);
    }
}

static void draw(const char *status, bool held, bool boot_ready, uint64_t now)
{
    bool charging = !strcmp(status, "Charging\n");
    bool full = !strcmp(status, "Full\n");
    rectangle(0, 0, 480, 360, CHG_BG);
    blit(&chg_images[CHG_BASE]);
    if (displayed_percent >= 0) draw_percent(displayed_percent);
    /* Sweeping activity, never a claimed state of charge. */
    lit_ring(full ? 12 : charging ? 1 + (unsigned)(now / 500) % 12 : 0);
    blit(&chg_images[CHG_TITLE(full ? 1 : charging ? 0 : 2)]);
    blit(&chg_images[CHG_HINT(held ? (boot_ready ? 1 : 2) : 0)]);
}
static void screen(bool on)
{
    if (on == lit || fb < 0) return;
    if (on) {
        if (ioctl(fb, FBIOBLANK, FB_BLANK_UNBLANK) && logfd >= 0)
            dprintf(logfd, "Y2CHARGE: display unblank failed errno=%d\n", errno);
        brightness(saved_light);
    } else {
        brightness(0);
        if (ioctl(fb, FBIOBLANK, FB_BLANK_POWERDOWN) && logfd >= 0)
            dprintf(logfd, "Y2CHARGE: display blank failed errno=%d\n", errno);
    }
    lit = on;
}
static int power_input(void)
{
    for (unsigned n = 0; n < 32; n++) {
        char path[64], name[64] = {0};
        snprintf(path, sizeof(path), "/dev/input/event%u", n);
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) continue;
        if (ioctl(fd, EVIOCGNAME(sizeof(name)), name) >= 0 && !strcmp(name, "mtk-pmic-keys"))
            return fd;
        close(fd);
    }
    return -1;
}
static void power_off(void)
{
    if (logfd >= 0) dprintf(logfd, "Y2CHARGE: source removed; hardware poweroff\n");
    screen(false);
    /* PID1 has mounted no root/data. Kernel shutdown inhibits charging first. */
    sync();
    reboot(RB_POWER_OFF);
    /* Never fall through to normal boot if the PMIC did not turn off. */
    for (;;) poll(NULL, 0, 1000);
}
static void display_close(void)
{
    cpu_policy(false);
    screen(true);
    rectangle(0, 0, 480, 360, 0);
    if (tty >= 0) { ioctl(tty, KDSETMODE, KD_TEXT); close(tty); }
    if (pixels) munmap(pixels, fix.smem_len);
    if (fb >= 0) close(fb);
}
/* A new press and release are required after input loss or a new open.
 * Source/presence/voltage are checked separately, freshly, before handover. */
struct power_interaction {
    bool pressed, dropped;
    uint64_t down, show_until;
};
static bool power_event(struct power_interaction *p, const struct input_event *e, uint64_t now)
{
    if (e->type == EV_SYN && e->code == SYN_DROPPED) {
        p->pressed = false; p->dropped = true;
        return false;
    }
    if (p->dropped) {
        if (e->type == EV_SYN && e->code == SYN_REPORT) p->dropped = false;
        return false;
    }
    if (e->type != EV_KEY || e->code != KEY_POWER) return false;
    if (e->value == 1) {
        p->pressed = true; p->down = now; p->show_until = now + SCREEN_MS;
    } else if (e->value == 0) {
        bool start = p->pressed && now - p->down >= HOLD_MS;
        p->pressed = false; p->show_until = now + SCREEN_MS;
        return start;
    }
    return false;
}
static bool safe_boot_sample(int source, int present, int voltage)
{
    return source == 1 && present == 1 && voltage >= BOOT_UV;
}
int main(void)
{
    char metadata[160], status[64] = "Unknown\n";
    int valid, mode, reason, offline, online = -1, uv = 0, present = 0, light = 0;
    int input = -1, good_voltage = 0;
    bool cpu_policy_applied = false, refresh_level = true;
    struct power_interaction power = {0};
    uint64_t next_sample = 0, next_frame = 0;
    logfd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (read_text("/sys/firmware/y2_boot/metadata", metadata, sizeof(metadata)) ||
        sscanf(metadata, "valid=%d boot_mode=%d boot_reason=%d offline=%d", &valid, &mode, &reason, &offline) != 4 ||
        valid != 1) {
        if (logfd >= 0) dprintf(logfd, "Y2CHARGE: missing valid loader metadata; rescue required\n");
        return 2;
    }
    /* Wait boundedly for normal provider probing, not for the battery to fill. */
    for (unsigned retry = 0; retry < 50; retry++) {
        if (!read_number(SOURCE, &online) && !read_number(BAT "present", &present) &&
            !read_number(BAT "voltage_now", &uv) && uv > 0 && present == 1) break;
        poll(NULL, 0, 100);
    }
    if (online < 0 || !present || uv <= 0) return 2;
    if (!offline && uv >= BOOT_UV) return 0;
    if (!online) power_off();
    if (logfd >= 0) dprintf(logfd, "Y2CHARGE: offline mode=%d reason=%d battery=%duV; no switch_root\n", mode, reason, uv);
    if (!read_number(LIGHT, &light) && light > 0) saved_light = light > 8 ? 8 : light;
    /* Policy is already powersave at boot. Keep it explicit in the small
     * charging environment; no service or SSH connection keeps charging alive. */
    write_text("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor", "powersave\n");
    power.show_until = milliseconds() + SCREEN_MS;
    for (;;) {
        uint64_t now = milliseconds();
        if (now >= next_sample) {
            int source, voltage = 0, battery_present = 0;
            if (!read_number(SOURCE, &source)) {
                online = source;
                if (!online) power_off();
            }
            if (!read_number(BAT "voltage_now", &voltage) &&
                !read_number(BAT "present", &battery_present) && safe_boot_sample(online, battery_present, voltage))
                good_voltage = good_voltage < 3 ? good_voltage + 1 : 3;
            else good_voltage = 0;
            if (read_text(BAT "status", status, sizeof(status))) strcpy(status, "Unknown\n");
            uv = battery_present == 1 ? voltage : 0;
            refresh_level = true;
            if (fb < 0 && !display_open()) {
                /* A late panel probe still gets a full initial display period. */
                power.show_until = now + SCREEN_MS;
                lit = false;
            }
            /* Display initialization is pinned to CPU1. Wait for its actual
             * completion before parking secondary CPUs, including a late probe. */
            if (pixels && !cpu_policy_applied) {
                char display_state[128];
                if (!read_text("/run/y2-display-state", display_state, sizeof(display_state)) &&
                    strstr(display_state, "module result=0 errno=0")) {
                    cpu_policy(true);
                    cpu_policy_applied = true;
                }
            }
            if (input < 0) { input = power_input(); power.pressed = false; power.dropped = false; }
            next_sample = now + 1000;
        }
        bool held = power.pressed && now - power.down >= HOLD_MS;
        if (pixels && (now < power.show_until || power.pressed)) {
            if (!lit || now >= next_frame) {
                if (refresh_level) {
                    char state[2048] = "";
                    if (!strcmp(status, "Charging\n"))
                        read_text(BAT "charging_state", state, sizeof(state));
                    displayed_percent = charge_percent(status, uv, state);
                    refresh_level = false;
                }
                draw(status, held, good_voltage >= 3, now);
                next_frame = now + 500;
            }
            screen(true);
        } else screen(false);
        struct pollfd pfd = { .fd = input, .events = POLLIN };
        int ready = poll(&pfd, input < 0 ? 0 : 1, lit ? 100 : 250);
        if (ready < 0 && errno != EINTR) return 2;
        if (ready > 0 && (pfd.revents & (POLLERR | POLLHUP | POLLNVAL))) {
            close(input); input = -1; power.pressed = false;
            continue;
        }
        if (ready > 0 && (pfd.revents & POLLIN)) {
            struct input_event events[16];
            ssize_t bytes = read(input, events, sizeof(events));
            if (bytes <= 0 || bytes % sizeof(events[0])) continue;
            for (unsigned n = 0; n < (unsigned)bytes / sizeof(events[0]); n++) {
                struct input_event *e = &events[n];
                if (power_event(&power, e, milliseconds()) && good_voltage >= 3) {
                    int source, voltage, battery_present;
                    /* Unplug wins over a Power release in the polling gap. */
                    if (read_number(SOURCE, &source)) continue;
                    if (!source) power_off();
                    if (read_number(BAT "voltage_now", &voltage) ||
                        read_number(BAT "present", &battery_present) ||
                        !safe_boot_sample(source, battery_present, voltage)) continue;
                    if (logfd >= 0) dprintf(logfd, "Y2CHARGE: deliberate Power release; normal boot\n");
                    display_close(); close(input);
                    return 0;
                }
            }
        }
    }
}
