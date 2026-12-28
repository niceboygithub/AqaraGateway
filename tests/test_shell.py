"""Exercise real Telnet file reads with a synthetic terminal; no network I/O."""

import ast
import base64
from pathlib import Path
from typing import Union
import unittest


SOURCE = (
    Path(__file__).resolve().parents[1]
    / "custom_components/aqara_gateway/core/shell.py"
)


class TelnetFileReadTests(unittest.TestCase):
    def shell(self, content, *, echo=False, prompt="/ # "):
        module = ast.parse(SOURCE.read_text(encoding="utf-8"))
        shell_class = next(
            node for node in module.body
            if isinstance(node, ast.ClassDef) and node.name == "TelnetShell"
        )
        namespace = {"Telnet": object, "Union": Union, "base64": base64}
        exec(
            compile(ast.Module(body=[shell_class], type_ignores=[]), str(SOURCE), "exec"),
            namespace,
        )
        shell = object.__new__(namespace["TelnetShell"])
        shell._suffix = prompt
        shell.commands = []
        shell.prompt_timeouts = 0

        def write(data):
            shell.commands.append(data.decode().rstrip("\n"))

        def read_until(match, timeout=None):
            command = shell.commands[-1]
            payload = (
                base64.b64encode(content) + b"\n"
                if "| base64" in command else content
            )
            if "printf '\\n'" in command:
                payload += b"\n"
            # Model a terminal's LF -> CRLF output, including command echo.
            payload = payload.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            response = (
                (command.encode() + b"\r\n" if echo else b"")
                + payload + prompt.encode()
            )
            # The real read_until returns buffered data when its timeout expires.
            # Record that path without making the test wait fifteen seconds.
            if not response.endswith(match):
                shell.prompt_timeouts += 1
            return response

        shell.write = write
        shell.read_until = read_until
        return shell

    def test_json_without_final_newline_completes_before_prompt_timeout(self):
        for prompt in ("# ", "/ # ", "~ # "):
            for echo in (False, True):
                with self.subTest(prompt=prompt, echo=echo):
                    shell = self.shell(b'{"devices":[]}', prompt=prompt, echo=echo)
                    result = shell.read_file("/fixture/device.info")
                    self.assertEqual(shell.prompt_timeouts, 0)
                    self.assertEqual(result, '{"devices":[]}')

    def test_file_with_final_newline_keeps_existing_behavior(self):
        shell = self.shell(b'{"devices":[]}\n', echo=True)
        self.assertEqual(shell.read_file("/fixture/device.info"), '{"devices":[]}')
        self.assertEqual(shell.prompt_timeouts, 0)

    def test_multiline_text_keeps_internal_newlines(self):
        shell = self.shell(b"first\nsecond", echo=True)
        self.assertEqual(shell.read_file("/fixture/text"), "first\nsecond")
        self.assertEqual(shell.prompt_timeouts, 0)

    def test_compact_text_still_removes_newlines(self):
        shell = self.shell(b"first\nsecond", echo=True)
        self.assertEqual(
            shell.read_file("/fixture/text", with_newline=False), "firstsecond"
        )
        self.assertEqual(shell.prompt_timeouts, 0)

    def test_base64_binary_round_trip(self):
        content = b"\x00\xff\x01\r\n# / # \n"
        for echo in (False, True):
            with self.subTest(echo=echo):
                shell = self.shell(content, echo=echo)
                self.assertEqual(
                    shell.read_file("/fixture/binary", as_base64=True), content
                )
                self.assertEqual(shell.prompt_timeouts, 0)

    def test_empty_file_still_raises(self):
        shell = self.shell(b"", echo=True)
        with self.assertRaises(RuntimeError):
            shell.read_file("/fixture/empty")

    def test_unrelated_command_does_not_get_a_file_read_trailer(self):
        shell = self.shell(b"ok\n")
        shell.run_command("echo ok")
        self.assertEqual(shell.commands, ["echo ok"])
        self.assertEqual(shell.prompt_timeouts, 0)


if __name__ == "__main__":
    unittest.main()
