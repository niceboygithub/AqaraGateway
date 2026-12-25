"""Offline tests of the brightness sent by the real GatewayLight.turn_on."""
import ast
import binascii
import colorsys
import logging
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'custom_components/aqara_gateway/light.py'


def hs_to_rgb(hue, saturation):
    rgb = colorsys.hsv_to_rgb(hue / 360, saturation / 100, 1)
    return tuple(round(value * 255) for value in rgb)


def load_light():
    """Load the light class and its helpers without Home Assistant."""
    module = ast.parse(SOURCE.read_text(encoding='utf-8'))
    body = [node for node in module.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef))]
    namespace = {
        'GatewayGenericDevice': type('GatewayGenericDevice', (), {}),
        'LightEntity': type('LightEntity', (), {}),
        'binascii': binascii,
        'struct': struct,
        '_LOGGER': logging.getLogger('fixture'),
        'color_util': SimpleNamespace(
            color_hs_to_RGB=hs_to_rgb,
            color_temperature_kelvin_to_mired=lambda kelvin: kelvin),
        'CHIP_TEMPERATURE': 'chip_temperature',
        'FW_VER': 'fw_ver',
        'HW_VER': 'hw_ver',
        'LQI': 'lqi',
        'ATTR_BRIGHTNESS': 'brightness',
        'ATTR_COLOR_TEMP_KELVIN': 'color_temp_kelvin',
        'ATTR_HS_COLOR': 'hs_color',
        'ATTR_RGB_COLOR': 'rgb_color',
        'ATTR_XY_COLOR': 'xy_color',
    }
    exec(compile(ast.Module(body=body, type_ignores=[]), str(SOURCE), 'exec'),
         namespace)
    return namespace['GatewayLight']


class LightBrightnessTests(unittest.TestCase):

    def setUp(self):
        self.sent = []
        light_class = load_light()
        self.light = light = light_class.__new__(light_class)
        light.device = {'type': 'zigbee', 'model': 'lumi.light.fixture'}
        light.gateway = SimpleNamespace(
            send=lambda device, payload: self.sent.append(payload) or True)
        light.schedule_update_ha_state = lambda: None
        light._attr = 'light'
        light._brightness_key = 'brightness'
        light._color_temp_key = 'color_temp'
        light._sub_cct = light._lumi_xy = False
        light._attr_brightness = None
        light._attr_hs_color = None
        light._attr_color_temp_kelvin = 4000

    def test_state_keeps_home_assistant_scale(self):
        for brightness, percent in ((255, 100), (128, 50), (2, 1), (1, 1), (0, 0)):
            with self.subTest(brightness=brightness):
                self.light.turn_on(brightness=brightness)
                self.assertEqual(self.light._attr_brightness, brightness)
                self.assertEqual(self.sent[-1], {'brightness': percent})

    def test_every_level_survives_a_report_and_turn_on(self):
        for percent in range(101):
            with self.subTest(percent=percent):
                self.light.update({'brightness': percent})
                self.light.turn_on(brightness=self.light._attr_brightness)
                self.assertEqual(self.sent[-1], {'brightness': percent})

    def test_color_payload_uses_percent(self):
        self.light.turn_on(brightness=255, hs_color=(0, 100))
        self.assertEqual(self.sent[-1]['hs_color'], 0x64FF0000)
        self.assertEqual(self.light._attr_brightness, 255)

        self.light.turn_on(hs_color=(240, 100))
        self.assertEqual(self.sent[-1], {'hs_color': 0x640000FF})


if __name__ == '__main__':
    unittest.main()
