"""Unit tests for AqaraGenericClimate (Thermostat S2 and related models)."""

import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLIMATE_SOURCE = ROOT / "custom_components/aqara_gateway/climate.py"


class _HVACMode:
    OFF = "off"
    HEAT = "heat"
    COOL = "cool"


class _HVACAction:
    OFF = "off"
    HEATING = "heating"
    COOLING = "cooling"
    IDLE = "idle"


class _ClimateEntityFeature:
    TARGET_TEMPERATURE = 1
    FAN_MODE = 8
    TURN_OFF = 128
    TURN_ON = 256


class _UnitOfTemperature:
    CELSIUS = "°C"


class _DummyBase:
    def __init__(self, gateway, device, attr):
        self.gateway = gateway
        self.device = device
        self._attr = attr
        self.updates = 0
        self.added = False
        self.removed = False

    @property
    def extra_state_attributes(self):
        return {}

    async def async_added_to_hass(self):
        self.added = True

    async def async_will_remove_from_hass(self):
        self.removed = True

    def schedule_update_ha_state(self):
        self.updates += 1

    def debug(self, msg):
        pass


class _DummyRestoreEntity:
    _last_state = None
    restore_added = False
    restore_removed = False

    async def async_added_to_hass(self):
        self.restore_added = True

    async def async_will_remove_from_hass(self):
        self.restore_removed = True

    async def async_get_last_state(self):
        return self._last_state


class _DummyClimateEntity:
    pass


class _DummyRestoreClimate(_DummyClimateEntity, _DummyRestoreEntity):
    _last_climate_data = None

    async def async_get_last_climate_data(self, *, validate_range: bool = False):
        return self._last_climate_data


class _DummyGateway:
    def __init__(self):
        self.sent = []

    def send(self, device, data):
        self.sent.append((device, dict(data)))


def _load_generic_climate():
    module = ast.parse(CLIMATE_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        node
        for node in module.body
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name)
                and t.id in ("_CLIMATE_MODE_MAP", "_THERMOSTAT_S2_MODELS")
                for t in node.targets
            )
        )
        or (isinstance(node, ast.ClassDef) and node.name == "AqaraGenericClimate")
    ]
    ns = {
        "ATTR_TEMPERATURE": "temperature",
        "ATTR_CURRENT_TEMPERATURE": "current_temperature",
        "PRECISION_WHOLE": 1.0,
        "UnitOfTemperature": _UnitOfTemperature,
        "HVACMode": _HVACMode,
        "HVACAction": _HVACAction,
        "ClimateEntityFeature": _ClimateEntityFeature,
        "GatewayGenericDevice": _DummyBase,
        "ClimateEntity": _DummyClimateEntity,
        "RestoreEntity": _DummyRestoreEntity,
        "RestoreClimate": _DummyRestoreClimate,
        "HVAC_MODES": [_HVACMode.HEAT, _HVACMode.COOL, _HVACMode.OFF],
        "FAN_MODES": ["low", "medium", "high", "auto"],
        "AC_STATE_HVAC": {
            _HVACMode.OFF: 0x01,
            _HVACMode.HEAT: 0x10,
            _HVACMode.COOL: 0x11,
        },
        "AC_STATE_FAN": {
            "low": 0x00,
            "medium": 0x10,
            "high": 0x20,
            "auto": 0x30,
        },
        "AC_STATE_FAN2": {
            "low": 1,
            "medium": 2,
            "high": 3,
            "auto": 0,
        },
        "_LOGGER": logging.getLogger("test_climate_generic"),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(CLIMATE_SOURCE), "exec"), ns)
    return ns["AqaraGenericClimate"]


AqaraGenericClimate = _load_generic_climate()


class AqaraGenericClimateTests(unittest.TestCase):
    def _make(self, model="lumi.airrtc.tcpecn02"):
        gw = _DummyGateway()
        dev = {"model": model, "did": "lumi.test"}
        return gw, AqaraGenericClimate(gw, dev, "climate")

    def test_s2_hw49_heating_packet(self):
        """Real M2 packet from S2 hw=49 (mode=2, 0x12301E57, 21C -> 30C)."""
        gw, ent = self._make("lumi.airrtc.tcpecn02")
        ent.update({
            "climate": 305143383,  # 0x12301E57
            "mode": 2,
            "target_temperature": 30,
            "fan_mode": 3,
            "current_temperature": 21,
            "power": 1,
        })
        self.assertEqual(ent.hvac_mode, _HVACMode.HEAT)
        self.assertEqual(ent.native_current_temperature, 21)
        self.assertEqual(ent.native_target_temperature, 30)
        self.assertEqual(ent.fan_mode, "auto")
        self.assertEqual(ent.hvac_action, _HVACAction.HEATING)
        self.assertEqual(ent._attr_min_temp, 17)
        self.assertEqual(ent._attr_max_temp, 30)

        # Turning off and back on preserves hw=49 nibble (0x02 / 0x12)
        ent.set_hvac_mode(_HVACMode.OFF)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x02301E57)
        ent.set_hvac_mode(_HVACMode.HEAT)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x12301E57)

    def test_s2_hw52_heating_packet(self):
        """Real M2 packet from S2 hw=52 (mode=0, 0x10301E53, 20C -> 30C)."""
        gw, ent = self._make("lumi.airrtc.tcpecn02")
        ent.update({
            "climate": 271588947,  # 0x10301E53
            "mode": 0,
            "target_temperature": 30,
            "fan_mode": 3,
            "current_temperature": 20,
            "power": 1,
        })
        self.assertEqual(ent.hvac_mode, _HVACMode.HEAT)
        self.assertEqual(ent.native_current_temperature, 20)
        self.assertEqual(ent.native_target_temperature, 30)
        self.assertEqual(ent.fan_mode, "auto")
        self.assertEqual(ent.hvac_action, _HVACAction.HEATING)

        ent.set_hvac_mode(_HVACMode.OFF)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x01301E53)
        ent.set_hvac_mode(_HVACMode.HEAT)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x10301E53)

    def test_s2_hw49_off_packet_keeps_target_temp(self):
        """Real M2 packet from S2 hw=49 when powered off (0x02301144)."""
        gw, ent = self._make("lumi.airrtc.tcpecn02")
        ent.update({
            "climate": 36704580,  # 0x02301144
            "mode": 2,
            "target_temperature": 17,
            "fan_mode": 3,
            "current_temperature": 17,
            "power": 0,
        })
        self.assertEqual(ent.hvac_mode, _HVACMode.OFF)
        self.assertEqual(ent.hvac_action, _HVACAction.OFF)
        self.assertEqual(ent.native_current_temperature, 17)
        self.assertEqual(ent.native_target_temperature, 17)

        ent.set_hvac_mode(_HVACMode.HEAT)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x12301144)

    def test_s2_ac_state_only_int_and_mode_15(self):
        """Decoding ac_state-only int updates and mode=15 off without crashing."""
        _, ent = self._make("lumi.airrtc.tcpecn02")
        ent.update({"climate": 271588947})  # 0x10301E53
        self.assertEqual(ent.hvac_mode, _HVACMode.HEAT)
        self.assertEqual(ent.native_target_temperature, 30)
        self.assertEqual(ent.fan_mode, "auto")

        # mode=15 and target_temperature=255 sentinel should not raise or show 255C
        ent.update({"power": 0, "mode": 15, "target_temperature": 255})
        self.assertEqual(ent.hvac_mode, _HVACMode.OFF)
        self.assertEqual(ent.native_target_temperature, 30)

    def test_aqara_airrtc_centidegrees_preserved(self):
        """aqara.airrtc.acn02 still divides centidegrees by 100."""
        _, ent = self._make("aqara.airrtc.acn02")
        ent.update({
            "power": 1,
            "mode": 1,
            "current_temperature": 2450,
            "target_temperature": 2200,
            "fan_mode": 0,
        })
        self.assertEqual(ent.hvac_mode, _HVACMode.COOL)
        self.assertEqual(ent.native_current_temperature, 24.5)
        self.assertEqual(ent.native_target_temperature, 22.0)
        self.assertEqual(ent.fan_mode, "low")
        self.assertEqual(ent.hvac_action, _HVACAction.COOLING)

    def test_set_temperature_and_hvac_mode_together(self):
        gw, ent = self._make("lumi.airrtc.tcpecn02")
        ent.update({"climate": 0x12301E57, "power": 1, "mode": 2})
        ent.set_temperature(temperature=26, hvac_mode=_HVACMode.HEAT)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x12301A57)

    def test_supported_features_include_turn_on_off(self):
        _, ent = self._make("lumi.airrtc.tcpecn02")
        self.assertTrue(ent.supported_features & _ClimateEntityFeature.TURN_ON)
        self.assertTrue(ent.supported_features & _ClimateEntityFeature.TURN_OFF)

    def test_restore_state_and_immediate_control_after_restart(self):
        """Restores ac_state/hw49 nibble and native temps via RestoreClimate."""
        gw, ent = self._make("lumi.airrtc.tcpecn02")
        ent._last_state = SimpleNamespace(
            state=_HVACMode.HEAT,
            attributes={
                "ac_state": 0x12301E57,
                "current_temperature": 70,  # e.g. display value converted to °F
                "temperature": 86,
                "fan_mode": "auto",
            },
        )
        ent._last_climate_data = SimpleNamespace(
            native_current_temperature=21.0,
            native_target_temperature=30.0,
        )
        asyncio.run(ent.async_added_to_hass())
        self.assertTrue(ent.restore_added)
        self.assertTrue(ent.added)
        self.assertEqual(ent.hvac_mode, _HVACMode.HEAT)
        self.assertEqual(ent.native_current_temperature, 21.0)
        self.assertEqual(ent.native_target_temperature, 30.0)
        self.assertEqual(ent.extra_state_attributes["ac_state"], 0x12301E57)

        ent.set_hvac_mode(_HVACMode.OFF)
        self.assertEqual(gw.sent[-1][1]["climate"], 0x02301E57)
        self.assertEqual(ent.hvac_mode, _HVACMode.OFF)

        asyncio.run(ent.async_will_remove_from_hass())
        self.assertTrue(ent.restore_removed)
        self.assertTrue(ent.removed)

    def test_restore_does_not_misread_fahrenheit_attributes_without_climate_data(self):
        """Without RestoreClimate data, never copy converted display attrs as °C."""
        _, ent = self._make("lumi.airrtc.tcpecn02")
        ent._last_state = SimpleNamespace(
            state=_HVACMode.HEAT,
            attributes={
                "ac_state": 0x12301E57,  # byte 2 = 30 °C
                "current_temperature": 70,
                "temperature": 86,
                "fan_mode": "auto",
            },
        )
        ent._last_climate_data = None
        asyncio.run(ent.async_added_to_hass())
        self.assertIsNone(ent.native_current_temperature)
        self.assertEqual(ent.native_target_temperature, 30)

    def test_cold_start_commands_not_silently_dropped(self):
        """Even without any prior report or restored state, commands still send."""
        gw, ent = self._make("lumi.airrtc.tcpecn02")
        ent.set_hvac_mode(_HVACMode.HEAT)
        self.assertEqual(len(gw.sent), 1)
        self.assertEqual(ent.hvac_mode, _HVACMode.HEAT)
        ent.set_temperature(temperature=30)
        self.assertEqual(gw.sent[-1][1]["climate"] & 0x00FF00, 30 << 8)
        self.assertEqual(ent.native_target_temperature, 30)


if __name__ == "__main__":
    unittest.main()
