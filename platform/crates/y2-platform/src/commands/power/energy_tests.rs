// SPDX-License-Identifier: GPL-2.0-only
use super::*;
use crate::testing::Fixture;
use std::sync::Arc;
use y2p_contract::power::Estimate;
use y2p_core::clock::Manual;

fn fixture() -> (Fixture, Arc<Manual>) {
    let clock = Arc::new(Manual::at(1_000_000_000, 1_000_000_000));
    (Fixture::new().with_clock(clock.clone()), clock)
}

fn battery(remaining_uah: i64, charging: bool) -> BatteryStatus {
    BatteryStatus {
        charging,
        estimate: Some(Estimate {
            design_capacity_uah: None,
            remaining_uah_estimate: Some(remaining_uah),
            estimate_percent: 0,
            anchor_percent: None,
            full_latched: false,
            filtered_voltage_uv: 0,
            start: None,
            calibration_source: String::new(),
        }),
        ..BatteryStatus::default()
    }
}

fn dark() -> Observation {
    Observation {
        lease: Some("Idle".into()),
        bluetooth: true,
        ..Observation::default()
    }
}

#[test]
fn the_state_follows_cable_screen_and_playback_lease() {
    let mut seen = dark();
    assert_eq!(seen.state(), State::DarkIdle);
    seen.lease = Some("PlaybackNormal".into());
    assert_eq!(seen.state(), State::DarkPlaying);
    seen.screen_on = true;
    assert_eq!(seen.state(), State::ScreenOn);
    seen.cable = true;
    assert_eq!(seen.state(), State::Charger);
}

#[test]
fn connectivity_bits_name_bluetooth_and_wifi() {
    let line = "activated=1 powered=1 functions=0x9 calibrated=1";
    assert_eq!(connectivity_functions(line), Some(9));
    assert_eq!(connectivity_functions("powered=0 functions=0 "), Some(0));
    assert_eq!(connectivity_functions("powered=0"), None);
}

#[test]
fn observation_reads_the_kernel_files() {
    let f = Fixture::new();
    f.put(
        "/sys/devices/platform/18070000.connectivity/status",
        "powered=1 functions=0x9\n",
    );
    f.put("/sys/class/power_supply/y2-usb-presence/online", "0\n");
    f.put("/sys/class/backlight/y2-backlight/bl_power", "4\n");
    f.put(
        "/sys/module/workload/parameters/leases",
        "PlaybackNormal remaining_ms=800 min_khz=0\n",
    );
    let seen = Observation::read(&f.root);
    assert_eq!(seen.state(), State::DarkPlaying);
    assert!(seen.bluetooth && seen.wifi && !seen.cable);
    f.put("/sys/class/backlight/y2-backlight/bl_power", "0\n");
    assert_eq!(Observation::read(&f.root).state(), State::ScreenOn);
}

#[test]
fn awake_and_suspended_time_and_the_gauge_fall_go_to_their_states() {
    let (f, clock) = fixture();
    f.put_json(
        PROFILE,
        &serde_json::json!({"schema": 1, "source": "meter test",
        "currents_ma": {"asleep": 2.0, "dark_idle": 40.0}}),
    );
    let mut energy = Energy::new(&f.root, Some("boot".into()));
    energy.observe(&f.root, &battery(1_000_000, false), &dark());
    // One awake second, then 3599 s suspended and one more awake second: 2 mAh fell.
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(999_900, false), &dark());
    clock.suspend(3_599_000_000_000);
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(997_900, false), &dark());
    let r = &energy.record;
    assert_eq!(r.seconds["dark_idle"], 2.0);
    assert_eq!(r.seconds["asleep"], 3599.0);
    assert_eq!(r.radio_seconds["bluetooth"], 2.0);
    assert_eq!(r.lease_seconds["Idle"], 2.0);
    let close = |a: f64, b: f64| (a - b).abs() < 1e-9;
    assert!(close(r.gauge_mah["dark_idle"], 0.1 + 2.0 / 3600.0));
    assert!(close(r.gauge_mah["asleep"], 2.0 * 3599.0 / 3600.0));
    assert!(close(r.profile_mah["asleep"], 2.0 * 3599.0 / 3600.0));
    assert!(close(r.profile_mah["dark_idle"], 40.0 * 2.0 / 3600.0));
    assert_eq!(r.profile_source.as_deref(), Some("meter test"));
}

#[test]
fn charging_counts_time_but_no_gauge_fall() {
    let (f, clock) = fixture();
    let mut energy = Energy::new(&f.root, None);
    let mut seen = dark();
    seen.cable = true;
    energy.observe(&f.root, &battery(1_000_000, true), &seen);
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(1_010_000, true), &seen);
    assert_eq!(energy.record.seconds["charger"], 1.0);
    assert!(energy.record.gauge_mah.is_empty());
}

#[test]
fn a_stopped_daemon_gap_is_not_counted() {
    let (f, clock) = fixture();
    let mut energy = Energy::new(&f.root, None);
    energy.observe(&f.root, &battery(1_000_000, false), &dark());
    clock.advance(60_000_000_000);
    energy.observe(&f.root, &battery(990_000, false), &dark());
    assert!(energy.record.seconds.is_empty());
}

#[test]
fn written_every_10_minutes_and_the_previous_boot_kept() {
    let (f, clock) = fixture();
    f.put_json(RECORD, &serde_json::json!({"schema": 1, "boot_id": "old"}));
    let mut energy = Energy::new(&f.root, Some("new".into()));
    energy.observe(&f.root, &battery(1_000_000, false), &dark());
    energy.save_due(&f.root).unwrap();
    assert_eq!(f.json(RECORD)["boot_id"], "old");
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(1_000_000, false), &dark());
    clock.advance(599_000_000_000);
    energy.save_due(&f.root).unwrap();
    assert_eq!(f.json(RECORD)["boot_id"], "new");
    assert_eq!(f.json(PREVIOUS)["boot_id"], "old");
    assert_eq!(f.json(RECORD)["seconds"]["dark_idle"], 1.0);
}

#[test]
fn a_player_asleep_for_days_still_writes_its_record() {
    let (f, clock) = fixture();
    f.put_json(RECORD, &serde_json::json!({"schema": 1, "boot_id": "old"}));
    let mut energy = Energy::new(&f.root, Some("asleep".into()));
    energy.observe(&f.root, &battery(1_000_000, false), &dark());
    energy.save_due(&f.root).unwrap();
    // Test build 277: 42.8 h asleep with ~200 s awake, and no record was ever written.
    clock.advance(2_000_000_000);
    clock.suspend(1_800_000_000_000);
    clock.advance(2_000_000_000);
    energy.observe(&f.root, &battery(999_000, false), &dark());
    energy.save_due(&f.root).unwrap();
    assert_eq!(f.json(RECORD)["boot_id"], "asleep");
    assert_eq!(f.json(RECORD)["seconds"]["asleep"], 1800.0);
}

fn reason(reason: y2p_contract::sleep::AwakeReason, output: &str) -> Observation {
    Observation {
        awake: Some(y2p_contract::sleep::Awake {
            reason: Some(reason),
            output: Some(output.into()),
        }),
        cores: Some("0".into()),
        ..dark()
    }
}

#[test]
fn dark_time_goes_to_reborns_reason_output_and_cores() {
    use y2p_contract::sleep::AwakeReason;
    let (f, clock) = fixture();
    let mut energy = Energy::new(&f.root, None);
    let mut playing = reason(AwakeReason::Playing, "wired");
    playing.lease = Some("PlaybackNormal".into());
    playing.bluetooth_connected = true;
    energy.observe(&f.root, &battery(1_000_000, false), &playing);
    clock.advance(2_000_000_000);
    energy.observe(&f.root, &battery(999_900, false), &playing);
    let held = reason(AwakeReason::HeadsetPause, "bluetooth");
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(999_850, false), &held);
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(999_850, false), &Observation::default());
    let r = &energy.record;
    assert_eq!(r.awake_seconds["playing"], 2.0);
    assert_eq!(r.awake_seconds["headset_pause"], 1.0);
    assert_eq!(r.awake_seconds["unknown"], 1.0);
    assert_eq!(r.output_seconds["wired"], 2.0);
    assert!(!r.output_seconds.contains_key("bluetooth"));
    assert_eq!(r.cores_seconds["0"], 3.0);
    assert_eq!(r.radio_seconds["bluetooth_connected"], 2.0);
    assert!((r.awake_gauge_mah["playing"] - 0.1).abs() < 1e-9);
    assert!((r.awake_gauge_mah["headset_pause"] - 0.05).abs() < 1e-9);
}

/// A battery curve 1 % per 8 mV over 1000 mAh: 8 mV is 10 mAh.
fn curve(f: &Fixture) {
    f.put_json(
        "/etc/y2linux/battery-profile.json",
        &serde_json::json!({"schema": 1, "voltage_soc": [[3400000, 0], [4200000, 100]],
        "design_capacity_uah": 1000000, "filter_seconds": 30, "rest_seconds": 120,
        "rest_band_uv": 10000, "charging_offset_uv": 0, "seconds_per_percent": 60,
        "provisional": false, "source": "test"}),
    );
}

fn at(remaining_uah: i64, voltage_uv: i64) -> BatteryStatus {
    BatteryStatus {
        voltage_uv: Some(voltage_uv),
        ..battery(remaining_uah, false)
    }
}

/// A night: the last sample before the first sleep, then `hours` one-hour sleeps, each followed
/// by a 20-s maintenance wake whose sample reads `(estimate, voltage)` for that hour.
fn night(f: &Fixture, clock: &Manual, hours: impl Fn(usize) -> (i64, i64), n: usize) -> Energy {
    let mut energy = Energy::new(&f.root, None);
    energy.observe(&f.root, &at(850_000, 3_880_000), &dark());
    for hour in 0..n {
        let (remaining, uv) = hours(hour);
        clock.suspend(3_600_000_000_000);
        clock.advance(20_000_000_000);
        energy.observe(&f.root, &at(remaining, uv), &dark());
    }
    energy
}

#[test]
fn sleeps_with_maintenance_wakes_between_them_are_one_run() {
    let (f, clock) = fixture();
    curve(&f);
    // The panel lit all night (ledger F86): 21.6 mV an hour is 27 mAh an hour.
    let mut energy = night(
        &f,
        &clock,
        |h| {
            (
                850_000 - 27_000 * (h as i64 + 1),
                3_880_000 - 21_600 * (h as i64 + 1),
            )
        },
        6,
    );
    let runs = &energy.record.sleep_runs;
    assert_eq!(runs.len(), 1);
    assert!(runs[0].open);
    // Measured from the moment the second sleep began to the moment the sixth did.
    assert!((runs[0].measured_seconds - 4.0 * 3620.0).abs() < 1e-6);
    assert!(
        (runs[0].ma - 27.0 * 3600.0 / 3620.0).abs() < 1e-6,
        "{}",
        runs[0].ma
    );
    // Four awake minutes end it; the next sleep starts another.
    for _ in 0..12 {
        clock.advance(20_000_000_000);
        energy.observe(&f.root, &at(688_000, 3_750_000), &dark());
    }
    assert!(!energy.record.sleep_runs[0].open);
    clock.suspend(3_600_000_000_000);
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &at(685_000, 3_750_000), &dark());
    let runs = &energy.record.sleep_runs;
    assert_eq!(runs.len(), 2);
    assert!(runs[1].open && runs[1].ma == 0.0 && runs[1].measured_seconds == 0.0);
}

#[test]
fn an_estimate_that_starts_high_is_not_sleep_drain() {
    // Ledger F85, report 28bfe3f8: after the boot the estimate said 85 %, the first long sleep
    // moved it to the curve's 43 % at the same voltage. Booked as the run's fall that was 84 mA
    // over 5 h; the voltage fell 1.6 mV an hour, 2 mA.
    let (f, clock) = fixture();
    curve(&f);
    let energy = night(
        &f,
        &clock,
        |h| {
            (
                430_000 - 2_000 * h as i64,
                3_880_000 - 1_600 * (h as i64 + 1),
            )
        },
        6,
    );
    let run = &energy.record.sleep_runs[0];
    assert!(run.gauge_mah > 400.0);
    assert!((run.ma - 2.0 * 3600.0 / 3620.0).abs() < 1e-6, "{}", run.ma);
}

#[test]
fn clock_skew_is_no_sleep_and_ends_no_run_late() {
    // Ledger F85: the clocks read one after the other gave awake samples microseconds of
    // "suspend"; each restarted the run's awake limit, and an evening of playback went into it.
    let (f, clock) = fixture();
    curve(&f);
    let mut energy = night(&f, &clock, |h| (840_000 - 1_000 * h as i64, 3_870_000), 1);
    let mut playing = dark();
    playing.lease = Some("PlaybackNormal".into());
    for _ in 0..600 {
        clock.suspend(3_000);
        clock.advance(1_000_000_000);
        energy.observe(&f.root, &at(830_000, 3_860_000), &playing);
    }
    let runs = &energy.record.sleep_runs;
    assert_eq!(runs.len(), 1);
    assert!(!runs[0].open);
    assert!(
        runs[0].awake_seconds <= RUN_AWAKE_LIMIT_S + 20.0,
        "{}",
        runs[0].awake_seconds
    );
}

#[test]
fn a_charger_ends_a_run_and_its_time_is_not_counted() {
    let (f, clock) = fixture();
    let mut energy = Energy::new(&f.root, None);
    energy.observe(&f.root, &battery(1_000_000, false), &dark());
    clock.suspend(3_600_000_000_000);
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(997_000, false), &dark());
    let mut cable = dark();
    cable.cable = true;
    clock.advance(1_000_000_000);
    energy.observe(&f.root, &battery(1_100_000, true), &cable);
    let runs = &energy.record.sleep_runs;
    assert_eq!(runs.len(), 1);
    assert!(!runs[0].open);
    assert!(runs[0].gauge_mah < 3.1);
}
