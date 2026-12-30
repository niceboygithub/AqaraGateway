"""Keep platform imports compatible with Core after the constant removals."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1] / "custom_components/aqara_gateway"


class PlatformKeyTests(unittest.TestCase):
    def test_platform_keys(self):
        for platform in ("climate", "cover", "light"):
            tree = ast.parse((ROOT / f"{platform}.py").read_text())
            block = next(n for n in tree.body if isinstance(n, ast.Try)
                         and isinstance(n.body[0], ast.ImportFrom)
                         and n.body[0].module == f"homeassistant.components.{platform}")
            code = compile(ast.Module(body=[block], type_ignores=[]), platform, "exec")
            legacy = {}
            with patch("builtins.__import__", side_effect=ImportError):
                exec(code, legacy)
            expected = {k: v for k, v in legacy.items() if k.startswith("ATTR_")}
            self.assertTrue(expected)
            enums = SimpleNamespace(**{k[5:]: k[5:].lower() for k in expected})
            module = SimpleNamespace(**{a.name: enums for a in block.body[0].names})
            modern = {}
            with patch("builtins.__import__", return_value=module):
                exec(code, modern)
            self.assertEqual(expected, {k: modern[k] for k in expected})

    def test_button_count_key(self):
        tree = ast.parse((ROOT / "event.py").read_text())
        block = next(n for n in tree.body if isinstance(n, ast.If)
                     and "MAJOR_VERSION" in ast.unparse(n.test))
        for minor, key in ((11, "multi_press_count"), (12, "press_count")):
            ns = dict(MAJOR_VERSION=2026, MINOR_VERSION=minor)
            exec(compile(ast.Module(body=[block], type_ignores=[]), "event", "exec"), ns)
            self.assertEqual(ns["ATTR_PRESS_COUNT"], key)
