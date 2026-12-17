"""RSSI-based motion detection engine using ZHA internals."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, time as dtime
import logging
import statistics
import time

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import (
    CONF_END, CONF_EVENT_WINDOW, CONF_EVENTS_REQUIRED, CONF_HOLD_MINUTES, CONF_LIGHTS,
    CONF_POLL_SECONDS, CONF_START, CONF_THRESHOLD_DB, DEFAULTS, MEDIAN_SAMPLES, SIGNAL_UPDATE,
)

_LOGGER = logging.getLogger(__name__)
ON_OFF_CLUSTER = 0x0006
READ_TIMEOUT = 5
MAX_FAILED_CYCLES = 3
MAX_BACKOFF_SECONDS = 60.0
MAX_RECENT_TRIGGERS = 10
EVENT_TRIGGER = "rf_motion_trigger"


class RFMotionEngine:
    """Polls ZHA bulbs and turns RSSI disturbances into a motion state."""

    def __init__(self, hass: HomeAssistant, entry_id: str, cfg: dict) -> None:
        self.hass = hass
        self.entry_id = entry_id
        get = lambda k: cfg.get(k, DEFAULTS.get(k))  # noqa: E731
        self.lights: list[str] = cfg[CONF_LIGHTS]
        self.start = dtime.fromisoformat(get(CONF_START))
        self.end = dtime.fromisoformat(get(CONF_END))
        self.hold = float(get(CONF_HOLD_MINUTES)) * 60
        self.threshold = float(get(CONF_THRESHOLD_DB))
        self.poll = float(get(CONF_POLL_SECONDS))
        self.events_required = int(get(CONF_EVENTS_REQUIRED))
        self.event_window = float(get(CONF_EVENT_WINDOW))

        self.available = False
        self.motion = False
        self.last_motion: datetime | None = None
        self.last_trigger_light: str | None = None
        # Diagnostics: kept across _reset() so they survive idle hours; cleared on restart.
        self.disturbance_counts: dict[str, int] = {e: 0 for e in self.lights}
        self.recent_triggers: deque[dict] = deque(maxlen=MAX_RECENT_TRIGGERS)
        self._reset()

    # ---------- detection ----------
    def _reset(self) -> None:
        self._hist: dict[str, deque[int]] = {e: deque(maxlen=MEDIAN_SAMPLES) for e in self.lights}
        self._events: deque[float] = deque()
        self._last_event_mono = 0.0
        self.motion = False

    @property
    def warming_up(self) -> bool:
        """Return True until every configured light has enough baseline samples."""
        min_samples = MEDIAN_SAMPLES // 2
        return any(len(h) < min_samples for h in self._hist.values())

    def _feed(self, light: str, rssi: int, now: float) -> bool:
        """Record an RSSI sample; return True if motion was triggered or refreshed."""
        hist = self._hist[light]
        disturbed = False
        baseline = dev = 0.0
        if len(hist) >= MEDIAN_SAMPLES // 2:
            baseline = statistics.median(hist)
            dev = abs(rssi - baseline)
            if dev >= self.threshold:
                _LOGGER.debug("disturbance %s rssi=%s dev=%.1f", light, rssi, dev)
                self._events.append(now)
                self.disturbance_counts[light] = self.disturbance_counts.get(light, 0) + 1
                disturbed = True
        hist.append(rssi)
        if not disturbed:
            return False
        while self._events and now - self._events[0] > self.event_window:
            self._events.popleft()
        if len(self._events) >= self.events_required:
            self._last_event_mono = now
            self.last_motion = dt_util.now()
            self.last_trigger_light = light
            record = {
                "time": self.last_motion.isoformat(timespec="seconds"),
                "light": light,
                "rssi": rssi,
                "baseline": baseline,
                "deviation": round(dev, 1),
            }
            self.recent_triggers.append(record)
            self.hass.bus.async_fire(EVENT_TRIGGER, {"entry_id": self.entry_id, **record})
            return True
        return False

    def _update_motion(self, now: float, refreshed: bool = False) -> None:
        motion = self._last_event_mono > 0 and now - self._last_event_mono < self.hold
        if motion != self.motion:
            self.motion = motion
            _LOGGER.info("motion -> %s", "on" if motion else "off")
            self._notify()
        elif refreshed:
            self._notify()

    def _is_active(self) -> bool:
        if self.start == self.end:
            return True
        now = dt_util.now().time()
        if self.start < self.end:
            return self.start <= now < self.end
        return now >= self.start or now < self.end  # window crosses midnight

    # ---------- ZHA access ----------
    def _resolve_clusters(self) -> dict[str, object]:
        """Map light entity_id -> (zha device, on/off cluster)."""
        from homeassistant.components.zha.helpers import get_zha_gateway
        from zigpy.types import EUI64

        gateway = get_zha_gateway(self.hass)
        ent_reg, dev_reg = er.async_get(self.hass), dr.async_get(self.hass)
        out = {}
        for entity_id in self.lights:
            try:
                ent = ent_reg.async_get(entity_id)
                dev = dev_reg.async_get(ent.device_id) if ent and ent.device_id else None
                ieee = next((i for d, i in (dev.identifiers if dev else ()) if d == "zha"), None)
                zdev = gateway.get_device(EUI64.convert(ieee)) if ieee else None
                if zdev is None:
                    _LOGGER.warning("%s is not a ZHA device; skipping", entity_id)
                    continue
                cluster = None
                for ep_id, types in zdev.async_get_clusters().items():
                    if ep_id != 0 and ON_OFF_CLUSTER in types.get("in", {}):
                        cluster = types["in"][ON_OFF_CLUSTER]
                        break
                if cluster is None:
                    _LOGGER.warning("%s has no On/Off cluster; skipping", entity_id)
                    continue
                out[entity_id] = (zdev, cluster)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Failed to resolve ZHA cluster for %s: %s", entity_id, err)
        return out

    # ---------- main loop ----------
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(self.entry_id))

    async def run(self) -> None:
        clusters: dict[str, object] = {}
        fail_count: dict[str, int] = {}
        backoff_until: dict[str, float] = {}
        failed_cycles = 0
        while True:
            try:
                if not self._is_active():
                    if self.available:
                        self.available = False
                        self._reset()
                        self._notify()
                        _LOGGER.info("outside active hours; idle")
                    await asyncio.sleep(30)
                    continue

                if not clusters:
                    clusters = self._resolve_clusters()
                    fail_count.clear()
                    backoff_until.clear()
                    failed_cycles = 0
                    if not clusters:
                        if self.available:
                            self.available = False
                            self._reset()
                            self._notify()
                        await asyncio.sleep(30)
                        continue

                if not self.available:
                    self.available = True
                    self._notify()
                    _LOGGER.info("active; polling %d lights", len(clusters))

                now = time.monotonic()
                ready = [eid for eid in clusters if now >= backoff_until.get(eid, 0.0)]
                if not ready:
                    self._update_motion(now)
                    next_ready = min(backoff_until.get(eid, now) for eid in clusters)
                    await asyncio.sleep(min(self.poll, max(0.5, next_ready - now)))
                    continue

                step = self.poll / len(ready)
                any_success = False
                for entity_id in ready:
                    zdev, cluster = clusters[entity_id]
                    t = time.monotonic()
                    try:
                        async with asyncio.timeout(READ_TIMEOUT):
                            await cluster.read_attributes(["on_off"], allow_cache=False, only_cache=False)
                        any_success = True
                        fail_count.pop(entity_id, None)
                        backoff_until.pop(entity_id, None)
                        rssi = zdev.rssi
                        if rssi is not None:
                            refreshed = self._feed(entity_id, rssi, t)
                            self._update_motion(t, refreshed)
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.debug("read failed for %s: %s", entity_id, err)
                        fails = fail_count.get(entity_id, 0) + 1
                        fail_count[entity_id] = fails
                        delay = min(MAX_BACKOFF_SECONDS, 5.0 * (2 ** (fails - 1)))
                        backoff_until[entity_id] = time.monotonic() + delay
                    await asyncio.sleep(max(0.0, step - (time.monotonic() - t)))

                if any_success:
                    failed_cycles = 0
                else:
                    failed_cycles += 1
                    if failed_cycles >= MAX_FAILED_CYCLES:
                        _LOGGER.warning("all lights failed %d cycles; re-resolving ZHA clusters", failed_cycles)
                        clusters = {}

                self._update_motion(time.monotonic())
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                _LOGGER.exception("RF motion loop error; retrying in 10s")
                clusters = {}
                await asyncio.sleep(10)
