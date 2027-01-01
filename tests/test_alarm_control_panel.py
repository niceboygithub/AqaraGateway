"""Unit tests for AqaraGatewayAlarm (alarm_control_panel)."""

import ast
import asyncio
from datetime import timedelta
import logging
from pathlib import Path
import re
from types import MappingProxyType, SimpleNamespace
from typing import Optional
import unittest


ROOT = Path(__file__).resolve().parents[1]
ALARM_SOURCE = ROOT / "custom_components/aqara_gateway/alarm_control_panel.py"
UTILS_SOURCE = ROOT / "custom_components/aqara_gateway/core/utils.py"


class _AlarmState:
    ARMED_HOME = "armed_home"
    ARMED_AWAY = "armed_away"
    ARMED_NIGHT = "armed_night"
    DISARMED = "disarmed"
    TRIGGERED = "triggered"


class _AlarmFeature:
    ARM_HOME = 1
    ARM_AWAY = 2
    ARM_NIGHT = 4


class _DummyBase:
    def __init__(self, gateway, device, attr):
        self.gateway = gateway
        self.device = device
        self._attr = attr
        self._unique_id = f"{device['mac']}_{attr}".replace(":", "").lower()
        self.written = 0

    @property
    def available(self):
        return self.device.get("online", True)

    def async_write_ha_state(self):
        self.written += 1


class _FakeShell:
    instances = []

    def __init__(self, host, password=""):
        self.host = host
        self.password = password
        self.logged_in = False
        self.closed = False
        self.props = {}
        self.set_calls = []
        self.cli_calls = []
        self.fail_on_login = False
        _FakeShell.instances.append(self)

    def login(self):
        if self.fail_on_login:
            raise OSError("telnet refused")
        self.logged_in = True

    def get_prop(self, key):
        return self.props.get(key, "")

    def set_prop(self, key, val):
        self.set_calls.append((key, val))
        self.props[key] = val

    def run_basis_cli(self, cmd):
        self.cli_calls.append(cmd)

    def close(self):
        self.closed = True


def _load_utils():
    module = ast.parse(UTILS_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        node
        for node in module.body
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name)
                and t.id in ("DEVICES", "DEVICES_AIOT", "DEVICES_MIOT")
                for t in node.targets
            )
        )
        or (isinstance(node, ast.ClassDef) and node.name == "Utils")
    ]
    ns = {
        "re": re,
        "Optional": Optional,
        "HomeAssistant": object,
        "DeviceRegistry": object,
        "NO_ALARM_MODE_MODELS": ["lumi.camera.gwagl02"],
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(UTILS_SOURCE), "exec"), ns)
    return ns["Utils"]


def _load_alarm_class(utils_cls):
    module = ast.parse(ALARM_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        node
        for node in module.body
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name)
                and t.id in ("ALARM_STATES", "SCAN_INTERVAL")
                for t in node.targets
            )
        )
        or (isinstance(node, ast.ClassDef) and node.name == "AqaraGatewayAlarm")
    ]
    ns = {
        "asyncio": asyncio,
        "timedelta": timedelta,
        "_LOGGER": logging.getLogger("test_alarm"),
        "AlarmControlPanelEntity": type("AlarmControlPanelEntity", (), {}),
        "AlarmControlPanelEntityFeature": _AlarmFeature,
        "AlarmControlPanelState": _AlarmState,
        "CONF_PASSWORD": "password",
        "GatewayGenericDevice": _DummyBase,
        "Gateway": object,
        "Utils": utils_cls,
        "TelnetShell": _FakeShell,
        "TelnetShellE1": _FakeShell,
        "TelnetShellG2H": _FakeShell,
        "TelnetShellG3": _FakeShell,
        "TelnetShellM2POE": _FakeShell,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ALARM_SOURCE), "exec"), ns)
    return ns["AqaraGatewayAlarm"]


Utils = _load_utils()
AqaraGatewayAlarm = _load_alarm_class(Utils)


class AqaraGatewayAlarmTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _FakeShell.instances.clear()

    def _make(self, props=None, fail=False, options=None):
        gw = SimpleNamespace(
            host="192.0.2.10",
            options=MappingProxyType({"password": ""}) if options is None else options,
        )
        dev = {"model": "lumi.gateway.iragl8", "mac": "00:11:22:33:44:55", "did": "lumi.0"}
        ent = AqaraGatewayAlarm(gw, dev, "alarm")

        async def executor(fn, *args):
            return fn(*args)

        ent.hass = SimpleNamespace(async_add_executor_job=executor)

        orig_create = ent._create_shell

        def create_configured():
            sh = orig_create()
            sh.props = dict(props or {})
            sh.fail_on_login = fail
            return sh

        ent._create_shell = create_configured
        return ent

    def test_gateway_catalog_includes_alarm_control_panel(self):
        desc = Utils.get_device("lumi.gateway.iragl8", "aiot")
        self.assertIsNotNone(desc)
        self.assertIn([None, None, "alarm", "alarm_control_panel"], desc["params"])
        self.assertTrue(Utils.gateway_alarm_mode_supported("lumi.gateway.iragl8"))

    def test_init_does_not_open_telnet(self):
        ent = self._make()
        self.assertEqual(len(_FakeShell.instances), 0)
        self.assertEqual(ent.entity_id, "alarm_control_panel.001122334455_alarm")

    async def test_password_retained_from_mapping_proxy_options(self):
        ent = self._make(options=MappingProxyType({"password": "fixture"}))
        self.assertEqual(ent._password, "fixture")
        await ent.async_update()
        self.assertEqual(_FakeShell.instances[-1].password, "fixture")

    async def test_poll_states_and_close_shell(self):
        cases = [
            ({"persist.app.arming_guard": "true", "persist.app.arming_state": "0", "persist.app.arming_alarm": "false"}, _AlarmState.ARMED_HOME),
            ({"persist.app.arming_guard": "true", "persist.app.arming_state": "1", "persist.app.arming_alarm": "false"}, _AlarmState.ARMED_AWAY),
            ({"persist.app.arming_guard": "true", "persist.app.arming_state": "2", "persist.app.arming_alarm": "false"}, _AlarmState.ARMED_NIGHT),
            ({"persist.app.arming_guard": "false", "persist.app.arming_state": "0", "persist.app.arming_alarm": "false"}, _AlarmState.DISARMED),
            ({"persist.app.arming_guard": "true", "persist.app.arming_state": "0", "persist.app.arming_alarm": "true"}, _AlarmState.TRIGGERED),
        ]
        for props, expected in cases:
            with self.subTest(expected=expected):
                ent = self._make(props=props)
                await ent.async_update()
                self.assertEqual(ent._attr_alarm_state, expected)
                self.assertTrue(ent.available)
                self.assertTrue(_FakeShell.instances[-1].closed)

    async def test_poll_failure_marks_unavailable_and_recovers(self):
        ent = self._make(fail=True)
        await ent.async_update()
        self.assertFalse(ent.available)
        self.assertTrue(_FakeShell.instances[-1].closed)

    async def test_arm_and_disarm_commands(self):
        ent = self._make()
        await ent.async_alarm_arm_home()
        sh = _FakeShell.instances[-1]
        self.assertEqual(ent._attr_alarm_state, _AlarmState.ARMED_HOME)
        self.assertEqual(sh.set_calls, [("persist.app.arming_state", "0"), ("persist.app.arming_guard", "true")])
        self.assertEqual(sh.cli_calls, ["-arm -g"])
        self.assertTrue(sh.closed)

        await ent.async_alarm_disarm()
        sh = _FakeShell.instances[-1]
        self.assertEqual(ent._attr_alarm_state, _AlarmState.DISARMED)
        self.assertEqual(sh.set_calls, [("persist.app.arming_guard", "false")])
        self.assertEqual(sh.cli_calls, ["-arm -u"])
        self.assertTrue(sh.closed)


if __name__ == "__main__":
    unittest.main()
