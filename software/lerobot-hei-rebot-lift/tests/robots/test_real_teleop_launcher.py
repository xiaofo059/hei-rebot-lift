"""Exercise the launcher with fake terminals, SSH and interpreters; no robot access."""

import json
import os
import socket
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, MagicMock


LAUNCHER = Path(__file__).resolve().parents[4] / "start_real_teleop.sh"


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.log = root / "calls.jsonl"
        commands = root / "bin"
        commands.mkdir()
        base = root / "conda with spaces"
        profile = base / "etc/profile.d/conda.sh"
        profile.parent.mkdir(parents=True)
        profile.write_text('conda() { export PATH="$FAKE_CONDA/envs/hei-rebot-vr/bin:$PATH"; }\n')
        fake = '''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ['CALL_LOG'], 'a') as log:
    log.write(json.dumps([name, args]) + '\\n')
if name == 'conda':
    print(os.environ['FAKE_CONDA'])
if name == 'ssh' and os.environ.get('FAIL_AT') == 'ssh':
    sys.exit(1)
if name == 'python' and '-c' in args and args[-1] == 'laptop' and os.environ.get('FAIL_AT') == 'occupied':
    sys.exit(1)
if name == 'python' and any(arg.endswith('pico_usb.py') for arg in args):
    if 'check' in args:
        print('FAKE_USB_PICO')
    if 'wait' in args and os.environ.get('FAIL_AT') == 'usb-ready':
        sys.exit(1)
if name == 'python' and args and args[0] == '-':
    sys.stdin.read()
    if '6555' in args and os.environ.get('FAIL_AT') == 'host':
        sys.exit(1)
'''
        for name in ('conda', 'ssh', 'gnome-terminal'):
            target = commands / name
            target.write_text(fake)
            target.chmod(0o755)
        for env in ('lerobot5', 'hei-rebot-vr'):
            target = base / 'envs' / env / 'bin/python'
            target.parent.mkdir(parents=True)
            target.write_text(fake)
            target.chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{commands}:/usr/bin:/bin',
                    'CONDA_EXE': str(commands / 'conda'), 'FAKE_CONDA': str(base),
                    'CALL_LOG': str(self.log), 'DISPLAY': ':99', 'XDG_RUNTIME_DIR': str(root)}
        for key in list(self.env):
            if key.startswith('HEI_'):
                del self.env[key]

    def run_launcher(self, *args, failure=None):
        env = {**self.env, 'FAIL_AT': failure or ''}
        return subprocess.run(['bash', str(LAUNCHER), *args], env=env,
                              input='', capture_output=True, text=True, timeout=15)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def terminals(self):
        return [args[-1] for name, args in self.calls() if name == 'gnome-terminal']

    def test_dry_run_never_calls_ssh_or_terminal(self):
        result = self.run_launcher('--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIn('192.168.50.2', result.stdout)
        self.assertIn('--no-viewer', result.stdout)

    def test_ik_component_disables_viewer_by_default(self):
        result = self.run_launcher('--component', 'ik')
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = [args for name, args in self.calls() if name == 'python' and
                    'hei_robot_vr_mujoco_real.py' in args]
        self.assertEqual(len(commands), 1)
        self.assertIn('--no-viewer', commands[0])

    def test_viewer_flag_is_forwarded_to_windows(self):
        result = self.run_launcher('--viewer')
        self.assertEqual(result.returncode, 0, result.stderr)
        terminals = [args for name, args in self.calls() if name == 'gnome-terminal']
        self.assertEqual(len(terminals), 4)
        self.assertTrue(all('--viewer' in args for args in terminals))

    def test_check_does_not_launch_services(self):
        result = self.run_launcher('--check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.terminals(), [])
        ssh_calls = [args for name, args in self.calls() if name == 'ssh']
        self.assertEqual(len(ssh_calls), 1)
        self.assertNotIn('exec python -u -m', ssh_calls[0][-1])

    def test_start_order_and_robot_address(self):
        result = self.run_launcher('--robot-ip', '192.168.0.142')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.terminals(), ['host', 'telegrip', 'client', 'ik'])
        for name, args in self.calls():
            if name == 'gnome-terminal':
                self.assertIn('192.168.0.142', args)
                self.assertNotIn('record.py', args)

    def test_usb_dry_run_is_offline(self):
        result = self.run_launcher('--usb', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIn('localhost:8443', result.stdout)

    def test_usb_check_never_creates_mappings_or_services(self):
        result = self.run_launcher('--usb', '--check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.terminals(), [])
        calls = [args for name, args in self.calls() if any(a.endswith('pico_usb.py') for a in args)]
        self.assertEqual(len(calls), 1)
        self.assertIn('check', calls[0])

    def test_usb_starts_headset_before_host(self):
        result = self.run_launcher('--usb', '--robot-ip', '192.168.50.2')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.terminals(), ['telegrip', 'host', 'client', 'ik'])
        for name, args in self.calls():
            if name == 'gnome-terminal':
                self.assertIn('--usb', args)
                self.assertIn('FAKE_USB_PICO', args)
                self.assertIn('192.168.50.2', args)
                self.assertNotIn('record.py', args)

    def test_usb_vr_only_never_contacts_robot(self):
        result = self.run_launcher('--usb', '--vr-only')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.terminals(), ['telegrip'])
        self.assertFalse(any(name == 'ssh' for name, _ in self.calls()))

    def test_usb_missing_frames_prevents_host(self):
        result = self.run_launcher('--usb', failure='usb-ready')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.terminals(), ['telegrip'])

    def test_finished_terminal_is_not_a_live_telegrip_process(self):
        code = LAUNCHER.read_text().split("CHECK_CODE=$(cat <<'PY'\n", 1)[1].split("\nPY\n)", 1)[0]
        proc = Path(self.directory.name) / 'proc'
        process = proc / '987654321'
        process.mkdir(parents=True)
        cmdline = process / 'cmdline'
        cmdline.write_bytes(b'bash\0start_real_teleop.sh\0--component\0telegrip\0')
        real_path = type(proc)
        def fake_path(value):
            return proc if value == '/proc' else real_path(value)
        with patch('pathlib.Path', side_effect=fake_path), patch('sys.argv', ['check', 'laptop']):
            with patch('socket.socket', return_value=MagicMock()):
                exec(code, {})  # Finished component window must not block a restart.
                cmdline.write_bytes(b'python\0-m\0telegrip\0')
                with self.assertRaises(SystemExit):
                    exec(code, {})  # The actual Telegrip process must still be rejected.

    def test_usb_occupied_port_starts_nothing(self):
        result = self.run_launcher('--usb', failure='occupied')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.terminals(), [])

    def test_port_check_rejects_listener_but_allows_time_wait(self):
        code = LAUNCHER.read_text().split("CHECK_CODE=$(cat <<'PY'\n", 1)[1].split("\nPY\n)", 1)[0]
        loop = code[code.index('for port in ports:'):code.index('\nnames =')]
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            port = listener.getsockname()[1]
            namespace = {'socket': socket, 'ports': [port]}
            with self.assertRaises(SystemExit):
                exec(loop, namespace)
            with socket.create_connection(('127.0.0.1', port)) as client:
                peer, _ = listener.accept()
                peer.close()  # Server actively closes, leaving its port in TIME_WAIT.
                self.assertEqual(client.recv(1), b'')
        exec(loop, namespace)

    def test_usb_host_failure_prevents_control(self):
        result = self.run_launcher('--usb', failure='host')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.terminals(), ['telegrip', 'host'])

    def test_ssh_failure_starts_nothing(self):
        result = self.run_launcher(failure='ssh')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.terminals(), [])

    def test_host_timeout_prevents_client_and_motion_bridge(self):
        result = self.run_launcher(failure='host')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.terminals(), ['host'])

    def test_invalid_address_rejected_before_commands(self):
        result = self.run_launcher('--robot-ip', '-oProxyCommand=bad')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
