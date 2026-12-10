#!/usr/bin/env python3
"""Power plan 2026-12 phase 0: comparable A/B power rows from the owner's player, without a meter.

The USB cable carries SSH, and a battery run must be unplugged, so the player collects on its own:
`start` copies `power-session/power-ab-collect.sh` to the player and starts it detached; it waits for the
unplug, settles, snapshots, runs the window and snapshots again under /data/logs/power-ab/<run>. After
the replug `fetch` copies the two snapshots back and turns them into one JSON row (appended to the
ledger), and `table` compares rows.

Per-thread wakeups are voluntary context switches keyed by thread id (and the thread's start time,
so a reused id is not counted): kworker names change between snapshots (survey 2026-12-06).
Scenarios S1-S7 are those of docs/planning/POWER-PLAN-2026-12-CPU.md phase 0.

  power-ab.py start S1 --tag fifo [--minutes 30] [--settle 120] [--audio-policy other]
                    [--wait-percent 90] [--after RUN]
  power-ab.py status [RUN]
  power-ab.py fetch RUN [--ledger FILE] [--keep DIR]
  power-ab.py table [--ledger FILE] [--scenario S1]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLLECTOR = HERE / 'power-session' / 'power-ab-collect.sh'
DEVICE_COLLECTOR = '/data/logs/power-ab/power-ab-collect.sh'
DEVICE_ROOT = '/data/logs/power-ab'
SSH = ['ssh', '-F', '/dev/null', '-o', 'HostKeyAlias=y2linux-production-v1', '-o', 'ConnectTimeout=5',
       '-i', str(Path.home() / '.ssh/y2linux_ed25519')]
HOST = 'root@10.42.0.1'
CLK_TCK = 100
# OPPs above this run at 1.20/1.25 V (the RT top-clock question of phase 1).
HIGH_KHZ = 1040000


@dataclass(frozen=True)
class Scenario:
    """What the window must look like: screen dark or lit, playback lease or not, kept awake or not."""
    describe: str
    dark: bool
    playing: bool
    hold_awake: bool = False


SCENARIOS = {
    'S1': Scenario('dark wired, 44.1 kHz FLAC', dark=True, playing=True),
    'S2': Scenario('dark wired, MP3', dark=True, playing=True),
    'S3': Scenario('dark Bluetooth (AAC)', dark=True, playing=True),
    'S4': Scenario('dark idle, radios off (kept awake)', dark=True, playing=False, hold_awake=True),
    'S5': Scenario('dark idle, Bluetooth on (kept awake)', dark=True, playing=False, hold_awake=True),
    'S6': Scenario('lit Now Playing, playing', dark=False, playing=True),
    'S7': Scenario('lit menu, still', dark=False, playing=False),
}


# --- parsing a snapshot -------------------------------------------------------------------------------

@dataclass
class Thread:
    tid: int
    pid: int
    process: str
    name: str
    start: int
    voluntary: int
    involuntary: int
    ticks: int
    policy: int


@dataclass
class Snapshot:
    meta: dict[str, str] = field(default_factory=dict)
    temps: dict[str, int] = field(default_factory=dict)
    json: dict[str, object] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    cpuidle: dict[tuple[str, str], tuple[str, int, int]] = field(default_factory=dict)
    threads: dict[int, Thread] = field(default_factory=dict)


def parse_thread(line: str) -> Thread | None:
    """`tid|pid|process|status ctxt lines|raw stat` (the stat's comm may hold spaces and ')')."""
    parts = line.split('|', 4)
    if len(parts) != 5:
        return None
    tid, pid, process, switches, stat = parts
    counts = dict(re.findall(r'(\w+)_ctxt_switches:\s*(\d+)', switches))
    head, _, tail = stat.rpartition(')')
    rest = tail.split()
    # rest[0] is field 3 (state): field n is rest[n - 3].
    if len(rest) < 39 or '(' not in head:
        return None
    return Thread(tid=int(tid), pid=int(pid), process=process, name=head.split('(', 1)[1],
                  start=int(rest[19]), voluntary=int(counts.get('voluntary', 0)),
                  involuntary=int(counts.get('nonvoluntary', 0)),
                  ticks=int(rest[11]) + int(rest[12]), policy=int(rest[38]))


def parse_snapshot(text: str) -> Snapshot:
    snap = Snapshot()
    section, name, lines = None, None, []

    def close() -> None:
        body = '\n'.join(lines)
        if section == 'json':
            try:
                snap.json[name] = json.loads(body) if body.strip() else None
            except ValueError:
                snap.json[name] = None
        elif section == 'file':
            snap.files[name] = body

    for raw in text.splitlines():
        if raw.startswith('=== '):
            close()
            words = raw[4:].split(' ', 1)
            section, name, lines = words[0], (words[1] if len(words) > 1 else None), []
            continue
        if section == 'meta':
            key, _, value = raw.partition(' ')
            if key.startswith('temp_'):
                snap.temps[key[5:]] = int(value)
            else:
                snap.meta.setdefault(key, value)
        elif section == 'cpuidle':
            cpu, state, label, usage, spent = raw.split()
            snap.cpuidle[(cpu, state)] = (label, int(usage), int(spent))
        elif section == 'threads':
            thread = parse_thread(raw)
            if thread:
                snap.threads[thread.tid] = thread
        else:
            lines.append(raw)
    close()
    return snap


# --- deltas ------------------------------------------------------------------------------------------

def pairs(text: str) -> dict[str, int]:
    """`key value` lines (time_in_state)."""
    out = {}
    for line in text.splitlines():
        words = line.split()
        if len(words) == 2 and words[1].isdigit():
            out[words[0]] = int(words[1])
    return out


def interrupts(text: str) -> dict[str, int]:
    """Per interrupt line the sum over CPUs, keyed `<irq> <name>`."""
    lines = text.splitlines()
    cpus = len(lines[0].split()) if lines else 0
    out = {}
    for line in lines[1:]:
        irq, _, rest = line.partition(':')
        words = rest.split()
        counts = [int(w) for w in words[:cpus] if w.isdigit()]
        label = ' '.join(words[len(counts):]) or irq.strip()
        out[f'{irq.strip()} {label}'] = sum(counts)
    return out


def proc_stat(text: str) -> dict[str, int]:
    out = {}
    for line in text.splitlines():
        words = line.split()
        if words and words[0] in ('ctxt', 'intr'):
            out[words[0]] = int(words[1])
    return out


def diskstats(text: str) -> dict[str, tuple[int, int]]:
    """Reads and writes completed per whole device (mmcblk0, mmcblk1)."""
    out = {}
    for line in text.splitlines():
        words = line.split()
        if len(words) > 7 and re.fullmatch(r'mmcblk\d', words[2]):
            out[words[2]] = (int(words[3]), int(words[7]))
    return out


def group_name(thread: Thread) -> str:
    """kworker/0:1-events → kworker/0 (names change with the work); others process/thread."""
    match = re.match(r'(kworker/u?\d+)', thread.name)
    if match:
        return match.group(1)
    if thread.process == thread.name:
        return thread.name
    return f'{thread.process}/{thread.name}'


def gauge(snap: Snapshot) -> dict[str, float | None]:
    power = snap.json.get('/run/y2/power.json') or {}
    battery = (power.get('battery') if isinstance(power, dict) else None) or {}
    return {k: battery.get(k) for k in ('percent', 'remaining_uah_estimate', 'filtered_voltage_uv',
                                        'voltage_uv', 'status')}


def per_second(value: float, seconds: float) -> float:
    return round(value / seconds, 3) if seconds > 0 else 0.0


def thread_rows(a: Snapshot, b: Snapshot, seconds: float) -> tuple[list[dict], dict[str, dict]]:
    """Per-thread and per-group wakeups/s and CPU %, only threads alive at both ends with one start."""
    rows, groups = [], {}
    # The collector's own shell forks for every file it reads: not part of the scenario.
    collector = {int(s.meta['collector']) for s in (a, b) if s.meta.get('collector', '').isdigit()}
    for tid, end in b.threads.items():
        begin = a.threads.get(tid)
        if not begin or begin.start != end.start or end.pid in collector:
            continue
        woke = end.voluntary - begin.voluntary
        ticks = end.ticks - begin.ticks
        if woke <= 0 and ticks <= 0:
            continue
        row = {'tid': tid, 'name': group_name(end), 'thread': end.name, 'policy': end.policy,
               'wakeups_s': per_second(woke, seconds), 'cpu_pct': per_second(ticks * 100 / CLK_TCK, seconds)}
        rows.append(row)
        g = groups.setdefault(row['name'], {'wakeups_s': 0.0, 'cpu_pct': 0.0, 'threads': 0})
        g['wakeups_s'] = round(g['wakeups_s'] + row['wakeups_s'], 3)
        g['cpu_pct'] = round(g['cpu_pct'] + row['cpu_pct'], 3)
        g['threads'] += 1
    rows.sort(key=lambda r: -r['wakeups_s'])
    return rows, dict(sorted(groups.items(), key=lambda kv: -kv[1]['wakeups_s']))


def cpufreq(a: Snapshot, b: Snapshot) -> dict:
    before, after = pairs(a.files.get('time_in_state', '')), pairs(b.files.get('time_in_state', ''))
    spent = {k: (after[k] - before.get(k, 0)) / 100 for k in after}
    total = sum(spent.values()) or 1
    high = sum(v for k, v in spent.items() if int(k) > HIGH_KHZ)
    trans = int(b.files.get('total_trans', '0').strip() or 0) - int(a.files.get('total_trans', '0').strip() or 0)
    return {'seconds_by_khz': {k: round(v, 1) for k, v in sorted(spent.items(), key=lambda kv: int(kv[0]))},
            'share_above_1040': round(high / total, 4), 'transitions': trans}


def cpuidle(a: Snapshot, b: Snapshot) -> dict:
    out: dict[str, dict] = {}
    for key, (label, usage, spent) in b.cpuidle.items():
        _, usage0, spent0 = a.cpuidle.get(key, (label, 0, 0))
        out.setdefault(key[0], {})[label] = {'entries': usage - usage0, 'seconds': round((spent - spent0) / 1e6, 1)}
    return out


def window_check(scenario: Scenario, samples: list[str], a: Snapshot, b: Snapshot) -> dict:
    """Did the window stay in the scenario's state? Every 30-s sample plus both snapshot ends."""
    bad, reapplied = [], 0
    for line in samples:
        fields = dict(w.split('=', 1) for w in line.split()[1:] if '=' in w)
        reapplied += int(fields.get('reapplied', 0) or 0)
        dark = fields.get('bl_power', '0') != '0'
        playing = fields.get('lease', '').startswith('Playback')
        if fields.get('cable') != '0':
            bad.append(f"{line.split()[0]} cable")
        if dark != scenario.dark:
            bad.append(f"{line.split()[0]} {'dark' if dark else 'lit'}")
        if playing != scenario.playing:
            bad.append(f"{line.split()[0]} lease={fields.get('lease')}")
    same_boot = a.meta.get('boot_id') == b.meta.get('boot_id')
    slept = int(b.meta.get('suspend_success') or 0) - int(a.meta.get('suspend_success') or 0)
    return {'samples': len(samples), 'off_state': bad[:20], 'off_state_count': len(bad), 'same_boot': same_boot,
            'suspends': slept, 'policy_reapplied': reapplied,
            'valid': same_boot and slept == 0 and not bad and bool(samples)}


def make_row(run: str, scenario_id: str, tag: str, a: Snapshot, b: Snapshot, samples: list[str],
             options: dict) -> dict:
    scenario = SCENARIOS[scenario_id]
    seconds = float(b.meta['uptime']) - float(a.meta['uptime'])
    ga, gb = gauge(a), gauge(b)
    hours = seconds / 3600
    used = None
    if ga['remaining_uah_estimate'] is not None and gb['remaining_uah_estimate'] is not None:
        used = (ga['remaining_uah_estimate'] - gb['remaining_uah_estimate']) / 1000
    xa = (a.json.get('rebornctl-metrics') or {}).get('audio_xruns')
    xb = (b.json.get('rebornctl-metrics') or {}).get('audio_xruns')
    irq_a, irq_b = interrupts(a.files.get('/proc/interrupts', '')), interrupts(b.files.get('/proc/interrupts', ''))
    irqs = {k: per_second(v - irq_a.get(k, 0), seconds) for k, v in irq_b.items() if v - irq_a.get(k, 0) > 0}
    st_a, st_b = proc_stat(a.files.get('/proc/stat', '')), proc_stat(b.files.get('/proc/stat', ''))
    disk_a, disk_b = diskstats(a.files.get('/proc/diskstats', '')), diskstats(b.files.get('/proc/diskstats', ''))
    threads, groups = thread_rows(a, b, seconds)
    audio = [t for t in threads if t['thread'] == 'audio']
    return {
        'run': run, 'scenario': scenario_id, 'describe': scenario.describe, 'tag': tag, 'options': options,
        'kernel': b.meta.get('kernel'), 'boot_id': b.meta.get('boot_id'), 'wall_start': int(a.meta['wall']),
        'seconds': round(seconds, 1),
        'battery': {'percent': [ga['percent'], gb['percent']],
                    'voltage_uv': [int(a.meta['battery_uv']), int(b.meta['battery_uv'])],
                    'filtered_voltage_uv': [ga['filtered_voltage_uv'], gb['filtered_voltage_uv']],
                    'gauge_mah_used': None if used is None else round(used, 2),
                    'gauge_ma': None if used is None or hours <= 0 else round(used / hours, 1)},
        'temps_mc': {k: [a.temps.get(k), v] for k, v in b.temps.items()},
        'cpufreq': cpufreq(a, b),
        'cpuidle': cpuidle(a, b),
        'ctxt_s': per_second(st_b.get('ctxt', 0) - st_a.get('ctxt', 0), seconds),
        'intr_s': per_second(st_b.get('intr', 0) - st_a.get('intr', 0), seconds),
        'interrupts_s': dict(sorted(irqs.items(), key=lambda kv: -kv[1])[:15]),
        'disk_ios': {d: {'reads': v[0] - disk_a.get(d, (0, 0))[0], 'writes': v[1] - disk_a.get(d, (0, 0))[1]}
                     for d, v in disk_b.items()},
        'audio': {'xruns': None if xa is None or xb is None else xb - xa,
                  'threads': audio, 'policy_end': sorted({t['policy'] for t in audio})},
        'groups': dict(list(groups.items())[:25]),
        'threads': threads[:40],
        'window': window_check(scenario, samples, a, b),
    }


# --- player side -------------------------------------------------------------------------------------

def ssh(command: str, check: bool = True, stdin: str | None = None) -> str:
    done = subprocess.run([*SSH, HOST, command], input=stdin, capture_output=True, text=True, timeout=60)
    if check and done.returncode != 0:
        raise SystemExit(f'ssh failed ({done.returncode}): {done.stderr.strip()}')
    return done.stdout


def start(args: argparse.Namespace) -> None:
    scenario = SCENARIOS[args.scenario]
    run = f"{time.strftime('%Y%m%d-%H%M%S')}-{args.scenario}-{args.tag}"
    ssh(f'mkdir -p {DEVICE_ROOT} && cat >{DEVICE_COLLECTOR}.new && mv {DEVICE_COLLECTOR}.new {DEVICE_COLLECTOR}',
        stdin=COLLECTOR.read_text())
    extra = ['--hold-awake'] if scenario.hold_awake else []
    if args.audio_policy:
        extra += ['--audio-policy', args.audio_policy]
    if args.no_unplug:
        extra.append('--no-unplug')
    if args.after:
        extra += ['--after', f'{DEVICE_ROOT}/{args.after}']
    if args.wait_percent is not None:
        extra += ['--wait-percent', str(args.wait_percent)]
    options = {'minutes': args.minutes, 'settle': args.settle, 'extra': extra}
    command = ' '.join(['setsid', 'nohup', 'sh', DEVICE_COLLECTOR, 'run', f'{DEVICE_ROOT}/{run}', args.scenario,
                        str(args.minutes * 60), str(args.settle), *extra])
    ssh(f"mkdir -p {DEVICE_ROOT}/{run} && echo '{json.dumps(options)}' > {DEVICE_ROOT}/{run}/options.json && "
        f"{command} >{DEVICE_ROOT}/{run}/stdout 2>&1 </dev/null &")
    print(f'run {run}: {scenario.describe}')
    print(f'set the player to the scenario, then unplug; it settles {args.settle} s and measures '
          f'{args.minutes} min. Replug after {args.minutes + args.settle // 60 + 2} min, then: '
          f'power-ab.py fetch {run}')


def status(args: argparse.Namespace) -> None:
    target = f'{DEVICE_ROOT}/{args.run}' if args.run else f'$(ls -dt {DEVICE_ROOT}/2* | head -n 1)'
    print(ssh(f'd={target}; echo $d; ls $d; cat $d/log; tail -n 3 $d/samples 2>/dev/null', check=False))


def fetch(args: argparse.Namespace) -> None:
    keep = Path(args.keep) / args.run if args.keep else None
    if keep:
        keep.mkdir(parents=True, exist_ok=True)
    texts = {}
    for name in ('a.txt', 'b.txt', 'samples', 'log', 'options.json'):
        texts[name] = ssh(f'cat {DEVICE_ROOT}/{args.run}/{name}', check=name != 'samples')
        if keep:
            (keep / name).write_text(texts[name])
    if 'snapshot b' not in texts['log']:
        raise SystemExit('run not finished: ' + texts['log'].strip().splitlines()[-1])
    scenario, tag = args.run.split('-')[2], args.run.split('-', 3)[3]
    row = make_row(args.run, scenario, tag, parse_snapshot(texts['a.txt']), parse_snapshot(texts['b.txt']),
                   texts['samples'].splitlines(), json.loads(texts['options.json'] or '{}'))
    with open(args.ledger, 'a') as ledger:
        ledger.write(json.dumps(row, sort_keys=True) + '\n')
    print_rows([row])


# --- comparison --------------------------------------------------------------------------------------

def summary(row: dict) -> list[str]:
    groups = sorted(row['groups'].items(), key=lambda kv: -kv[1]['wakeups_s'])
    top = ', '.join(f'{k} {v["wakeups_s"]:.1f}' for k, v in groups[:6])
    freq = row['cpufreq']
    idle = row['cpuidle'].get('cpu0', {})
    idle_s = ' '.join(f'{k} {v["seconds"]:.0f}s' for k, v in idle.items())
    temps = ' '.join(f'{k} {v[0] / 1000:.1f}→{v[1] / 1000:.1f}' for k, v in row['temps_mc'].items() if None not in v)
    return [f"{row['run']}  {row['describe']}  {row['seconds'] / 60:.1f} min  valid={row['window']['valid']}",
            f"  gauge {row['battery']['gauge_ma']} mA ({row['battery']['gauge_mah_used']} mAh, "
            f"{row['battery']['percent'][0]}→{row['battery']['percent'][1]} %, "
            f"{row['battery']['voltage_uv'][0] / 1e6:.3f}→{row['battery']['voltage_uv'][1] / 1e6:.3f} V)  {temps}",
            f"  >1040 MHz {freq['share_above_1040'] * 100:.1f} %  trans {freq['transitions']}  "
            f"ctxt {row['ctxt_s']}/s intr {row['intr_s']}/s  xruns {row['audio']['xruns']}  "
            f"audio policy {row['audio']['policy_end']}",
            f"  cpu0 idle: {idle_s}", f'  top wakeups/s: {top}']


def print_rows(rows: list[dict]) -> None:
    for row in rows:
        print('\n'.join(summary(row)))


def table(args: argparse.Namespace) -> None:
    rows = [json.loads(line) for line in Path(args.ledger).read_text().splitlines() if line.strip()]
    print_rows([r for r in rows if not args.scenario or r['scenario'] == args.scenario])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('start')
    p.add_argument('scenario', choices=sorted(SCENARIOS))
    p.add_argument('--tag', required=True, help='what differs in this run (fifo, other, build312 …)')
    p.add_argument('--minutes', type=int, default=30)
    p.add_argument('--settle', type=int, default=120)
    p.add_argument('--audio-policy', choices=['other', 'fifo'])
    p.add_argument('--no-unplug', action='store_true', help='tool check on the cable (not a battery row)')
    p.add_argument('--after', help='start when this run has finished (chained runs on one unplug)')
    p.add_argument('--wait-percent', type=int, help='after the unplug, wait until the gauge reads at most N %%')
    p.set_defaults(func=start)
    p = sub.add_parser('status')
    p.add_argument('run', nargs='?')
    p.set_defaults(func=status)
    for name, func in (('fetch', fetch), ('table', table)):
        p = sub.add_parser(name)
        p.add_argument('--ledger', default='power-ab-rows.jsonl')
        if name == 'fetch':
            p.add_argument('run')
            p.add_argument('--keep', help='directory for the raw snapshots (evidence)')
        else:
            p.add_argument('--scenario')
        p.set_defaults(func=func)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    sys.exit(main())
