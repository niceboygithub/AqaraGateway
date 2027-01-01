"""Regression tests for Aqara's Home Assistant device registry metadata."""

import ast
from pathlib import Path
from types import SimpleNamespace
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "custom_components/aqara_gateway/__init__.py"


class ZigbeeDeviceInfoTests(unittest.TestCase):
    def test_sw_version(self):
        """Expose Zigbee model versions as strings and preserve an absent version."""
        # Load the integration's entity class for the offline test suite.
        module = ast.parse(SOURCE.read_text(encoding="utf-8"))
        entity_class = next(
            node for node in module.body
            if isinstance(node, ast.ClassDef) and node.name == "GatewayGenericDevice"
        )
        namespace = {"Entity": object, "Gateway": object, "DOMAIN": "aqara_gateway"}
        entity_module = ast.Module(body=[entity_class], type_ignores=[])
        exec(compile(entity_module, str(SOURCE), "exec"), namespace)
        entity_type = namespace["GatewayGenericDevice"]

        gateway = SimpleNamespace(gateway_link=lambda: {"via_device_id": "gateway"})
        device = {"type": "zigbee", "mac": "child", "device_name": "Test switch"}
        for fields, expected in (
            ({"model_ver": 17}, "17"),
            ({"model_ver": 0}, "0"),
            ({"model_ver": "0017"}, "0017"),
            ({"model_ver": None}, None),
            ({}, ""),
        ):
            with self.subTest(fields=fields):
                entity = entity_type(gateway, {**device, **fields}, "switch")
                self.assertEqual(entity.device_info["sw_version"], expected)
                self.assertEqual(entity.device_info["via_device_id"], "gateway")
