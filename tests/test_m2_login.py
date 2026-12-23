"""Run the actual M2 login against a synthetic hub console; no HA or devices."""
import ast
from pathlib import Path
import unittest
SOURCE = Path(__file__).resolve().parents[1] / 'custom_components/aqara_gateway/core/shell.py'

class Console:
    """Just enough of Telnet to stand in for the hub's login and shell."""

    def __init__(self, password='', asks_password=True):
        self.hub_password = password
        self.asks_password = asks_password
        self.state = 'login'
        self.output = b'login: '
        self.lines = []

    def write(self, data):
        if not data.endswith((b'\n', b'\r')):
            return
        line = data.strip(b'\r\n').decode()
        if self.state == 'login' and line:
            if self.asks_password:
                self.state = 'password'
                self.output += b'Password: '
            else:
                self.state = 'shell'
                self.output += b'\r\n/ # '
        elif self.state == 'password':
            if line == self.hub_password:
                self.state = 'shell'
                self.output += b'\r\n/ # '
            else:
                self.state = 'login'
                self.output += b'\r\nLogin incorrect\r\nlogin: '
        elif self.state == 'shell':
            self.lines.append(line)
            self.output += b'\r\n/ # '

    def expect(self, patterns, timeout=None):
        found = [(self.output.find(p) + len(p), i) for i, p in enumerate(patterns) if p in self.output]
        if not found:
            return (-1, None, self.read_until(b'\0'))
        end, index = min(found)
        data, self.output = self.output[:end], self.output[end:]
        return (index, True, data)

    def read_until(self, expected, timeout=None):
        end = self.output.find(expected)
        end = len(self.output) if end < 0 else end + len(expected)
        data, self.output = self.output[:end], self.output[end:]
        return data

class M2LoginTests(unittest.TestCase):

    def login(self, password, console):
        module = ast.parse(SOURCE.read_text(encoding='utf-8'))
        cls = next((n for n in module.body if isinstance(n, ast.ClassDef) and n.name == 'TelnetShellM2POE'))

        class Shell(Console):

            def run_command(self, command):
                self.write(command.encode() + b'\n')
                return self.read_until(b'\r\n/ # ').decode()
        ns = dict(TelnetShell=Shell)
        exec(compile(ast.Module(body=[cls], type_ignores=[]), str(SOURCE), 'exec'), ns)
        shell = ns['TelnetShellM2POE'].__new__(ns['TelnetShellM2POE'])
        Console.__init__(shell, **console)
        shell._password = password
        shell.login()
        return shell

    def assert_logged_in(self, shell):
        self.assertEqual(shell.state, 'shell')
        self.assertEqual([line for line in shell.lines if line], ['stty -echo'])

    def test_empty_password_answers_the_prompt(self):
        self.assert_logged_in(self.login('', {'password': ''}))

    def test_password_is_sent_at_the_prompt(self):
        self.assert_logged_in(self.login('secret', {'password': 'secret'}))

    def test_empty_password_without_a_prompt(self):
        shell = self.login('', {'asks_password': False})
        self.assert_logged_in(shell)
        self.assertEqual(shell.lines, ['stty -echo'])
