"""Offline tests of gateway-scoped device registry access."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class GatewayRegistryTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "custom_components/aqara_gateway/core/gateway.py"
        cls = next(n for n in ast.parse(path.read_text()).body
                   if isinstance(n, ast.ClassDef) and n.name == "Gateway")
        cls.body = [n for n in cls.body if getattr(n, "name", "") in
                    ("registry_device", "gateway_link", "remove_device")]
        self.registry = Mock()
        ns = dict(DOMAIN="aqara_gateway", dr=SimpleNamespace(async_get=lambda _: self.registry))
        exec(compile(ast.Module(body=[cls], type_ignores=[]), str(path), "exec"), ns)
        self.gateway = ns["Gateway"]()
        self.gateway.device = {"mac": "parent", "device_name": "Hub"}
        self.gateway.hass = object()
        self.gateway._config_entry = SimpleNamespace(entry_id="entry-a")

    def test_child_first(self):
        lookup = self.registry.async_get_device_by_identifier
        lookup.return_value = None
        self.registry.async_get_or_create.return_value.id = "hub-id"
        self.assertEqual(self.gateway.gateway_link(), {"via_device_id": "hub-id"})
        lookup.assert_called_once_with(("aqara_gateway", "parent"), config_entry_id="entry-a")
        self.registry.async_get_or_create.assert_called_once_with(
            config_entry_id="entry-a", identifiers={("aqara_gateway", "parent")}, name="Hub"
        )

    def test_remove_is_scoped(self):
        lookup = self.registry.async_get_device_by_identifier
        lookup.return_value = None
        self.gateway.remove_device("lumi.123")
        lookup.assert_called_once_with(("aqara_gateway", "0x123"), config_entry_id="entry-a")
        self.registry.async_get_device.assert_not_called()
        self.registry.async_remove_device.assert_not_called()
        lookup.return_value = SimpleNamespace(id="child")
        self.gateway.remove_device("lumi.123")
        self.registry.async_remove_device.assert_called_once_with("child")

    def test_legacy_registry(self):
        del self.registry.async_get_device_by_identifier
        self.assertEqual(self.gateway.gateway_link(), {"via_device": ("aqara_gateway", "parent")})
        self.gateway.registry_device("child")
        self.registry.async_get_device.assert_called_once_with(identifiers={("aqara_gateway", "child")})
