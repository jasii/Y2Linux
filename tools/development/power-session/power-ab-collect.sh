#!/bin/sh
# Power plan 2026-12 phase 0: the player side of tools/development/power-ab.py (busybox ash; the player has
# no Python). Read-only apart from its own files under /data/logs/power-ab and, only when asked, two runtime
# changes that end with the run: `chrt` on Reborn's audio thread (--audio-policy) and a shared hold on the
# activity lease so a dark-idle scenario stays awake on battery (--hold-awake). No register is written.
#
#   power-ab-collect.sh snapshot FILE
#   power-ab-collect.sh run DIR SCENARIO SECONDS SETTLE [--hold-awake] [--audio-policy other|fifo] [--no-unplug]
#                       [--after RUNDIR] [--wait-percent N]
#
# `run` is started detached (setsid nohup) because the USB cable carries SSH: it waits for the unplug, waits
# SETTLE seconds, takes snapshot a, checks every 30 s (cable, screen, lease, audio policy), takes snapshot b
# after SECONDS and writes DIR/done. A cable seen during the window ends the run early (DIR/aborted).
set -u

snapshot() {
    out=$1
    {
        echo "=== meta"
        echo "boot_id $(cat /proc/sys/kernel/random/boot_id)"
        echo "kernel $(uname -r)"
        echo "collector $$"
        echo "wall $(date +%s)"
        echo "uptime $(cut -d' ' -f1 /proc/uptime)"
        echo "tainted $(cat /proc/sys/kernel/tainted)"
        echo "cable $(cat /sys/class/power_supply/y2-usb-presence/online 2>/dev/null)"
        echo "online $(cat /sys/devices/system/cpu/online)"
        echo "lease $(cat /sys/module/workload/parameters/leases 2>/dev/null)"
        for b in /sys/class/backlight/*/bl_power; do echo "bl_power $(cat "$b")"; done
        echo "battery_uv $(cat /sys/class/power_supply/BAT0/voltage_now)"
        echo "battery_ocv_uv $(cat /sys/class/power_supply/BAT0/voltage_ocv 2>/dev/null)"
        echo "suspend_success $(cat /sys/power/suspend_stats/success 2>/dev/null)"
        echo "suspend_fail $(cat /sys/power/suspend_stats/fail 2>/dev/null)"
        for z in /sys/class/thermal/thermal_zone*; do echo "temp_$(cat "$z/type") $(cat "$z/temp")"; done
        for f in /run/y2/power.json /run/y2/awake.json /data/system/platform/energy.json; do
            echo "=== json $f"; cat "$f" 2>/dev/null; echo
        done
        echo "=== json rebornctl-metrics"; timeout 10 rebornctl metrics --json 2>/dev/null; echo
        echo "=== file /proc/stat"; cat /proc/stat
        echo "=== file /proc/interrupts"; cat /proc/interrupts
        echo "=== file /proc/diskstats"; cat /proc/diskstats
        d=/sys/devices/system/cpu/cpu0/cpufreq/stats
        echo "=== file time_in_state"; cat $d/time_in_state
        echo "=== file total_trans"; cat $d/total_trans
        echo "=== file trans_table"; cat $d/trans_table 2>/dev/null
        echo "=== cpuidle"
        for s in /sys/devices/system/cpu/cpu[0-9]*/cpuidle/state*; do
            c=${s%/cpuidle/*}; c=${c##*/}
            echo "$c ${s##*/} $(cat "$s/name") $(cat "$s/usage") $(cat "$s/time")"
        done
        # One line per thread: tid, then the status lines, then the raw stat (comm may hold spaces;
        # the host splits it at the last ')').
        echo "=== threads"
        for t in /proc/[0-9]*/task/[0-9]*; do
            p=${t#/proc/}; p=${p%%/*}
            st=$(cat "$t/stat" 2>/dev/null) || continue
            sw=$(grep ctxt_switches "$t/status" 2>/dev/null | tr -s '\t ' ' ' | tr '\n' ' ')
            echo "${t##*/}|$p|$(cat "/proc/$p/comm" 2>/dev/null)|$sw|$st"
        done
        echo "=== end"
    } >"$out.part" 2>/dev/null
    mv "$out.part" "$out"
}

# The tids of Reborn's audio sink thread(s).
audio_tids() {
    for p in $(pidof reborn); do
        for t in /proc/"$p"/task/*; do
            [ "$(cat "$t/comm" 2>/dev/null)" = audio ] && echo "${t##*/}"
        done
    done
}

# Policy field (41st of stat, after the comm).
policy_of() { cut -d')' -f2- "/proc/$1/stat" 2>/dev/null | cut -d' ' -f40; }

# Applies the asked policy to every audio thread; prints how many needed it.
apply_policy() {
    want=$1 n=0
    for t in $(audio_tids); do
        case $want in
            other) [ "$(policy_of "$t")" = 0 ] || { chrt -o -p 0 "$t" && n=$((n + 1)); } ;;
            fifo) [ "$(policy_of "$t")" = 1 ] || { chrt -f -p 1 "$t" && n=$((n + 1)); } ;;
        esac
    done
    echo "$n"
}

battery_percent() { sed -n 's/.*"battery":{"percent":\([0-9]*\).*/\1/p' /run/y2/power.json 2>/dev/null; }

note() { echo "$(date +%s) $*" >>"$dir/log"; }

run() {
    dir=$1 scenario=$2 seconds=$3 settle=$4
    shift 4
    hold=0 policy="" unplug=1 after="" percent=""
    while [ $# -gt 0 ]; do
        case $1 in
            --hold-awake) hold=1 ;;
            --audio-policy) policy=$2; shift ;;
            --no-unplug) unplug=0 ;;
            --after) after=$2; shift ;;
            --wait-percent) percent=$2; shift ;;
        esac
        shift
    done
    mkdir -p "$dir"
    echo "$$" >"$dir/pid"
    note "start scenario=$scenario seconds=$seconds settle=$settle hold=$hold policy=$policy unplug=$unplug" \
        "after=$after percent=$percent"
    if [ "$unplug" = 1 ]; then
        while [ "$(cat /sys/class/power_supply/y2-usb-presence/online)" != 0 ]; do sleep 2; done
        note unplugged
    fi
    # Chained runs share one unplug (a replug between them would charge and wake the player).
    if [ -n "$after" ]; then
        while [ ! -e "$after/done" ] && [ ! -e "$after/aborted" ]; do sleep 10; done
        note "after $after"
    fi
    # The same battery window for every run (plan: 90 -> 60 %).
    if [ -n "$percent" ]; then
        while [ "$(battery_percent)" -gt "$percent" ] 2>/dev/null || [ -z "$(battery_percent)" ]; do sleep 30; done
        note "percent $(battery_percent)"
    fi
    if [ "$hold" = 1 ]; then
        # A shared activity lease, as a platform workload takes it: sleep cannot take the lock.
        # One process holds the fd and the lock (killing a `flock` wrapper would leave its child holding it).
        (exec 9</run/y2/activity.lock && flock -s 9 && exec sleep $((settle + seconds + 120))) &
        echo $! >"$dir/hold.pid"
        note "hold $!"
    fi
    [ -n "$policy" ] && note "policy applied $(apply_policy "$policy") $(audio_tids | tr '\n' ' ')"
    sleep "$settle"
    snapshot "$dir/a.txt"
    note "snapshot a"
    end=$(($(cut -d. -f1 /proc/uptime) + seconds))
    while :; do
        now=$(cut -d. -f1 /proc/uptime)
        [ "$now" -ge "$end" ] && break
        left=$((end - now))
        sleep $((left < 30 ? left : 30))
        cable=$(cat /sys/class/power_supply/y2-usb-presence/online)
        bl=$(cat /sys/class/backlight/*/bl_power 2>/dev/null | head -n 1)
        lease=$(cut -d' ' -f1 /sys/module/workload/parameters/leases 2>/dev/null)
        fixed=0
        [ -n "$policy" ] && fixed=$(apply_policy "$policy")
        echo "$(cut -d' ' -f1 /proc/uptime) cable=$cable bl_power=$bl lease=$lease reapplied=$fixed" >>"$dir/samples"
        if [ "$unplug" = 1 ] && [ "$cable" != 0 ]; then
            note "cable during window"
            break
        fi
    done
    snapshot "$dir/b.txt"
    note "snapshot b"
    [ -n "$policy" ] && [ "$policy" != fifo ] && note "policy restored $(apply_policy fifo)"
    [ -f "$dir/hold.pid" ] && kill "$(cat "$dir/hold.pid")" 2>/dev/null && note "hold released"
    if grep -q 'cable during window' "$dir/log"; then : >"$dir/aborted"; else : >"$dir/done"; fi
}

case ${1:-} in
    snapshot) snapshot "$2" ;;
    run) shift; run "$@" ;;
    *) echo "usage: $0 snapshot FILE | run DIR SCENARIO SECONDS SETTLE [options]" >&2; exit 2 ;;
esac
