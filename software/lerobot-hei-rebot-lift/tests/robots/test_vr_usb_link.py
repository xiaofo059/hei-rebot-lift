"""Local TLS WebSocket integration; simulated peers, never any robot startup."""
import asyncio
import ast
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
VR = ROOT / 'examples/hei_rebot_lift/VR_mujoco_ik'
sys.path.insert(0, str(VR / 'telegrip'))
import websockets
import zmq
from telegrip.inputs import vr_ws_server
from telegrip.link_diagnostics import valid_controllers


def pose(nonce):
    controller = dict(tracked=True, position=dict(x=0, y=0, z=0), quaternion=dict(x=0, y=0, z=0, w=1),
                      gripActive=False)
    return dict(_link_nonce=nonce, leftController=controller, rightController=controller)


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {'HEI_VR_USB_ONLY': '1'})
        self.env.start()
        self.addCleanup(self.env.stop)
        cert, key = VR / 'telegrip/cert.pem', VR / 'telegrip/key.pem'
        config = types.SimpleNamespace(ssl_files_exist=True, host_ip='0.0.0.0', websocket_port=0,
                                       get_absolute_ssl_paths=lambda: (str(cert), str(key)))
        with patch.object(vr_ws_server, 'get_config_data', return_value={
                'vr': {'zmq_publish_endpoint': 'tcp://127.0.0.1:*'}}):
            with patch.object(vr_ws_server, 'HEAD_POSE_LOG', Path(self.temp.name) / 'head.log'):
                self.server = vr_ws_server.VRWebSocketServer(asyncio.Queue(), config)
        self.server._log_head_pose = lambda data: None
        await self.server.start()
        port = self.server.server.sockets[0].getsockname()[1]
        self.url = f'wss://localhost:{port}'
        self.ssl = ssl.create_default_context(cafile=str(cert))
        self.sub = self.server.zmq_context.socket(zmq.SUB)
        self.sub.setsockopt(zmq.SUBSCRIBE, b'')
        self.sub.connect(self.server.zmq_socket.getsockopt_string(zmq.LAST_ENDPOINT))
        await asyncio.sleep(.1)

    async def asyncTearDown(self):
        self.sub.close(0)
        await self.server.stop()
        await asyncio.sleep(.1)  # Let asyncio finish TLS transport shutdown.

    async def test_echo_never_reaches_control_socket_and_pose_does(self):
        async with websockets.connect(self.url, ssl=self.ssl) as ws:
            probe = json.loads(await ws.recv())
            await ws.send(json.dumps({'type': 'link_echo', 'id': probe['id']}))
            await asyncio.sleep(.05)
            self.assertFalse(self.sub.poll(0))
            await ws.send(json.dumps(pose(probe['id'])))
            await asyncio.sleep(.05)
            self.assertTrue(self.sub.poll(0))
            self.assertTrue(self.sub.recv_string().startswith('vr_data '))
        events = self.server.diagnostics.snapshot()['events']
        self.assertTrue(any(e['kind'] == 'rtt' for e in events))
        self.assertTrue(any(e['kind'] == 'frame' and e['valid'] for e in events))

    async def test_missing_tracking_never_reaches_control_socket(self):
        async with websockets.connect(self.url, ssl=self.ssl) as ws:
            probe = json.loads(await ws.recv())
            data = pose(probe['id'])
            data['leftController']['tracked'] = False
            await ws.send(json.dumps(data))
            await asyncio.sleep(.05)
            self.assertFalse(self.sub.poll(0))
            frames = [e for e in self.server.diagnostics.snapshot()['events'] if e['kind'] == 'frame']
            self.assertTrue(frames)
            self.assertFalse(frames[-1]['valid'])

    async def test_expired_nonce_drops_queued_motion(self):
        async with websockets.connect(self.url, ssl=self.ssl) as ws:
            probe = json.loads(await ws.recv())
            await asyncio.sleep(.6)
            await ws.send(json.dumps(pose(probe['id'])))
            await asyncio.sleep(.05)
            self.assertFalse(self.sub.poll(0))

    async def test_second_client_rejected(self):
        async with websockets.connect(self.url, ssl=self.ssl):
            async with websockets.connect(self.url, ssl=self.ssl) as second:
                with self.assertRaises(websockets.exceptions.ConnectionClosed):
                    await second.recv()
                self.assertEqual(second.close_code, 1008)

    async def test_missing_echo_is_counted(self):
        async with websockets.connect(self.url, ssl=self.ssl):
            await asyncio.sleep(1.2)
            events = self.server.diagnostics.snapshot()['events']
            self.assertTrue(any(e['kind'] == 'timeout' for e in events))
            self.assertFalse(self.sub.poll(0))


class SafetyLogicTests(unittest.TestCase):
    def test_invalid_pose(self):
        self.assertTrue(valid_controllers(pose('id')))
        data = pose('id')
        data['leftController']['position']['x'] = float('nan')
        self.assertFalse(valid_controllers(data))
        self.assertFalse(valid_controllers({'leftController': None}))

    def test_usb_stream_loss_latches_until_ik_restart(self):
        # Execute the actual method without loading MuJoCo or constructing hardware objects.
        source = ast.parse((VR / 'mujoco_ik/hei_robot_vr_mujoco_real.py').read_text())
        original = next(node for node in source.body if isinstance(node, ast.ClassDef))
        method = next(node for node in original.body if isinstance(node, ast.FunctionDef)
                      and node.name == '_step_real_control')
        cls = ast.ClassDef(name='Bridge', bases=[ast.Name(id='Base', ctx=ast.Load())],
                           keywords=[], body=[method], decorator_list=[])
        module = ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[]))
        class Base:
            def _step_control(self, dt):
                return False, 0
        namespace = dict(Base=Base, os=os)
        exec(compile(module, '<actual bridge method>', 'exec'), namespace)
        bridge = namespace['Bridge']()
        bridge.bridge_armed = True
        bridge.args = types.SimpleNamespace(allow_no_feedback=False)
        bridge.robot_feedback = {}
        bridge.previous_right_grip = bridge.previous_left_grip = False
        bridge._poll_robot_feedback = lambda: None
        bridge._feedback_is_fresh = lambda: True
        bridge._sync_model_from_robot_feedback = lambda: None
        bridge._lock_bridge = lambda reason: setattr(bridge, 'bridge_armed', False)
        controllers = {'right': {'gripActive': False}, 'left': {'gripActive': False}}
        bridge._snapshot_vr = lambda: (controllers, False, 0)
        with patch.dict(os.environ, {'HEI_VR_USB_ONLY': '1'}):
            bridge._step_real_control(.01)
            self.assertTrue(bridge.usb_rearm_required)
            self.assertFalse(bridge.bridge_armed)
            bridge._snapshot_vr = lambda: (controllers, True, 1)
            bridge._step_real_control(.01)
            self.assertFalse(bridge.bridge_armed)


if __name__ == '__main__':
    unittest.main()
