# Rachio Zone Flow Monitor

Informational-only Home Assistant custom integration. Estimates each Rachio
irrigation zone's gallons used per schedule-run by pro-rata-splitting a
whole-house water meter's hourly deltas across whichever zones shared each
touched hour. It uses only Rachio's own zone-switch on/off timestamps and an
existing hourly water statistic (for example from the Sensus Analytics
integration). **No new hardware.**

## Why this exists

A typical residential install has no per-zone (or even per-irrigation) flow
sensor, only a whole-house municipal meter. A single dead zone (stuck valve,
cut wire) out of many is invisible in an aggregate multi-thousand-gallon
cycle. This integration estimates a per-zone signal from data that already
exists, so zone-level trends become visible.

## What it is NOT (yet)

- **Not an exact measurement.** Meter data is hourly at best, and Rachio's
  "cycle and soak" scheduling means 2-4 zones routinely share a single hour
  bucket. Numbers are estimates with real noise.
- **No anomaly detection, no baseline, no alerting.** A future phase could
  add a rolling per-zone baseline, a `binary_sensor` anomaly flag, and a
  notification automation.
- **Low-flow zones (drip, bubblers) are unreliable** for this method: both a
  broken and a working cycle read ~0 gal on a whole-house meter, below its
  resolution. Zones marked as low-flow during setup carry `reliable: false`
  and should be read as noise, not signal.

## Requirements

- The core [Rachio](https://www.home-assistant.io/integrations/rachio/)
  integration, with the controller's zone and schedule switches enabled.
- A cumulative water statistic with hourly `sum` rows, in gallons. The
  default is `sensor.water_sensus_analytics_daily_usage` from the Sensus
  Analytics integration; any statistic with the same shape works.
- The recorder (on by default).

## Installation

### HACS

1. HACS → ⋮ → **Custom repositories** → add
   `https://github.com/zeroth-kp/rachio_zone_flow_monitor`, category
   **Integration**.
2. Install **Rachio Zone Flow Monitor**, then restart Home Assistant.

### Manual

Copy `custom_components/rachio_zone_flow_monitor/` into your HA config's
`custom_components/` directory and restart.

## Setup

1. Settings → Devices & Services → Add Integration → **Rachio Zone Flow
   Monitor**.
2. Pick the Rachio controller and the hourly water statistic.
3. Confirm which zones each schedule runs. Rachio doesn't expose this
   mapping to Home Assistant, so the form is pre-filled from the last ~9 days
   of switch history (zones that turned on while each schedule was running).
   Schedules that haven't run recently start empty. Schedules left empty
   aren't tracked; manual single-zone runs are never tracked.
4. Optionally mark low-flow zones (drip, bubblers).

Everything except the controller can be changed later under the
integration's **Configure** button. Add the integration once per controller
to monitor more than one.

## Entities

One sensor per zone:
`sensor.rachio_zone_flow_monitor_zone_<n>_last_attributed_gallons`
(`state_class: measurement`, unit `gal`). Attributes:

- `zone_switch_entity_id`: the Rachio zone switch it tracks
- `run_timestamp`: when the schedule-run ended
- `hours_touched`: how many hour buckets the zone ran in
- `shared_with_zones`: a rough confidence signal; higher means the estimate
  is split across more competing zones
- `reliable`: `false` for zones marked low-flow

## How it works

- **Run capture.** A schedule switch turning on opens a run; zone switches
  turning on and off inside it become intervals; the schedule switch turning
  off closes it. Zone pulses shorter than 2 minutes (Rachio's "quick check"
  pulses) are ignored.
- **Attribution.** Each touched hour's metered gallons are split across the
  zones that ran in that hour, in proportion to their on-seconds. A
  controller runs one valve at a time, so this is a fair split as long as
  zones flow at similar rates.
- **Meter lag.** Sensus books an hour's water in the following hour's bucket
  (readings are timestamped at the end of the hour they cover), so each
  hour's water is read one bucket later.
- **Settling.** A run is computed only after its last hour plus the meter lag
  plus 90 minutes, since the meter can read 0 for an hour well after it ends.
  Runs from the last 48 hours are recomputed on every poll (every 20
  minutes) in case hourly values get corrected late.

## Restart resilience

Live tracking only sees events from the moment its listeners attach, so on
its own it would miss any schedule run that completed while the integration
wasn't running (an HA restart, or the first hours after installing). On
every setup it replays recorder state history for the schedule and zone
switches from the last 9 days (just under the recorder's default 10-day
purge window) through the same state machine used for live events.
Re-deriving an already-known run is a harmless no-op. A run still open at
that point is picked up by the live listeners. Only the sensor's displayed
value resets to `unknown` across a restart until the next poll recomputes
it.

## Development

```bash
pip install -r requirements_test.txt
pytest tests/
```
