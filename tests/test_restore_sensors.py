"""Unit tests for RestoreEntity support in sensor.py and binary_sensor.py."""

import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]
SENSOR_SOURCE = ROOT / "custom_components/aqara_gateway/sensor.py"
BINARY_SOURCE = ROOT / "custom_components/aqara_gateway/binary_sensor.py"


class _DummyGenericBase:
    def __init__(self, gateway, device, attr):
        self.gateway = gateway
        self.device = device
        self._attr = attr
        self._state = None
        self.added_super_called = False

    async def async_added_to_hass(self):
        self.added_super_called = True
        if "init" in self.device:
            self.update(self.device["init"])

    def async_write_ha_state(self):
        pass

    def schedule_update_ha_state(self):
        pass


class _DummyRestoreEntity:
    _last_state = None
    restore_registered = False

    async def async_added_to_hass(self):
        self.restore_registered = True

    async def async_get_last_state(self):
        return self._last_state


class _DummyRestoreSensor(_DummyRestoreEntity):
    _last_sensor_data = None

    async def async_get_last_sensor_data(self):
        return self._last_sensor_data


def _parse_datetime(value: str):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _load_sensor_classes():
    module = ast.parse(SENSOR_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        n for n in module.body
        if isinstance(n, ast.ClassDef)
        and n.name in ("GatewaySensor", "GatewayLastSeenSensor")
    ]
    ns = {
        "GatewayGenericDevice": _DummyGenericBase,
        "RestoreSensor": _DummyRestoreSensor,
        "RestoreEntity": _DummyRestoreEntity,
        "EntityCategory": SimpleNamespace(DIAGNOSTIC="diagnostic"),
        "now": lambda: datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
        "parse_datetime": _parse_datetime,
        "UNITS": {"battery": "%", "power": "W", "consumption": "kWh", "temperature": "°C"},
        "ICONS": {},
        "ATTR_BATTERY_LEVEL": "battery_level",
        "ATTR_LQI": "lqi",
        "ATTR_VOLTAGE": "voltage",
        "ATTR_CHIP_TEMPERATURE": "chip_temperature",
        "BATTERY": "battery",
        "CHIP_TEMPERATURE": "chip_temperature",
        "LQI": "lqi",
        "VOLTAGE": "voltage",
        "POWER": "power",
        "LOAD_POWER": "load_power",
        "STATE_UNKNOWN": "unknown",
        "STATE_UNAVAILABLE": "unavailable",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SENSOR_SOURCE), "exec"), ns)
    return ns["GatewaySensor"], ns["GatewayLastSeenSensor"]


def _load_binary_classes():
    module = ast.parse(BINARY_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        n
        for n in module.body
        if (
            isinstance(n, ast.Assign)
            and any(
                isinstance(t, ast.Name)
                and t.id in ("DEVICE_CLASS", "_RESTORABLE_BINARY_ATTRS")
                for t in n.targets
            )
        )
        or (
            isinstance(n, ast.ClassDef)
            and n.name in ("GatewayBinarySensor", "GatewaWaterLeakSensor")
        )
    ]
    ns = {
        "GatewayGenericDevice": _DummyGenericBase,
        "BinarySensorEntity": type("BinarySensorEntity", (), {}),
        "BinarySensorDeviceClass": SimpleNamespace(DOOR="door", MOISTURE="moisture"),
        "RestoreEntity": _DummyRestoreEntity,
        "STATE_ON": "on",
        "STATE_OFF": "off",
        "ATTR_BATTERY_LEVEL": "battery_level",
        "ATTR_CHIP_TEMPERATURE": "chip_temperature",
        "ATTR_LQI": "lqi",
        "ATTR_VOLTAGE": "voltage",
        "BATTERY": "battery",
        "CHIP_TEMPERATURE": "chip_temperature",
        "LQI": "lqi",
        "VOLTAGE": "voltage",
        "DATA_CUSTOMIZE": "customize",
        "CONF_INVERT_STATE": "invert_state",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(BINARY_SOURCE), "exec"), ns)
    return ns["GatewayBinarySensor"], ns["GatewaWaterLeakSensor"]


GatewaySensor, GatewayLastSeenSensor = _load_sensor_classes()
GatewayBinarySensor, GatewaWaterLeakSensor = _load_binary_classes()


class RestoreSensorTests(unittest.IsolatedAsyncioTestCase):
    async def test_numeric_sensors_restore_native_value_and_unit(self):
        ent = GatewaySensor(object(), {"type": "ble"}, "temperature")
        # Saved display state might be in °F, while native sensor data is in °C.
        ent._last_state = SimpleNamespace(
            state="70.7",
            attributes={"battery_level": 88, "lqi": 140},
        )
        ent._last_sensor_data = SimpleNamespace(
            native_value=21.5,
            native_unit_of_measurement="°C",
        )
        await ent.async_added_to_hass()
        self.assertAlmostEqual(ent.native_value, 21.5)
        self.assertEqual(ent.native_unit_of_measurement, "°C")
        self.assertEqual(ent.extra_state_attributes["battery_level"], 88)
        self.assertEqual(ent.extra_state_attributes["lqi"], 140)
        self.assertTrue(ent.added_super_called)
        self.assertTrue(ent.restore_registered)

        # Restored unit is preserved until a live update overrides it.
        ent2 = GatewaySensor(object(), {"type": "zigbee"}, "consumption")
        ent2._last_sensor_data = SimpleNamespace(
            native_value=209980.0,
            native_unit_of_measurement="Wh",
        )
        await ent2.async_added_to_hass()
        self.assertAlmostEqual(ent2.native_value, 209980.0)
        self.assertEqual(ent2.native_unit_of_measurement, "Wh")

        ent2.update({"consumption": 210.5})
        self.assertAlmostEqual(ent2.native_value, 210.5)
        self.assertEqual(ent2.native_unit_of_measurement, "kWh")

    async def test_numeric_sensor_skips_display_state_without_native_data(self):
        ent = GatewaySensor(object(), {"type": "zigbee"}, "temperature")
        ent._last_state = SimpleNamespace(state="70.7", attributes={})
        ent._last_sensor_data = None
        await ent.async_added_to_hass()
        self.assertIsNone(ent.native_value)
        self.assertEqual(ent.native_unit_of_measurement, "°C")

        ent_live = GatewaySensor(
            object(), {"type": "zigbee", "init": {"battery": 95}}, "battery"
        )
        ent_live._last_sensor_data = SimpleNamespace(
            native_value=67,
            native_unit_of_measurement="%",
        )
        await ent_live.async_added_to_hass()
        self.assertEqual(ent_live.native_value, 95)

    async def test_last_seen_uses_datetime_native_value(self):
        ent = GatewayLastSeenSensor(object(), {"type": "zigbee"}, "last_seen")
        ent._last_state = SimpleNamespace(
            state="2026-01-01T10:30:00+00:00", attributes={}
        )
        await ent.async_added_to_hass()
        self.assertIsInstance(ent.native_value, datetime)
        self.assertEqual(
            ent.native_value, datetime(2026, 1, 1, 10, 30, 0, tzinfo=timezone.utc)
        )

        ent.update({})
        self.assertIsInstance(ent.native_value, datetime)

    async def test_water_leak_restores_state_and_attributes(self):
        ent = GatewaWaterLeakSensor(object(), {"type": "zigbee"}, "moisture")
        ent._last_state = SimpleNamespace(
            state="off",
            attributes={"battery_level": 67, "lqi": 112, "voltage": "3.015", "chip_temperature": 24},
        )
        await ent.async_added_to_hass()
        self.assertIs(ent.is_on, False)
        attrs = ent.extra_state_attributes
        self.assertEqual(attrs["battery_level"], 67)
        self.assertEqual(attrs["lqi"], 112)
        self.assertEqual(attrs["voltage"], "3.015")
        self.assertEqual(attrs["chip_temperature"], 24)
        self.assertFalse(ent.should_poll)
        self.assertTrue(ent.restore_registered)

    async def test_transient_binary_sensor_does_not_restore(self):
        ent = GatewayBinarySensor(object(), {"type": "zigbee"}, "switch")
        ent._last_state = SimpleNamespace(state="on", attributes={})
        await ent.async_added_to_hass()
        self.assertIsNone(ent.is_on)
        self.assertFalse(ent.restore_registered)


if __name__ == "__main__":
    unittest.main()
