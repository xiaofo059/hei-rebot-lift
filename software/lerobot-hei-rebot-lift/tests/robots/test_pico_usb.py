"""USB failures and measurements; no headset, SSH or robot required."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('pico_usb', ROOT / 'examples/hei_rebot_lift/debug/pico_usb.py')
usb = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(usb)


class DeviceTests(unittest.TestCase):
    def fake_adb(self, listing, path='usb:1-2'):
        def run(*args):
            if args == ('devices', '-l'):
                return 'List of devices attached\n' + listing
            if args[-1] == 'get-devpath':
                return path
            if args[-1] == 'ro.product.model':
                return 'A8110'
            if args[-1] == 'ro.product.manufacturer':
                return 'Pico'
            raise AssertionError(args)
        return run

    def test_no_device(self):
        with patch.object(usb, 'adb', self.fake_adb('')), self.assertRaises(RuntimeError):
            usb.select_device()

    def test_unauthorized(self):
        with patch.object(usb, 'adb', self.fake_adb('PICO unauthorized usb:1-2')):
            with self.assertRaisesRegex(RuntimeError, 'unauthorized'):
                usb.select_device()

    def test_multiple_requires_serial(self):
        with patch.object(usb, 'adb', self.fake_adb('A device usb:1-2\nB device usb:1-3')):
            with self.assertRaises(RuntimeError):
                usb.select_device()
            self.assertEqual(usb.select_device('B'), 'B')

    def test_reject_wifi_even_if_explicit(self):
        with patch.object(usb, 'adb', self.fake_adb('192.0.2.1:5555 device', '192.0.2.1:5555')):
            with self.assertRaisesRegex(RuntimeError, '非 USB'):
                usb.select_device('192.0.2.1:5555')

    def test_conflict_not_overwritten(self):
        with patch.object(usb, 'mappings', return_value={'tcp:8443': 'tcp:9999'}), patch.object(usb, 'adb') as adb:
            with self.assertRaises(RuntimeError):
                usb.create_rules('A', [])
            adb.assert_not_called()

    def test_partial_failure_cleans_only_created_rule(self):
        created = []
        def run(*args):
            if '--no-rebind' in args and args[-1] == 'tcp:8442':
                raise RuntimeError('failed')
            return ''
        with patch.object(usb, 'mappings', return_value={}), patch.object(usb, 'adb', side_effect=run):
            with self.assertRaises(RuntimeError):
                usb.create_rules('A', created)
        self.assertEqual(created, ['tcp:8443'])
        with patch.object(usb, 'mappings', return_value={'tcp:8443': 'tcp:8443', 'tcp:9000': 'tcp:9000'}):
            with patch.object(usb, 'adb') as adb:
                usb.cleanup_rules('A', created)
                adb.assert_called_once_with('-s', 'A', 'reverse', '--remove', 'tcp:8443')

    def test_existing_matching_rule_is_not_owned(self):
        with patch.object(usb, 'mappings', return_value={'tcp:8443': 'tcp:8443', 'tcp:8442': 'tcp:8442'}):
            with patch.object(usb, 'adb') as adb:
                created = []
                usb.create_rules('A', created)
                usb.cleanup_rules('A', created)
                self.assertEqual(created, [])
                adb.assert_not_called()


class ReadinessTests(unittest.TestCase):
    def test_page_without_controllers_times_out(self):
        data = dict(usb_only=True, run_id='a', sequence=0, now=1, events=[])
        with patch.object(usb, 'snapshot', return_value=data), patch.object(usb.time, 'sleep'):
            with patch.object(usb.time, 'monotonic', side_effect=[0, 0, 2]):
                with self.assertRaisesRegex(RuntimeError, '超时'):
                    usb.wait_ready(1, 'A')

    def test_wifi_server_cannot_arm(self):
        with patch.object(usb, 'snapshot', return_value={'usb_only': False, 'sequence': 0}):
            with self.assertRaisesRegex(RuntimeError, 'USB 专用'):
                usb.wait_ready(1, 'A')

    def test_valid_continuous_released_frames(self):
        batches = iter([dict(usb_only=True, run_id='a', sequence=i+1, now=i/20,
            events=[dict(kind='frame', t=i/20, session='a', valid=True, released=True)]) for i in range(45)])
        with patch.object(usb, 'snapshot', side_effect=lambda _=0: next(batches)), patch.object(usb.time, 'sleep'):
            with patch.object(usb, 'select_device'), patch.object(usb, 'mappings',
                    return_value={'tcp:8443': 'tcp:8443', 'tcp:8442': 'tcp:8442'}):
                usb.wait_ready(10, 'A')

    def test_timeout_and_final_silence_counted(self):
        events = [dict(t=1, kind='sent', request='1', session='a'),
                  dict(t=2, kind='sent', request='2', session='a'),
                  dict(t=1.01, kind='rtt', request='1', ms=10, session='a'),
                  dict(t=1, kind='frame', valid=True, session='a'),
                  dict(t=1.02, kind='frame', valid=True, session='a')]
        result = usb.summarize(events, 0, 3, 90)
        self.assertEqual(result['timeouts'], 1)
        self.assertEqual(result['timeout_rate'], .5)
        self.assertEqual(result['rtt_ms']['p95'], 10)
        self.assertAlmostEqual(result['trailing_frame_silence_ms'], 1980)


if __name__ == '__main__':
    unittest.main()
