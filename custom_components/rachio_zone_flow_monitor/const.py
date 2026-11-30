"""Constants for the Rachio Zone Flow Monitor integration."""

DOMAIN = "rachio_zone_flow_monitor"

RACHIO_DOMAIN = "rachio"

# Config entry keys. The controller is fixed at setup (entry.data); the rest
# can be changed later through the options flow (entry.options wins).
CONF_CONTROLLER_DEVICE_ID = "controller_device_id"
# Zone number (as a string key, JSON-safe) -> zone switch entity_id.
CONF_ZONES = "zones"
# Schedule switch entity_id -> list of zone numbers that schedule runs.
CONF_SCHEDULES = "schedules"
# Zone numbers whose estimates are flagged `reliable: false`.
CONF_UNRELIABLE_ZONES = "unreliable_zones"
# Hourly cumulative water statistic the attribution reads from.
CONF_WATER_STATISTIC_ID = "water_statistic_id"

# Sensus Analytics writes its hourly chain to the daily-usage sensor's
# long-term statistic. Any cumulative water statistic with hourly `sum` rows
# works.
DEFAULT_WATER_STATISTIC_ID = "sensor.water_sensus_analytics_daily_usage"

# State attribute the core Rachio integration puts on each zone switch.
RACHIO_ZONE_NUMBER_ATTR = "Zone number"

# How long to wait after an hour ends before trusting its meter reading -
# mirrors the Sensus Analytics integration's own hour settle delay
# (default 90): Sensus can read 0 for an hour up to 60+ minutes after it ends.
SETTLE_DELAY_MINUTES = 90

# Sensus's hourly statistic books water one bucket after the hour it actually
# flowed (its readings are timestamped at the end of the hour they cover).
# Attribution reads the bucket this many hours after each hour a valve was
# open, and settling waits correspondingly longer.
METER_LAG_HOURS = 1

# Re-derive attribution for any run finalized within this trailing window on
# every poll, rather than trusting a one-shot computation - Sensus hourly sums
# can be corrected after the fact, and a one-shot read would otherwise bake a
# wrong value in permanently.
RECOMPUTE_WINDOW_HOURS = 48

POLL_INTERVAL_MINUTES = 20

# Minimum on-duration to treat as a real zone cycle rather than a stray
# blip/test pulse. Rachio's ~1-minute "quick check all zones" pulses are not
# real watering; real cycles run well past this.
MIN_CYCLE_SECONDS = 120

# On every setup (including after an HA restart), replay recorder state-
# history since this far back through the same open/close state machine used
# for live events (re-derive from a durable source rather than trust only
# in-memory state accumulated since this instance started). Bounded by the
# recorder's purge window (10 days by default) - set just under it to recover
# as much as possible without querying past what's actually retained. Also
# the window used to suggest a schedule -> zone mapping during setup.
RECONCILE_LOOKBACK_DAYS = 9
