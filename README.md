# RF Motion (Zigbee bulbs)

**Turn your existing Zigbee smart bulbs into a motion sensor for Home Assistant — no extra hardware, no hub, and no cloud.**

[![Add to Home Assistant Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=LeonardoPahim&repository=ha-rf-motion)

<p align="center">
  <img src="https://raw.githubusercontent.com/LeonardoPahim/ha-rf-motion/main/docs/how-it-works.gif" alt="How RF Motion works: Zigbee bulbs detect RF signal disruption from movement and report RSSI shifts to Home Assistant" width="860" />
</p>

## What is this?

Normally, knowing whether someone is moving in a room requires buying and mounting a dedicated motion sensor. If you already have Zigbee bulbs connected to Home Assistant, **RF Motion** lets you reuse them instead.

Every Zigbee bulb communicates with your Zigbee coordinator (USB stick/dongle) using radio waves. Because the human body absorbs and reflects radio signals, walking through a room slightly disturbs the signal strength (**RSSI**) between your bulbs and the coordinator. RF Motion monitors those tiny signal changes and creates a standard Home Assistant **Motion `binary_sensor`** that turns `on` when movement is detected and `off` once the room has been still.

> Similar in concept to Philips Hue MotionAware™, but built as a simple, independent, DIY integration that works with any Zigbee bulbs paired to ZHA. **Not affiliated with Philips or Signify.**

## What to expect

- **Good for:** Automatically turning off lights/devices when a room is empty, or tracking general room activity without buying extra sensors.
- **Not ideal for:** Instant doorway triggers (detection takes a few seconds to confirm movement) or detecting someone sitting completely still (use an mmWave presence sensor for that).

## Requirements

- **Home Assistant** (2024.12 or newer; tested on 2026.10+)
- **ZHA** (Zigbee Home Automation) with your bulbs paired directly to it
- **3 or more mains-powered Zigbee bulbs** in the same room (more bulbs spread around the room give better coverage)

> **Not supported:** Zigbee2MQTT and the Philips Hue Bridge integration.

## Installation

### Via Home Assistant Marketplace (recommended, HA 2026.11+)

1. Open **Settings → Marketplace**.
2. Click **Add from link** (top-right).
3. Enter `LeonardoPahim/ha-rf-motion` and click **Add**.
4. Open **RF Motion (Zigbee bulbs)** and click **Install**.
5. Restart Home Assistant.

### Via HACS (HA 2024.12 – 2026.10)

1. Open **HACS** → **⋮** (top-right menu) → **Custom repositories**.
2. Add `https://github.com/LeonardoPahim/ha-rf-motion` with category **Integration**.
3. Search for **RF Motion (Zigbee bulbs)** and install it.
4. Restart Home Assistant.

### Manual

1. Copy `custom_components/rf_motion` into your Home Assistant `config/custom_components/` folder.
2. Restart Home Assistant.

## Setup

Go to **Settings → Devices & services → Add integration → RF Motion (Zigbee bulbs)**.

Pick a name, select your room's ZHA bulbs, and click **Submit** — it works **24/7 out of the box** with sensible defaults. You can add the integration multiple times (once per room) and adjust settings anytime under **Devices & services → RF Motion → Configure**.

### Basic options

| Option | Default | What it does |
|---|---|---|
| **Name** | `RF Motion` | Name of the device and motion sensor entity (e.g. `Living Room RF Motion`) |
| **ZHA lights** | – | The mains-powered Zigbee bulbs in the room to monitor |
| **Turn off after no motion for** | `5 min` | How long the sensor stays `on` after the last detected movement |

### Optional sections (collapsed by default)

- **Active schedule:** Restrict polling to a daily time window (`Active from` / `Active until`). Leave both equal (`00:00`) to run **24/7**. Overnight windows (e.g. `21:00`–`07:00`) work too. Outside the window, the sensor is `unavailable`.
- **Advanced tuning:**
  - **Disturbance threshold** (`2 dB`): How much a bulb's signal must shift from its recent baseline to count as a disturbance.
  - **Disturbances needed to trigger** (`2`): How many disturbances are required before reporting motion (filters out one-off noise).
  - **Detection window** (`60 s`): Time window in which those disturbances must occur.
  - **Poll interval per bulb** (`2 s`): How often each bulb is checked.

## What you get

A dedicated room device with a standard motion sensor entity (`binary_sensor.<name>`) with states `on`, `off`, or `unavailable`, plus these attributes:

- `active_hours` — `"24/7"` or your configured active window
- `warming_up` — `true` during the first few seconds while baselines are calibrating
- `last_motion` — timestamp of the last confirmed movement
- `last_trigger_light` — which bulb saw the disturbance that triggered/refreshed motion
- `lights` — the list of monitored bulbs
- `disturbance_counts` / `recent_triggers` — per-bulb diagnostics for tuning

### Example automation

Turn off the room lights automatically after no movement is detected:

```yaml
alias: Living room lights follow RF motion
triggers:
  - trigger: state
    entity_id: binary_sensor.rf_motion
    to: "off"
actions:
  - action: light.turn_off
    target:
      area_id: living_room
```

Because the sensor switches to `unavailable` (not `off`) when an active schedule ends, this automation won't accidentally turn off your lights at the end of the schedule while you're still in the room.

## Tuning

Every room's radio environment is different, so a few minutes of tuning helps a lot:

1. **Test an empty room:** Leave the room empty for a few minutes. The sensor should stay `off`. If it false-triggers, raise **Disturbance threshold** (try `3 dB`) or **Disturbances needed** (try `3`).
2. **Test normal movement:** Walk around the room. If it doesn't trigger, lower **Disturbance threshold** (try `1.5 dB`) or include bulbs on the opposite side of the room.
3. **Inspect live disturbances (optional):** Check the `disturbance_counts` and `recent_triggers` entity attributes, or enable debug logging in `configuration.yaml`:
   ```yaml
   logger:
     logs:
       custom_components.rf_motion: debug
   ```

## How it works

On every poll cycle, RF Motion asks each bulb for its current On/Off state via ZHA—a lightweight, read-only check that never changes the light. When the bulb replies, ZHA records the reply's signal strength (RSSI).

Each bulb maintains a rolling median of its last 10 RSSI readings as a live baseline (so it adapts naturally if a door opens or furniture moves). Whenever a reading deviates from that baseline by at least the **Disturbance threshold**, it counts as a disturbance. Once enough disturbances happen within the configured window, the motion sensor turns `on`, and it turns back `off` after no qualifying motion is seen for the hold duration.

## Limitations

- **Movement only:** Someone sitting still on a couch won't disturb the signal enough to keep triggering motion.
- **Coverage follows radio paths:** Detection works best where people walk *between* your bulbs and your Zigbee coordinator (or nearby routers).
- **Wall-switched bulbs:** Bulbs powered off at a physical wall switch can't be polled; RF Motion automatically backs off from unreachable bulbs so they don't slow down the rest.
- **Extra Zigbee traffic:** Polling sends one tiny attribute read per bulb per interval (e.g., 4 bulbs at `2 s` = 2 messages/sec). That's negligible on most networks, and you can raise the poll interval if yours is busy.
- **Environmental noise:** Pets, people in adjacent rooms, Wi-Fi interference, or metal doors can cause false triggers—tune the threshold for your space.
