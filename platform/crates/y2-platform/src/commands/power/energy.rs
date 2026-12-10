//! Where the battery went (power plan 2026-11, phase 2; Android's batterystats idea): the power
//! daemon counts, per boot, the time the player spent in each state and, while it runs on the
//! battery, how much the voltage estimate's remaining charge fell in each. The board has no current
//! sensor, so the charge figures are the fuel-gauge estimate's (noisy from one second to the next,
//! meaningful over hours); a measured current per state (`power-profile.json`, written once someone
//! measures with a meter) adds a second estimate, time × current.
//!
//! Written to `/data/system/platform/energy.json` every 10 minutes; the previous boot's record is
//! kept as `energy.previous.json`. Error reports carry both.
//!
//! Power plan 2026-12 (field drain from 59 reports): the dark awake time is split by the reason
//! Reborn gives for not sleeping (`/run/y2/awake.json`), dark playback by output, dark time by the
//! cores online, and each run of sleeps (sleeps with only maintenance wakes between them) gets its
//! own drain, so a boot that sleeps at 30 mA instead of 3 shows itself (`sleep_runs`).
//!
//! Ledger F85: a run's drain is the voltage's, through the battery curve, not the estimate's
//! fall. The estimate started a run inflated after a boot (warm/saved start, oam_run) and dropped
//! to the curve at the first long sleep (28bfe3f8: 85 -> 43 % at 3.712 -> 3.717 V, booked as
//! 30 mA), and its per-wake minimum ratchets loaded-voltage dips down (fleet runs: ~4 mA by the
//! estimate where the voltage says ~1.4).
// SPDX-License-Identifier: GPL-2.0-only
use super::battery::{interpolate, load_profile, BatteryStatus, Table};
use crate::reply::{atomic_json, Failure};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use y2p_contract::sleep::Awake;
use y2p_core::Root;

pub const RECORD: &str = "/data/system/platform/energy.json";
pub const PREVIOUS: &str = "/data/system/platform/energy.previous.json";
/// Reborn's reason for staying awake (`y2p_contract::sleep::Awake`).
pub const AWAKE_RECORD: &str = "/run/y2/awake.json";
/// Currents per state measured with a meter (absent until someone does).
pub const PROFILE: &str = "/data/system/platform/power-profile.json";
const WRITE_EVERY_NS: u64 = 600_000_000_000;
/// A gap longer than this between two awake samples is not counted (the daemon was stopped).
const LONGEST_SAMPLE_NS: u64 = 30_000_000_000;
/// Awake longer than this after a sleep ends its run (a maintenance wake takes seconds).
const RUN_AWAKE_LIMIT_S: f64 = 180.0;
/// Less suspended time than this between two samples is no sleep. Ledger F85: the two clocks are
/// read one after the other, so an awake sample shows microseconds of "suspend" now and then;
/// each one kept a run open and restarted its awake limit, and hours of screen-on playback went
/// into "sleep drain" reports (46 of 139 in 9.3.55-9.3.62). A real suspend lasts seconds.
const MIN_SLEEP_S: f64 = 1.0;
/// The runs kept in the record, newest last.
const RUNS_KEPT: usize = 8;

/// The player's state between two samples; exactly one at a time.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum State {
    /// Suspended (CLOCK_BOOTTIME ran on, CLOCK_MONOTONIC did not).
    Asleep,
    /// A cable is in: the charger, not the battery, carries the load.
    Charger,
    ScreenOn,
    DarkPlaying,
    DarkIdle,
}

impl State {
    pub fn as_str(self) -> &'static str {
        match self {
            State::Asleep => "asleep",
            State::Charger => "charger",
            State::ScreenOn => "screen_on",
            State::DarkPlaying => "dark_playing",
            State::DarkIdle => "dark_idle",
        }
    }
}

/// What one awake sample sees.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Observation {
    pub cable: bool,
    pub screen_on: bool,
    /// The kernel's current workload lease (`Idle`, `PlaybackNormal`, …).
    pub lease: Option<String>,
    pub bluetooth: bool,
    pub wifi: bool,
    /// A Bluetooth device is connected / a Bluetooth stream is open (radiod's state).
    pub bluetooth_connected: bool,
    pub bluetooth_streaming: bool,
    /// `/sys/devices/system/cpu/online` (`0`, `0-3`).
    pub cores: Option<String>,
    /// Reborn's reason for staying awake and its output.
    pub awake: Option<Awake>,
}

impl Observation {
    pub fn read(root: &Root) -> Self {
        let functions = root
            .read("/sys/devices/platform/18070000.connectivity/status")
            .and_then(|s| connectivity_functions(&s))
            .unwrap_or(0);
        let radiod = crate::commands::connectivity::radiod::written(root);
        Observation {
            cable: root
                .read("/sys/class/power_supply/y2-usb-presence/online")
                .as_deref()
                == Some("1"),
            screen_on: root
                .glob("/sys/class/backlight/*/bl_power")
                .first()
                .and_then(|p| std::fs::read_to_string(p).ok())
                .is_some_and(|s| s.trim() == "0"),
            lease: root
                .read("/sys/module/workload/parameters/leases")
                .and_then(|s| s.split_whitespace().next().map(str::to_owned)),
            bluetooth: functions & 1 != 0,
            wifi: functions & (1 << 3) != 0,
            bluetooth_connected: radiod
                .as_ref()
                .is_some_and(|s| s.bluetooth.devices.iter().any(|d| d.connected)),
            bluetooth_streaming: radiod
                .as_ref()
                .is_some_and(|s| !s.bluetooth.pcms.is_empty()),
            cores: root
                .read("/sys/devices/system/cpu/online")
                .map(|s| s.trim().to_owned()),
            awake: root
                .json(AWAKE_RECORD)
                .and_then(|v| serde_json::from_value::<Awake>(v).ok()),
        }
    }

    pub fn state(&self) -> State {
        if self.cable {
            State::Charger
        } else if self.screen_on {
            State::ScreenOn
        } else if self
            .lease
            .as_deref()
            .is_some_and(|l| l.starts_with("Playback"))
        {
            State::DarkPlaying
        } else {
            State::DarkIdle
        }
    }
}

/// `functions=0x…` of the connectivity status line (bit 0 Bluetooth, bit 3 Wi-Fi, conn.h).
fn connectivity_functions(status: &str) -> Option<u32> {
    let value = status
        .split_whitespace()
        .find_map(|field| field.strip_prefix("functions="))?;
    match value.strip_prefix("0x") {
        Some(hex) => u32::from_str_radix(hex, 16).ok(),
        None => value.parse().ok(),
    }
}

/// `power-profile.json`: measured currents per state (mA, keyed like `seconds`).
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
#[serde(default)]
pub struct Profile {
    pub schema: i64,
    /// How and when the currents were measured.
    pub source: String,
    pub currents_ma: BTreeMap<String, f64>,
}

/// `energy.json`.
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
#[serde(default)]
pub struct EnergyRecord {
    pub schema: i64,
    pub boot_id: Option<String>,
    /// Wall time of the first sample (s since the epoch).
    pub since: f64,
    pub updated: f64,
    /// Seconds per state (`State::as_str`).
    pub seconds: BTreeMap<String, f64>,
    /// Awake seconds with Bluetooth or Wi-Fi powered, and per kernel workload lease.
    pub radio_seconds: BTreeMap<String, f64>,
    pub lease_seconds: BTreeMap<String, f64>,
    /// mAh the voltage estimate's remaining charge fell per state while on the battery (a rise,
    /// e.g. a voltage recovering after load, counts negative).
    pub gauge_mah: BTreeMap<String, f64>,
    /// Seconds × the profile's current per state, when a profile exists.
    pub profile_mah: BTreeMap<String, f64>,
    pub profile_source: Option<String>,
    /// Dark awake seconds and gauge mAh per Reborn reason (`unknown` without a record).
    pub awake_seconds: BTreeMap<String, f64>,
    pub awake_gauge_mah: BTreeMap<String, f64>,
    /// Dark playing seconds per output.
    pub output_seconds: BTreeMap<String, f64>,
    /// Dark awake seconds per cores-online set.
    pub cores_seconds: BTreeMap<String, f64>,
    /// The latest runs of sleep on battery, newest last.
    pub sleep_runs: Vec<SleepRun>,
}

/// Sleeps on battery with only short wakes between them: their time and the gauge's fall.
#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
#[serde(default)]
pub struct SleepRun {
    /// Wall time of the run's first sleep (s since the epoch).
    pub since: f64,
    pub asleep_seconds: f64,
    pub awake_seconds: f64,
    /// The voltage estimate's fall over the whole run (kept to compare; see `ma`).
    pub gauge_mah: f64,
    /// The run's average drain, mA: the charge between the voltages just before its second and
    /// its latest sleep, through the battery curve, over the time between them. Both are dark,
    /// quiet moments as a maintenance wake goes back to sleep; the first sleep's is not, it follows
    /// the user's last use (load sag) and is left out. 0 until a third sleep began.
    pub ma: f64,
    /// Seconds between those two moments (what `ma` is measured over).
    pub measured_seconds: f64,
    /// The run still goes on.
    pub open: bool,
    /// Awake seconds since its latest sleep (ends the run past `RUN_AWAKE_LIMIT_S`).
    #[serde(skip)]
    tail: f64,
    /// Sleeps so far in the run.
    #[serde(skip)]
    sleeps: u32,
    /// The voltage (µV) and boottime (s) just before its second sleep.
    #[serde(skip)]
    anchor: Option<(i64, f64)>,
}

impl SleepRun {
    /// Hours `ma` is measured over.
    pub fn measured_hours(&self) -> f64 {
        self.measured_seconds / 3600.0
    }
}

/// The battery curve and capacity that turn two rested voltages into charge.
struct Curve {
    voltage_soc: Table,
    capacity_mah: f64,
}

impl Curve {
    fn load(root: &Root) -> Option<Self> {
        let profile = load_profile(root)?;
        Some(Curve {
            capacity_mah: profile.design_capacity_uah? as f64 / 1000.0,
            voltage_soc: profile.voltage_soc,
        })
    }

    /// mAh between two voltages (positive when `after` is lower).
    fn mah(&self, before: i64, after: i64) -> f64 {
        let percent = |uv: i64| interpolate(&self.voltage_soc, uv as f64);
        (percent(before) - percent(after)) * self.capacity_mah / 100.0
    }
}

/// The two clocks and the remaining charge at one sample.
#[derive(Clone, Copy, Debug)]
struct Mark {
    monotonic_ns: u64,
    boottime_ns: u64,
    /// Wall time (s since the epoch).
    wall: f64,
    remaining_uah: Option<i64>,
    voltage_uv: Option<i64>,
}

/// The daemon's accounting between samples.
pub struct Energy {
    record: EnergyRecord,
    last: Option<Mark>,
    written_ns: Option<u64>,
    saved: bool,
    profile: Option<Profile>,
    curve: Option<Curve>,
}

impl Energy {
    pub fn new(root: &Root, boot_id: Option<String>) -> Self {
        let profile = root
            .json(PROFILE)
            .and_then(|v| serde_json::from_value::<Profile>(v).ok());
        Energy {
            record: EnergyRecord {
                schema: 1,
                boot_id,
                since: root.clock().wall_ns() as f64 / 1e9,
                profile_source: profile.as_ref().map(|p| p.source.clone()),
                ..EnergyRecord::default()
            },
            last: None,
            written_ns: None,
            saved: false,
            profile,
            curve: Curve::load(root),
        }
    }

    /// One sample: the time and charge since the previous one go to the state seen now (the state
    /// of an awake second rarely changes mid-second) or, for the suspended part, to `asleep`.
    pub fn observe(&mut self, root: &Root, battery: &BatteryStatus, seen: &Observation) {
        let clock = root.clock();
        let mark = Mark {
            monotonic_ns: clock.monotonic_ns(),
            boottime_ns: clock.boottime_ns(),
            wall: clock.wall_ns() as f64 / 1e9,
            remaining_uah: battery
                .estimate
                .as_ref()
                .and_then(|e| e.remaining_uah_estimate),
            voltage_uv: battery.voltage_uv,
        };
        if let Some(last) = self.last {
            self.count(&last, &mark, seen, battery.charging);
        }
        self.last = Some(mark);
    }

    fn count(&mut self, last: &Mark, now: &Mark, seen: &Observation, charging: bool) {
        let awake_ns = now.monotonic_ns.saturating_sub(last.monotonic_ns);
        let asleep_ns = now
            .boottime_ns
            .saturating_sub(last.boottime_ns)
            .saturating_sub(awake_ns);
        if awake_ns > LONGEST_SAMPLE_NS {
            return;
        }
        let state = seen.state();
        let (awake, asleep) = (awake_ns as f64 / 1e9, asleep_ns as f64 / 1e9);
        add(&mut self.record.seconds, state.as_str(), awake);
        if asleep > 0.0 {
            add(&mut self.record.seconds, State::Asleep.as_str(), asleep);
        }
        if seen.bluetooth {
            add(&mut self.record.radio_seconds, "bluetooth", awake);
        }
        if seen.wifi {
            add(&mut self.record.radio_seconds, "wifi", awake);
        }
        if let Some(lease) = &seen.lease {
            add(&mut self.record.lease_seconds, lease, awake);
        }
        if seen.bluetooth_connected {
            add(&mut self.record.radio_seconds, "bluetooth_connected", awake);
        }
        if seen.bluetooth_streaming {
            add(&mut self.record.radio_seconds, "bluetooth_streaming", awake);
        }
        let dark = matches!(state, State::DarkIdle | State::DarkPlaying);
        let reason = seen
            .awake
            .as_ref()
            .and_then(|a| a.reason)
            .map_or("unknown", |r| r.as_str());
        if dark {
            add(&mut self.record.awake_seconds, reason, awake);
            let cores = seen.cores.as_deref().unwrap_or("unknown");
            add(&mut self.record.cores_seconds, cores, awake);
        }
        if state == State::DarkPlaying {
            let output = seen
                .awake
                .as_ref()
                .and_then(|a| a.output.as_deref())
                .unwrap_or("unknown");
            add(&mut self.record.output_seconds, output, awake);
        }
        let fall = match (last.remaining_uah, now.remaining_uah) {
            (Some(before), Some(after)) if !charging && state != State::Charger => {
                Some((before - after) as f64 / 1000.0)
            }
            _ => None,
        };
        self.run(last, state, awake, asleep, fall);
        if let (Some(fall), true) = (fall, dark) {
            let total = awake + asleep;
            if total > 0.0 {
                add(
                    &mut self.record.awake_gauge_mah,
                    reason,
                    fall * awake / total,
                );
            }
        }
        if let (Some(before), Some(after), false) =
            (last.remaining_uah, now.remaining_uah, charging)
        {
            if state != State::Charger {
                // A wake splits the fall by time: what the night cost and what the second awake did.
                let fall = (before - after) as f64 / 1000.0;
                let total = awake + asleep;
                if total > 0.0 {
                    add(
                        &mut self.record.gauge_mah,
                        state.as_str(),
                        fall * awake / total,
                    );
                    add(&mut self.record.gauge_mah, "asleep", fall * asleep / total);
                }
            }
        }
        if let Some(profile) = &self.profile {
            for (name, seconds) in [(state.as_str(), awake), ("asleep", asleep)] {
                if let Some(ma) = profile.currents_ma.get(name) {
                    add(&mut self.record.profile_mah, name, ma * seconds / 3600.0);
                }
            }
        }
    }

    /// The run of sleeps this sample belongs to: a sleep opens one (or continues the open one), a
    /// charger or a long wake closes it. The whole gauge fall of its samples counts, the
    /// maintenance wakes' seconds included. `last` is the sample before this one: before a sleep,
    /// the moment the player went to sleep.
    fn run(&mut self, last: &Mark, state: State, awake: f64, asleep: f64, fall: Option<f64>) {
        let slept = asleep >= MIN_SLEEP_S;
        let curve = self.curve.as_ref();
        let runs = &mut self.record.sleep_runs;
        let open = runs.last().is_some_and(|r| r.open);
        let Some(fall) = fall.filter(|_| state != State::Charger) else {
            if let Some(run) = runs.last_mut() {
                run.open = false;
            }
            return;
        };
        if !open {
            if !slept {
                return;
            }
            if runs.len() >= RUNS_KEPT {
                runs.remove(0);
            }
            runs.push(SleepRun {
                since: last.wall,
                open: true,
                ..SleepRun::default()
            });
        }
        let Some(run) = runs.last_mut() else {
            return;
        };
        if slept {
            run.tail = awake;
            run.sleeps += 1;
            let before = last
                .voltage_uv
                .map(|uv| (uv, last.boottime_ns as f64 / 1e9));
            if run.sleeps == 2 {
                run.anchor = before;
            } else if let (Some((uv0, t0)), Some((uv, t)), Some(curve)) =
                (run.anchor, before, curve)
            {
                run.measured_seconds = t - t0;
                if run.measured_seconds > 0.0 {
                    run.ma = curve.mah(uv0, uv) / run.measured_hours();
                }
            }
        } else {
            run.tail += awake;
            if run.tail > RUN_AWAKE_LIMIT_S {
                run.open = false;
                return;
            }
        }
        run.asleep_seconds += asleep;
        run.awake_seconds += awake;
        run.gauge_mah += fall;
    }

    /// Write the record every 10 minutes, the first time 10 minutes after the daemon started (a
    /// bounded test run or a daemon restarted in a loop writes nothing). The minutes run on the
    /// clock that counts suspended time: a player asleep for days is awake only seconds of them,
    /// and an awake-time cadence never wrote that record.
    pub fn save_due(&mut self, root: &Root) -> Result<(), Failure> {
        let now = root.clock().boottime_ns();
        match self.written_ns {
            None => {
                self.written_ns = Some(now);
                Ok(())
            }
            Some(written) if now.saturating_sub(written) < WRITE_EVERY_NS => Ok(()),
            Some(_) => self.save(root),
        }
    }

    /// Write the record now; the first write of this daemon keeps another boot's record as the
    /// previous one.
    pub fn save(&mut self, root: &Root) -> Result<(), Failure> {
        if !self.saved {
            self.rotate(root);
            self.saved = true;
        }
        self.record.updated = root.clock().wall_ns() as f64 / 1e9;
        self.written_ns = Some(root.clock().boottime_ns());
        atomic_json(&root.path(RECORD), &self.record, true)
    }

    /// A record of another boot becomes the previous one; this boot's own is overwritten.
    fn rotate(&self, root: &Root) {
        let old = root
            .json(RECORD)
            .and_then(|v| serde_json::from_value::<EnergyRecord>(v).ok());
        if old.is_some_and(|o| o.boot_id != self.record.boot_id) {
            let _ = std::fs::rename(root.path(RECORD), root.path(PREVIOUS));
        }
    }
}

fn add(map: &mut BTreeMap<String, f64>, key: &str, value: f64) {
    *map.entry(key.to_owned()).or_insert(0.0) += value;
}

#[cfg(test)]
#[path = "energy_tests.rs"]
mod energy_tests;
