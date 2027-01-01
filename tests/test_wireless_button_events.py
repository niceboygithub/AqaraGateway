"""Regression tests for wireless wall button native HA event entities."""

import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
UTILS_SOURCE = ROOT / "custom_components/aqara_gateway/core/utils.py"
EVENT_SOURCE = ROOT / "custom_components/aqara_gateway/event.py"


class _ButtonEventType:
    PRESS_END = "press_end"
    MULTI_PRESS = "multi_press"
    LONG_PRESS_START = "long_press_start"
    LONG_PRESS_END = "long_press_end"


class _EventDeviceClass:
    BUTTON = "button"


class _DummyBase:
    def __init__(self, gateway, device, attr):
        self.gateway = gateway
        self.device = device
        self._attr = attr
        self._unique_id = f"{device['mac']}_{attr}".replace(" ", "_").replace(":", "").lower()
        self.triggered = []
        self.written = 0

    def _trigger_event(self, event_type, event_data):
        self.triggered.append((event_type, dict(event_data)))

    def async_write_ha_state(self):
        self.written += 1


def _load_button_event():
    module = ast.parse(EVENT_SOURCE.read_text(encoding="utf-8"))
    nodes = [
        node
        for node in module.body
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name)
                and t.id in ("BUTTON_EVENT_TYPES", "BUTTON_EVENTS", "SLIDER_BUTTON_EVENTS")
                for t in node.targets
            )
        )
        or (isinstance(node, ast.ClassDef) and node.name == "GatewayButtonEvent")
    ]
    ns = {
        "ButtonEventType": _ButtonEventType,
        "EventDeviceClass": _EventDeviceClass,
        "EventEntity": type("EventEntity", (), {}),
        "GatewayGenericDevice": _DummyBase,
        "Gateway": object,
        "callback": lambda fn: fn,
        "ATTR_PRESS_COUNT": "press_count",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(EVENT_SOURCE), "exec"), ns)
    return ns["GatewayButtonEvent"]


GatewayButtonEvent = _load_button_event()


class WirelessButtonEventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        module = ast.parse(UTILS_SOURCE.read_text(encoding="utf-8"))
        cls.tables = {}
        for name in ("DEVICES", "DEVICES_AIOT"):
            node = next(
                n
                for n in module.body
                if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
            )
            cls.tables[name] = ast.literal_eval(node.value)

    def test_single_wall_button_t1_exposes_event_and_keeps_binary_sensor(self):
        dev = next(d for d in self.tables["DEVICES"] if "lumi.remote.b186acn03" in d)
        params = dev["params"]
        self.assertIn(["13.1.85", None, "button", "event"], params)
        self.assertIn([None, None, "switch", "binary_sensor"], params)

    def test_double_wall_button_t1_exposes_unique_event_entities(self):
        dev = next(d for d in self.tables["DEVICES_AIOT"] if "lumi.remote.b286acn03" in d)
        params = dev["params"]
        event_attrs = [p[2] for p in params if p[3] == "event"]
        self.assertEqual(event_attrs, ["button_1", "button_2", "button_both"])
        # Ensure 13.7.85 does not create a duplicate button_both event entity
        self.assertEqual(len(event_attrs), len(set(event_attrs)))
        self.assertIn(["13.7.85", None, "button_both", None], params)
        self.assertIn([None, None, "switch", "binary_sensor"], params)

    def test_button_event_entity_fires_single_double_hold(self):
        ent = GatewayButtonEvent(object(), {"mac": "0x0011223344556677"}, "button_1")
        self.assertEqual(ent.entity_id, "event.0x0011223344556677_button_1")
        ent.update({"button_1": 1})
        ent.update({"button_1": 2})
        ent.update({"button_1": 16})
        ent.update({"button_2": 1})  # unrelated button ignored
        self.assertEqual(
            ent.triggered,
            [
                ("press_end", {"button": "button_1", "raw_value": 1}),
                ("multi_press", {"button": "button_1", "raw_value": 2, "press_count": 2}),
                ("long_press_start", {"button": "button_1", "raw_value": 16}),
            ],
        )


if __name__ == "__main__":
    unittest.main()
