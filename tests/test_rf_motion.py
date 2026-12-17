"""Unit tests for RF Motion engine, binary sensor, config flow, and metadata."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _install_ha_stubs() -> None:
    """Install minimal Home Assistant & voluptuous stubs when HA is not installed."""
    if "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")
        vol.Required = lambda key, default=None: key
        vol.Schema = lambda mapping: mapping
        sys.modules["voluptuous"] = vol

    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    core.callback = lambda fn: fn

    const = types.ModuleType("homeassistant.const")
    const.CONF_NAME = "name"
    const.Platform = types.SimpleNamespace(BINARY_SENSOR="binary_sensor")

    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = object
    config_entries.ConfigFlowResult = dict

    class _BaseFlow:
        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__()

        def async_show_form(self, *, step_id, data_schema, errors=None):
            return {"type": "form", "step_id": step_id, "errors": errors or {}, "data_schema": data_schema}

        def async_create_entry(self, *, title=None, data=None):
            return {"type": "create_entry", "title": title, "data": data}

    class ConfigFlow(_BaseFlow):
        pass

    class OptionsFlow(_BaseFlow):
        config_entry: object

    config_entries.ConfigFlow = ConfigFlow
    config_entries.OptionsFlow = OptionsFlow

    data_entry_flow = types.ModuleType("homeassistant.data_entry_flow")
    data_entry_flow.section = lambda schema, options=None: ("section", schema, options or {})

    components = types.ModuleType("homeassistant.components")
    binary_sensor_mod = types.ModuleType("homeassistant.components.binary_sensor")
    binary_sensor_mod.BinarySensorDeviceClass = types.SimpleNamespace(MOTION="motion")

    class BinarySensorEntity:
        pass

    binary_sensor_mod.BinarySensorEntity = BinarySensorEntity
    components.binary_sensor = binary_sensor_mod

    helpers = types.ModuleType("homeassistant.helpers")
    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.DeviceEntryType = types.SimpleNamespace(SERVICE="service")
    dr.DeviceInfo = lambda **kw: dict(kw)
    er = types.ModuleType("homeassistant.helpers.entity_registry")
    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = object
    dispatcher = types.ModuleType("homeassistant.helpers.dispatcher")
    dispatcher.async_dispatcher_send = MagicMock()
    dispatcher.async_dispatcher_connect = MagicMock()

    selector = types.ModuleType("homeassistant.helpers.selector")
    selector.NumberSelectorMode = types.SimpleNamespace(BOX="box")
    selector.NumberSelectorConfig = lambda **kw: kw
    selector.NumberSelector = lambda cfg: ("number", cfg)
    selector.EntitySelectorConfig = lambda **kw: kw
    selector.EntitySelector = lambda cfg: ("entity", cfg)
    selector.TimeSelector = lambda: ("time",)

    helpers.device_registry = dr
    helpers.entity_registry = er
    helpers.entity_platform = entity_platform
    helpers.dispatcher = dispatcher
    helpers.selector = selector

    util = types.ModuleType("homeassistant.util")
    dt_mod = types.ModuleType("homeassistant.util.dt")
    dt_mod.now = lambda: datetime(2026, 11, 30, 15, 0, 0, tzinfo=timezone.utc)
    util.dt = dt_mod

    for name, mod in {
        "homeassistant": ha,
        "homeassistant.core": core,
        "homeassistant.const": const,
        "homeassistant.config_entries": config_entries,
        "homeassistant.data_entry_flow": data_entry_flow,
        "homeassistant.components": components,
        "homeassistant.components.binary_sensor": binary_sensor_mod,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.device_registry": dr,
        "homeassistant.helpers.entity_registry": er,
        "homeassistant.helpers.entity_platform": entity_platform,
        "homeassistant.helpers.dispatcher": dispatcher,
        "homeassistant.helpers.selector": selector,
        "homeassistant.util": util,
        "homeassistant.util.dt": dt_mod,
    }.items():
        sys.modules[name] = mod


_install_ha_stubs()

from custom_components.rf_motion import binary_sensor, config_flow, engine as engine_mod  # noqa: E402
from custom_components.rf_motion.const import (  # noqa: E402
    CONF_END,
    CONF_EVENT_WINDOW,
    CONF_EVENTS_REQUIRED,
    CONF_HOLD_MINUTES,
    CONF_LIGHTS,
    CONF_POLL_SECONDS,
    CONF_START,
    CONF_THRESHOLD_DB,
    DEFAULTS,
    DOMAIN,
    SECTION_ADVANCED,
    SECTION_SCHEDULE,
)
from custom_components.rf_motion.engine import RFMotionEngine  # noqa: E402


def _make_engine(**overrides) -> RFMotionEngine:
    cfg = {
        CONF_LIGHTS: ["light.a", "light.b"],
        CONF_START: "12:00:00",
        CONF_END: "21:00:00",
        CONF_HOLD_MINUTES: 5,
        CONF_THRESHOLD_DB: 2.0,
        CONF_POLL_SECONDS: 2.0,
        CONF_EVENTS_REQUIRED: 2,
        CONF_EVENT_WINDOW: 60,
        **overrides,
    }
    return RFMotionEngine(MagicMock(), "entry_1", cfg)


class TestRFMotionEngine(unittest.TestCase):
    def test_default_schedule_is_24_7(self) -> None:
        eng = RFMotionEngine(MagicMock(), "entry_default", {CONF_LIGHTS: ["light.a"]})
        self.assertEqual(DEFAULTS[CONF_START], "00:00:00")
        self.assertEqual(DEFAULTS[CONF_END], "00:00:00")
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 3, 14)):
            self.assertTrue(eng._is_active())

    def test_warmup_and_trigger_threshold(self) -> None:
        eng = _make_engine(lights=["light.a"])
        self.assertTrue(eng.warming_up)
        # 5 baseline readings for light.a (warm-up)
        for i in range(5):
            self.assertFalse(eng._feed("light.a", -60, float(i)))
        self.assertFalse(eng.warming_up)
        self.assertIsNone(eng.last_trigger_light)
        self.assertIsNone(eng.last_motion)

        # Single disturbance is filtered out and must not set last_trigger_light
        self.assertFalse(eng._feed("light.a", -57, 10.0))
        self.assertIsNone(eng.last_trigger_light)
        self.assertIsNone(eng.last_motion)

        # Second disturbance within window triggers motion
        self.assertTrue(eng._feed("light.a", -56, 12.0))
        self.assertEqual(eng.last_trigger_light, "light.a")
        self.assertIsNotNone(eng.last_motion)
        self.assertEqual(eng._last_event_mono, 12.0)

    def test_records_which_light_triggered(self) -> None:
        eng = _make_engine()
        for light in ("light.a", "light.b"):
            for i in range(5):
                eng._feed(light, -60, float(i))

        # a disturbs once (counted, no trigger), then b disturbs and completes the trigger
        self.assertFalse(eng._feed("light.a", -57, 10.0))
        self.assertEqual(len(eng.recent_triggers), 0)
        self.assertTrue(eng._feed("light.b", -56, 12.0))

        self.assertEqual(eng.disturbance_counts, {"light.a": 1, "light.b": 1})
        self.assertEqual(len(eng.recent_triggers), 1)
        rec = eng.recent_triggers[0]
        self.assertEqual((rec["light"], rec["rssi"], rec["baseline"], rec["deviation"]), ("light.b", -56, -60, 4.0))
        eng.hass.bus.async_fire.assert_called_once_with(
            engine_mod.EVENT_TRIGGER, {"entry_id": "entry_1", **rec}
        )

        # log is bounded and survives _reset() (idle hours)
        for t in range(20, 20 + 2 * engine_mod.MAX_RECENT_TRIGGERS + 4):
            eng._feed("light.a", -56 if t % 2 else -64, float(t))
        eng._reset()
        self.assertLessEqual(len(eng.recent_triggers), engine_mod.MAX_RECENT_TRIGGERS)
        self.assertGreater(eng.disturbance_counts["light.a"], 1)

    def test_quiet_polls_do_not_extend_hold_timer(self) -> None:
        eng = _make_engine(events_required=2, event_window_seconds=60)
        for i in range(5):
            eng._feed("light.a", -60, float(i))
        self.assertFalse(eng._feed("light.a", -57, 10.0))
        self.assertTrue(eng._feed("light.a", -56, 12.0))
        first_motion_ts = eng.last_motion

        # Subsequent quiet readings within event_window must NOT advance _last_event_mono
        for t in (14.0, 20.0, 40.0, 58.0):
            self.assertFalse(eng._feed("light.a", -60, t))
        self.assertEqual(eng._last_event_mono, 12.0)
        self.assertEqual(eng.last_motion, first_motion_ts)

    def test_events_expire_outside_window(self) -> None:
        eng = _make_engine(events_required=2, event_window_seconds=10)
        for i in range(5):
            eng._feed("light.a", -60, float(i))
        self.assertFalse(eng._feed("light.a", -55, 10.0))
        # 15 seconds later (> 10s window), old event expires so this alone doesn't trigger
        self.assertFalse(eng._feed("light.a", -55, 25.0))
        self.assertEqual(eng._last_event_mono, 0.0)

    def test_update_motion_transitions_and_refresh_notify(self) -> None:
        eng = _make_engine(hold_minutes=1)
        eng._notify = MagicMock()

        eng._last_event_mono = 100.0
        eng._update_motion(100.0, refreshed=True)
        self.assertTrue(eng.motion)
        self.assertEqual(eng._notify.call_count, 1)

        # Quiet poll while motion is on -> no notify
        eng._update_motion(110.0, refreshed=False)
        self.assertEqual(eng._notify.call_count, 1)

        # New trigger while motion is already on -> notifies to update attributes
        eng._last_event_mono = 120.0
        eng._update_motion(120.0, refreshed=True)
        self.assertEqual(eng._notify.call_count, 2)

        # After hold (60s) expires -> motion turns off and notifies
        eng._update_motion(181.0, refreshed=False)
        self.assertFalse(eng.motion)
        self.assertEqual(eng._notify.call_count, 3)

    def test_is_active_windows(self) -> None:
        eng = _make_engine(start="12:00:00", end="21:00:00")
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 15, 0)):
            self.assertTrue(eng._is_active())
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 22, 0)):
            self.assertFalse(eng._is_active())

        # Crosses midnight
        night = _make_engine(start="21:00:00", end="07:00:00")
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 23, 30)):
            self.assertTrue(night._is_active())
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 6, 59)):
            self.assertTrue(night._is_active())
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 12, 0)):
            self.assertFalse(night._is_active())

        # 24/7 when start == end
        always = _make_engine(start="00:00:00", end="00:00:00")
        with patch.object(engine_mod.dt_util, "now", return_value=datetime(2026, 11, 30, 3, 14)):
            self.assertTrue(always._is_active())


class TestBinarySensor(unittest.TestCase):
    def test_device_info_and_attributes(self) -> None:
        eng = _make_engine(start="00:00:00", end="00:00:00")
        entry = types.SimpleNamespace(entry_id="abc123", title="Living Room", runtime_data=eng)
        sensor = binary_sensor.RFMotionBinarySensor(entry)
        self.assertEqual(sensor._attr_unique_id, "abc123_motion")
        self.assertEqual(sensor._attr_name, "Living Room")
        self.assertEqual(sensor._attr_device_info["identifiers"], {(DOMAIN, "abc123")})
        attrs = sensor.extra_state_attributes
        self.assertEqual(attrs["active_hours"], "24/7")
        self.assertTrue(attrs["warming_up"])

        eng_sched = _make_engine(start="12:00:00", end="21:00:00")
        entry2 = types.SimpleNamespace(entry_id="def456", title="Bedroom", runtime_data=eng_sched)
        sensor2 = binary_sensor.RFMotionBinarySensor(entry2)
        self.assertEqual(sensor2.extra_state_attributes["active_hours"], "12:00-21:00")


class TestEngineRunLoop(unittest.IsolatedAsyncioTestCase):
    async def test_stays_unavailable_when_no_clusters_resolve(self) -> None:
        eng = _make_engine(start="00:00:00", end="00:00:00")
        eng._resolve_clusters = MagicMock(return_value={})
        eng._notify = MagicMock()

        async def stop_on_sleep(_):
            raise asyncio.CancelledError

        with patch.object(engine_mod.asyncio, "sleep", side_effect=stop_on_sleep):
            with self.assertRaises(asyncio.CancelledError):
                await eng.run()

        self.assertFalse(eng.available)
        eng._notify.assert_not_called()

    async def test_reresolves_clusters_after_consecutive_failures(self) -> None:
        eng = _make_engine(start="00:00:00", end="00:00:00", poll_seconds=1.0)
        zdev = MagicMock(rssi=-60)
        cluster = MagicMock()
        cluster.read_attributes = AsyncMock(side_effect=RuntimeError("zha reloaded"))
        eng._resolve_clusters = MagicMock(return_value={"light.a": (zdev, cluster)})
        eng._notify = MagicMock()

        now = [1000.0]

        def fake_monotonic():
            return now[0]

        async def advance_sleep(delay):
            now[0] += max(delay, 100.0)
            if eng._resolve_clusters.call_count >= 2:
                raise asyncio.CancelledError

        with (
            patch.object(engine_mod.time, "monotonic", side_effect=fake_monotonic),
            patch.object(engine_mod.asyncio, "sleep", side_effect=advance_sleep),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await eng.run()

        self.assertGreaterEqual(eng._resolve_clusters.call_count, 2)


class TestConfigFlowAndMetadata(unittest.IsolatedAsyncioTestCase):
    async def test_config_and_options_flow_flatten_sections_and_validate_lights(self) -> None:
        cf = config_flow.RFMotionConfigFlow()
        res = await cf.async_step_user({"name": "Living", CONF_LIGHTS: []})
        self.assertEqual(res["type"], "form")
        self.assertEqual(res["errors"], {CONF_LIGHTS: "no_lights"})

        ok = await cf.async_step_user(
            {
                "name": "  Living Room  ",
                CONF_LIGHTS: ["light.a"],
                CONF_HOLD_MINUTES: 7,
                SECTION_SCHEDULE: {CONF_START: "08:00:00", CONF_END: "22:00:00"},
                SECTION_ADVANCED: {
                    CONF_THRESHOLD_DB: 2.5,
                    CONF_EVENTS_REQUIRED: 3,
                    CONF_EVENT_WINDOW: 45,
                    CONF_POLL_SECONDS: 1.5,
                },
            }
        )
        self.assertEqual(ok["type"], "create_entry")
        self.assertEqual(ok["title"], "Living Room")
        self.assertEqual(ok["data"][CONF_START], "08:00:00")
        self.assertEqual(ok["data"][CONF_THRESHOLD_DB], 2.5)
        self.assertNotIn(SECTION_SCHEDULE, ok["data"])
        self.assertNotIn(SECTION_ADVANCED, ok["data"])

        of = config_flow.RFMotionOptionsFlow()
        of.config_entry = types.SimpleNamespace(data={CONF_LIGHTS: ["light.a"]}, options={})
        res_opt = await of.async_step_init({CONF_LIGHTS: []})
        self.assertEqual(res_opt["type"], "form")
        self.assertEqual(res_opt["errors"], {CONF_LIGHTS: "no_lights"})

        ok_opt = await of.async_step_init(
            {
                CONF_LIGHTS: ["light.a", "light.b"],
                CONF_HOLD_MINUTES: 10,
                SECTION_SCHEDULE: {CONF_START: "00:00:00", CONF_END: "00:00:00"},
                SECTION_ADVANCED: {CONF_THRESHOLD_DB: 3.0},
            }
        )
        self.assertEqual(ok_opt["type"], "create_entry")
        self.assertEqual(ok_opt["data"][CONF_THRESHOLD_DB], 3.0)

    def test_json_files_brand_and_manifest_rules(self) -> None:
        comp = ROOT / "custom_components" / "rf_motion"
        hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        self.assertIn("name", hacs)
        self.assertNotIn("render_readme", hacs)

        manifest = json.loads((comp / "manifest.json").read_text(encoding="utf-8"))
        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))

        strings = json.loads((comp / "strings.json").read_text(encoding="utf-8"))
        en = json.loads((comp / "translations" / "en.json").read_text(encoding="utf-8"))
        pt_br = json.loads((comp / "translations" / "pt-BR.json").read_text(encoding="utf-8"))
        self.assertEqual(strings, en)
        self.assertIn("no_lights", strings["options"]["error"])

        def _key_shape(obj):
            return {k: _key_shape(v) for k, v in obj.items()} if isinstance(obj, dict) else None

        self.assertEqual(_key_shape(strings), _key_shape(pt_br))
        self.assertTrue((comp / "brand" / "icon.png").is_file())
        self.assertTrue((comp / "brand" / "icon@2x.png").is_file())


if __name__ == "__main__":
    unittest.main()
