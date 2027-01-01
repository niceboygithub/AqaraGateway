"""Regression tests for Aqara Curtain Motor C200 (lumi.curtain.acn018)."""

import ast
from pathlib import Path
import re
from typing import Optional
import unittest


ROOT = Path(__file__).resolve().parents[1]
UTILS_SOURCE = ROOT / "custom_components/aqara_gateway/core/utils.py"
COVER_SOURCE = ROOT / "custom_components/aqara_gateway/cover.py"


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
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(UTILS_SOURCE), "exec"), ns)
    return ns["Utils"]


class _DummyBase:
    def __init__(self, gateway, device, attr):
        self.gateway = gateway
        self.device = device
        self._attr = attr
        self._attrs = {}
        self.updates = 0

    def schedule_update_ha_state(self):
        self.updates += 1


class _DummyGateway:
    def __init__(self):
        self.sent = []

    def send(self, device, data):
        self.sent.append((device, dict(data)))


def _load_generic_cover():
    module = ast.parse(COVER_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        node
        for node in module.body
        if isinstance(node, ast.Assign)
        or (isinstance(node, ast.ClassDef) and node.name == "XiaomiGenericCover")
    ]
    ns = {
        "ATTR_CURRENT_POSITION": "current_position",
        "ATTR_POSITION": "position",
        "ATTR_BATTERY_LEVEL": "battery_level",
        "ATTR_FW_VER": "firmware_version",
        "ATTR_LQI": "lqi",
        "ATTR_CHIP_TEMPERATURE": "chip_temperature",
        "BATTERY": "battery",
        "CHIP_TEMPERATURE": "chip_temperature",
        "FW_VER": "fw_ver",
        "LQI": "lqi",
        "STATE_CLOSING": "closing",
        "STATE_OPENING": "opening",
        "STATE_UNKNOWN": "unknown",
        "RUN_STATES": {0: "closing", 1: "opening", 2: "stop", 3: "hinder_stop"},
        "GatewayGenericDevice": _DummyBase,
        "CoverEntity": type("CoverEntity", (), {}),
        "RestoreEntity": type("RestoreEntity", (), {}),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(COVER_SOURCE), "exec"), ns)
    return ns["XiaomiGenericCover"]


Utils = _load_utils()
XiaomiGenericCover = _load_generic_cover()


class CurtainACN018Tests(unittest.TestCase):
    def test_device_catalog_entry_for_aiot_and_miot(self):
        """lumi.curtain.acn018 is discovered under both aiot and miot clouds."""
        for cloud in ("aiot", "miot", None):
            desc = Utils.get_device("lumi.curtain.acn018", cloud)
            self.assertIsNotNone(desc)
            self.assertEqual(desc["device_manufacturer"], "Aqara")
            self.assertEqual(desc["device_name"], "Aqara Curtain Motor C200")
            self.assertEqual(desc["device_model"], "lumi.curtain.acn018 AM060")
            param_map = {p[0]: (p[2], p[3]) for p in desc["params"]}
            self.assertEqual(param_map["1.1.85"], ("position", None))
            self.assertEqual(param_map["14.2.85"], ("motor", "cover"))
            self.assertEqual(param_map["13.4.85"], ("run_state", None))
            self.assertEqual(param_map["4.3.85"], ("manual_enable", "switch"))
            self.assertEqual(param_map["4.1.85"], ("motor_stroke", None))
            self.assertEqual(param_map["4.2.85"], ("polarity", None))
            self.assertEqual(param_map["0.1.85"], ("working_time", None))

    def test_generic_cover_updates_and_commands(self):
        """XiaomiGenericCover handles C200 status payloads and commands."""
        gw = _DummyGateway()
        dev = {"model": "lumi.curtain.acn018", "did": "lumi.0011223344556677"}
        cover = XiaomiGenericCover(gw, dev, "motor")

        cover.update({
            "position": 87,
            "run_state": 2,
            "motor_stroke": 1,
            "polarity": 0,
            "working_time": 20,
        })
        attrs = cover.extra_state_attributes
        self.assertEqual(cover.current_cover_position, 87)
        self.assertFalse(cover.is_closed)
        self.assertFalse(cover.is_opening)
        self.assertFalse(cover.is_closing)
        self.assertEqual(attrs["motor stroke"], "The stroke has been set")
        self.assertEqual(attrs["polarity"], 0)
        self.assertEqual(attrs["working time"], 20)

        cover.open_cover()
        self.assertEqual(gw.sent[-1][1], {"position": 100})
        cover.close_cover()
        self.assertEqual(gw.sent[-1][1], {"position": 0})
        cover.set_cover_position(position=50)
        self.assertEqual(gw.sent[-1][1], {"position": 50})
        cover.stop_cover()
        self.assertEqual(gw.sent[-1][1], {"motor": 2})


if __name__ == "__main__":
    unittest.main()
