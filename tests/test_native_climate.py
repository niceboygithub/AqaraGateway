"""Exercise the VRF and towel warmer update paths without hardware."""
import ast
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


def methods(name):
    path = Path(__file__).resolve().parents[1] / "custom_components/aqara_gateway/climate.py"
    cls = next(n for n in ast.parse(path.read_text()).body
               if isinstance(n, ast.ClassDef) and n.name == name)
    body = [n for n in cls.body if getattr(n, "name", "") in ("update", "async_set_temperature")]
    ns = dict(Any=object, ATTR_TEMPERATURE="temperature", _LOGGER=logging.getLogger(name))
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), ns)
    return ns


class NativeTemperatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_vrf(self):
        api = methods("AqaraVRFClimate")
        zone = SimpleNamespace(index=2, hass=None, gateway=Mock(), device={})
        api["update"](zone, {"current_temperature_2": 2150, "target_temperature_2": 23})
        self.assertEqual(zone._attr_native_current_temperature, 21.5)
        self.assertEqual(zone._attr_native_target_temperature, 23)
        await api["async_set_temperature"](zone, temperature=22.5)
        zone.gateway.send.assert_called_once_with({}, {"target_temperature_2": 2250})
        self.assertEqual(zone._attr_native_target_temperature, 22.5)

    def test_towel_warmer(self):
        warmer = SimpleNamespace(schedule_update_ha_state=Mock())
        methods("AqaraTowelWarmer")["update"](
            warmer, {"current_temperature": 47, "target_temperature": 55}
        )
        self.assertEqual(warmer._attr_native_current_temperature, 47)
        self.assertEqual(warmer._attr_native_target_temperature, 55)
