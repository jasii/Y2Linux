"""tools/development/power-ab.py: snapshot parsing and per-thread deltas (power plan 2026-12 phase 0)."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    'power_ab', Path(__file__).resolve().parents[1] / 'tools/development/power-ab.py')
power_ab = importlib.util.module_from_spec(SPEC)
sys.modules['power_ab'] = power_ab
SPEC.loader.exec_module(power_ab)


def stat(tid, comm, start, utime, stime, policy):
    """A /proc/<tid>/stat line with fields 14/15 (times), 22 (start) and 41 (policy) set."""
    rest = ['S'] + ['0'] * 50
    rest[14 - 3], rest[15 - 3], rest[22 - 3], rest[41 - 3] = str(utime), str(stime), str(start), str(policy)
    return f'{tid} ({comm}) ' + ' '.join(rest)


def thread(tid, pid, process, comm, voluntary, start=100, ticks=(0, 0), policy=0):
    switches = f'voluntary_ctxt_switches: {voluntary} nonvoluntary_ctxt_switches: 1 '
    return f'{tid}|{pid}|{process}|{switches}|{stat(tid, comm, start, *ticks, policy)}'


def snapshot(uptime, threads, ctxt, time_in_state, remaining_uah, success=3, cpuidle='0 0'):
    power = {'battery': {'percent': 80, 'remaining_uah_estimate': remaining_uah, 'filtered_voltage_uv': 3900000,
                         'voltage_uv': 3900000, 'status': 'Discharging'}}
    return '\n'.join([
        '=== meta', 'boot_id b1', 'kernel k', 'collector 80', 'wall 1000', f'uptime {uptime}', 'battery_uv 3900000',
        f'suspend_success {success}', 'temp_pmic-thermal 35000', 'temp_cpu-thermal 36000',
        '=== json /run/y2/power.json', json.dumps(power),
        '=== json rebornctl-metrics', json.dumps({'audio_xruns': 1.0 if uptime > 100 else 0.0}),
        '=== file /proc/stat', f'ctxt {ctxt}', 'intr 500 0',
        '=== file /proc/interrupts', '           CPU0       CPU1',
        f' 29:  {ctxt}  0  GIC-0  27 Level     arch_timer', f'IPI1:  {ctxt // 2}  1  Rescheduling interrupts',
        '=== file /proc/diskstats', f'179 0 mmcblk0 {ctxt} 0 0 0 7 0 0 0', '179 1 mmcblk0p1 9 0 0 0 9 0 0 0',
        '=== file time_in_state', *time_in_state, '=== file total_trans', '10',
        '=== cpuidle', f'cpu0 state0 WFI {cpuidle}',
        '=== threads', *threads, '=== end'])


A = snapshot(10.0, [
    thread(50, 50, 'reborn', 'reborn', 100),
    thread(51, 50, 'reborn', 'audio', 10, policy=1),
    thread(7, 7, 'kworker/0:1-events_freezable', 'kworker/0:1-events_freezable', 1000),
    thread(9, 9, 'gone', 'gone', 5),
    thread(60, 60, 'reused', 'reused', 5, start=100),
    thread(70, 70, 'odd (name)', 'odd ) x', 1),
    thread(80, 80, 'sh', 'sh', 1),
], ctxt=100, time_in_state=['598000 1000', '1300000 0'], remaining_uah=1000000, cpuidle='10 1000000')
B = snapshot(110.0, [
    thread(50, 50, 'reborn', 'reborn', 200, ticks=(30, 20)),
    thread(51, 50, 'reborn', 'audio', 410, policy=0),
    thread(7, 7, 'kworker/0:1-mm_percpu_wq', 'kworker/0:1-mm_percpu_wq', 1500),
    thread(60, 60, 'reused', 'reused', 9999, start=500),
    thread(70, 70, 'odd (name)', 'odd ) x', 11),
    thread(80, 80, 'sh', 'sh', 900),
], ctxt=1100, time_in_state=['598000 6000', '1300000 5000'], remaining_uah=990000, cpuidle='30 61000000')


class PowerAbTest(unittest.TestCase):
    def setUp(self):
        self.a, self.b = power_ab.parse_snapshot(A), power_ab.parse_snapshot(B)

    def row(self, samples=None, scenario='S1'):
        samples = samples if samples is not None else ['50 cable=0 bl_power=4 lease=PlaybackNormal reapplied=0']
        return power_ab.make_row('r', scenario, 'fifo', self.a, self.b, samples, {})

    def test_parses_comm_with_parenthesis(self):
        self.assertEqual(self.a.threads[70].name, 'odd ) x')
        self.assertEqual(self.b.threads[70].voluntary, 11)

    def test_threads_keyed_by_tid_and_start(self):
        rows = {r['tid']: r for r in self.row()['threads']}
        self.assertEqual(rows[51]['wakeups_s'], 4.0)
        self.assertEqual(rows[51]['policy'], 0)
        self.assertEqual(rows[7]['wakeups_s'], 5.0)  # renamed kworker still counted
        self.assertNotIn(60, rows)  # reused tid (other start time) not counted
        self.assertNotIn(9, rows)
        self.assertNotIn(80, rows)  # the collector itself
        self.assertEqual(rows[50]['cpu_pct'], 0.5)

    def test_groups_collapse_kworker_names(self):
        groups = self.row()['groups']
        self.assertEqual(groups['kworker/0']['wakeups_s'], 5.0)
        self.assertIn('reborn/audio', groups)

    def test_rates_gauge_and_cpufreq(self):
        row = self.row()
        self.assertEqual(row['seconds'], 100.0)
        self.assertEqual(row['ctxt_s'], 10.0)
        self.assertEqual(row['battery']['gauge_mah_used'], 10.0)
        self.assertEqual(row['battery']['gauge_ma'], 360.0)
        self.assertEqual(row['cpufreq']['share_above_1040'], 0.5)
        self.assertEqual(row['cpuidle']['cpu0']['WFI'], {'entries': 20, 'seconds': 60.0})
        self.assertEqual(row['audio']['xruns'], 1.0)
        self.assertEqual(row['interrupts_s']['29 GIC-0 27 Level arch_timer'], 10.0)
        self.assertEqual(row['interrupts_s']['IPI1 Rescheduling interrupts'], 5.0)
        self.assertEqual(row['disk_ios']['mmcblk0'], {'reads': 1000, 'writes': 0})

    def test_window_checks_state(self):
        self.assertTrue(self.row()['window']['valid'])
        lit = self.row(['50 cable=0 bl_power=0 lease=PlaybackNormal reapplied=0'])
        self.assertFalse(lit['window']['valid'])
        self.assertEqual(lit['window']['off_state'], ['50 lit'])
        cable = self.row(['50 cable=1 bl_power=4 lease=PlaybackNormal reapplied=2'])
        self.assertEqual(cable['window']['policy_reapplied'], 2)
        self.assertFalse(cable['window']['valid'])
        self.assertFalse(self.row([])['window']['valid'])


if __name__ == '__main__':
    unittest.main()
