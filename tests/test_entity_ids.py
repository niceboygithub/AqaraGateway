"""Check the object ID independently of Home Assistant's platform registry."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest


class EntityIdTests(unittest.TestCase):
    def test_platform_assigns_domain(self):
        source = Path(__file__).resolve().parents[1] / "custom_components/aqara_gateway/__init__.py"
        node = next(n for n in ast.parse(source.read_text()).body
                    if isinstance(n, ast.ClassDef) and n.name == "GatewayGenericDevice")
        ns = dict(Entity=object, Gateway=object, DOMAIN="aqara_gateway")
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
        device = {"mac": "AA:BB", "device_name": "Wall", "domain": "switch"}
        entity = ns["GatewayGenericDevice"](SimpleNamespace(), device, "Button 1")
        self.assertNotIn("entity_id", vars(entity))
        self.assertEqual(entity.unique_id, "aabb_button_1")
        self.assertEqual(entity.suggested_object_id, "aabb_button_1")
