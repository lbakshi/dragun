import asyncio
import base64
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

spec = importlib.util.spec_from_file_location('gateway', Path(__file__).with_name('gateway.py'))
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)
LIB = os.environ.get('DRAGUN_OPUS_LIBRARY', '/opt/homebrew/lib/libopus.dylib')


class GatewayTest(unittest.IsolatedAsyncioTestCase):
    async def test_microphone_backlog_retains_newest_samples(self):
        audio = bytearray(b'a' * 8)
        self.assertEqual(gateway.append_microphone(audio, b'b' * 8, 12), 4)
        self.assertEqual(audio, b'a' * 4 + b'b' * 8)
        with self.assertRaises(ValueError):
            gateway.append_microphone(audio, b'x', 12)

    async def test_short_manual_utterance_is_padded_and_followed_by_silence(self):
        received = asyncio.Future()
        async def model(ws):
            await ws.recv()
            await ws.send(json.dumps({'type': 'session.created'}))
            chunks = []
            for _ in range(4):
                message = json.loads(await ws.recv())
                chunks.append(base64.b64decode(message['input']['audio']))
            received.set_result(chunks)
            await ws.wait_closed()
        async with serve(model, '127.0.0.1', 0) as backend:
            async def handler(ws):
                await gateway.bridge(ws, f'ws://127.0.0.1:{backend.sockets[0].getsockname()[1]}', LIB)
            async with serve(handler, '127.0.0.1', 0) as server:
                async with connect(f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}') as device:
                    await device.send(json.dumps({'type': 'hello', 'version': 1, 'audio_params':
                        {'format': 'opus', 'sample_rate': 16000, 'channels': 1}}))
                    await device.recv()
                    lib = ctypes.CDLL(LIB)
                    lib.opus_encoder_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
                    lib.opus_encoder_create.restype = ctypes.c_void_p
                    lib.opus_encode_float.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
                    lib.opus_encode_float.restype = ctypes.c_int
                    lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
                    error = ctypes.c_int()
                    encoder = lib.opus_encoder_create(16000, 1, 2048, ctypes.byref(error))
                    try:
                        packet = ctypes.create_string_buffer(4000)
                        size = lib.opus_encode_float(encoder, (ctypes.c_float * 960)(*([0.2] * 960)), 960, packet, 4000)
                        self.assertGreater(size, 0)
                        await device.send(packet.raw[:size])
                        await device.send(json.dumps({'type': 'listen', 'state': 'stop'}))
                    finally:
                        lib.opus_encoder_destroy(encoder)
                    chunks = await asyncio.wait_for(received, 6)
                    self.assertEqual([len(chunk) for chunk in chunks], [16000 * 4] * 4)
                    self.assertTrue(any(chunks[0][:960 * 4]))
                    self.assertEqual(chunks[0][960 * 4:], bytes((16000 - 960) * 4))
                    self.assertEqual(chunks[1:], [bytes(16000 * 4)] * 3)

    async def test_board_camera_mcp_upload_reaches_model(self):
        args = SimpleNamespace(device_id='aa:bb:cc:dd:ee:ff', advertise_host='127.0.0.1',
                               http_port=1, port=1, camera_interval=60)
        state = gateway.LocalProvisioning(args, 'test-token')
        observed = asyncio.Future()
        async def model(ws):
            await ws.recv()
            await ws.send(json.dumps({'type': 'session.created'}))
            observed.set_result(json.loads(await ws.recv()))
            await ws.wait_closed()
        async with await asyncio.start_server(state.handle, '127.0.0.1', 0) as http:
            state.url = f'http://127.0.0.1:{http.sockets[0].getsockname()[1]}/camera'
            async with serve(model, '127.0.0.1', 0) as backend:
                async def handler(ws):
                    await gateway.bridge(ws, f'ws://127.0.0.1:{backend.sockets[0].getsockname()[1]}', LIB, state)
                async with serve(handler, '127.0.0.1', 0) as server:
                    async with connect(f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}') as device:
                        await device.send(json.dumps({'type': 'hello', 'version': 1, 'audio_params':
                            {'format': 'opus', 'sample_rate': 16000, 'channels': 1}}))
                        await device.recv()
                        init = json.loads(await asyncio.wait_for(device.recv(), 5))
                        self.assertEqual(init['payload']['method'], 'initialize')
                        self.assertEqual(init['payload']['params']['capabilities']['vision']['url'], state.url)
                        await device.send(json.dumps({'type': 'mcp', 'payload': {'id': 1, 'result': {}}}))
                        call = json.loads(await asyncio.wait_for(device.recv(), 5))
                        self.assertEqual(call['payload']['params']['name'], 'self.camera.take_photo')
                        reader, writer = await asyncio.open_connection('127.0.0.1', http.sockets[0].getsockname()[1])
                        body = (b'--test\r\nContent-Disposition: form-data; name="file"; filename="c.jpg"\r\n'
                                b'Content-Type: image/jpeg\r\n\r\n\xff\xd8frame\r\n--test--\r\n')
                        writer.write((f'POST /camera HTTP/1.1\r\nContent-Length: {len(body)}\r\n'
                            'Content-Type: multipart/form-data; boundary=test\r\n'
                            'Authorization: Bearer test-token\r\n\r\n').encode() + body)
                        await writer.drain()
                        self.assertIn(b'200 OK', await reader.read())
                        writer.close()
                        await writer.wait_closed()
                        await device.send(json.dumps({'type': 'mcp', 'payload': {'id': 2, 'result': {}}}))
                        # An Opus silence packet produced at 16 kHz, 60 ms.
                        lib = ctypes.CDLL(LIB)
                        lib.opus_encoder_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
                        lib.opus_encoder_create.restype = ctypes.c_void_p
                        lib.opus_encode_float.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
                        lib.opus_encode_float.restype = ctypes.c_int
                        lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
                        error = ctypes.c_int()
                        encoder = lib.opus_encoder_create(16000, 1, 2048, ctypes.byref(error))
                        try:
                            packet = ctypes.create_string_buffer(4000)
                            size = lib.opus_encode_float(encoder, (ctypes.c_float * 960)(), 960, packet, 4000)
                            for _ in range(17):
                                await device.send(packet.raw[:size])
                        finally:
                            lib.opus_encoder_destroy(encoder)
                        msg = await asyncio.wait_for(observed, 5)
                        self.assertEqual(base64.b64decode(msg['input']['video_frames'][0]), b'\xff\xd8frame')

    async def test_provisioning_and_camera_upload(self):
        args = SimpleNamespace(device_id='aa:bb:cc:dd:ee:ff', advertise_host='192.0.2.5',
                               http_port=12345, port=12346, camera_interval=2)
        state = gateway.LocalProvisioning(args, 'test-token')
        async with await asyncio.start_server(state.handle, '127.0.0.1', 0) as server:
            port = server.sockets[0].getsockname()[1]
            async def request(path, headers, body):
                reader, writer = await asyncio.open_connection('127.0.0.1', port)
                lines = [f'POST {path} HTTP/1.1', f'Content-Length: {len(body)}']
                lines.extend(f'{key}: {value}' for key, value in headers.items())
                writer.write(('\r\n'.join(lines) + '\r\n\r\n').encode() + body)
                await writer.drain()
                result = await reader.read()
                writer.close()
                await writer.wait_closed()
                return result
            denied = await request('/ota', {'Device-Id': 'aa:bb:cc:dd:ee:00'}, b'{}')
            self.assertIn(b'403 Forbidden', denied)
            provision = await request('/ota', {'Device-Id': args.device_id}, b'{}')
            self.assertIn(b'200 OK', provision)
            self.assertEqual(json.loads(provision.split(b'\r\n\r\n', 1)[1])['websocket']['url'],
                             'ws://192.0.2.5:12346/')
            body = (b'--test\r\nContent-Disposition: form-data; name="file"; filename="camera.jpg"\r\n'
                    b'Content-Type: image/jpeg\r\n\r\n\xff\xd8example\r\n--test--\r\n')
            headers = {'Content-Type': 'multipart/form-data; boundary=test',
                       'Authorization': 'Bearer test-token'}
            upload = await request('/camera', headers, body)
            self.assertIn(b'200 OK', upload)
            self.assertEqual(base64.b64decode(state.jpeg), b'\xff\xd8example')

    async def test_bidirectional_audio_and_frame(self):
        observed = asyncio.Future()
        async def model(ws):
            init = json.loads(await ws.recv())
            self.assertEqual(init['payload']['mode'], 'full_duplex')
            await ws.send(json.dumps({'type': 'session.created'}))
            message = json.loads(await ws.recv())
            observed.set_result(message)
            samples = struct.pack('<1440f', *([0.1] * 1440))
            await ws.send(json.dumps({'type': 'response.output.delta', 'kind': 'audio',
                                      'audio': base64.b64encode(samples).decode(), 'audio_final': True}))
            await ws.wait_closed()

        async with serve(model, '127.0.0.1', 0) as backend:
            port = backend.sockets[0].getsockname()[1]
            async def handler(ws):
                await gateway.bridge(ws, f'ws://127.0.0.1:{port}', LIB)
            async with serve(handler, '127.0.0.1', 0) as bridge:
                bport = bridge.sockets[0].getsockname()[1]
                async with connect(f'ws://127.0.0.1:{bport}') as device:
                    await device.send(json.dumps({'type': 'hello', 'version': 1,
                        'audio_params': {'format': 'opus', 'sample_rate': 16000, 'channels': 1}}))
                    reply = json.loads(await device.recv())
                    self.assertEqual(reply['audio_params']['sample_rate'], 24000)
                    jpeg = b'\xff\xd8example'
                    await device.send(json.dumps({'type': 'camera', 'jpeg': base64.b64encode(jpeg).decode()}))
                    # libopus supports encoding 16 kHz mono 60 ms frames.
                    lib = ctypes.CDLL(LIB)
                    lib.opus_encoder_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
                    lib.opus_encoder_create.restype = ctypes.c_void_p
                    lib.opus_encode_float.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
                    lib.opus_encode_float.restype = ctypes.c_int
                    lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
                    error = ctypes.c_int()
                    encoder = lib.opus_encoder_create(16000, 1, 2048, ctypes.byref(error))
                    self.assertEqual(error.value, 0)
                    try:
                        frame = (ctypes.c_float * 960)()
                        packet = ctypes.create_string_buffer(4000)
                        length = lib.opus_encode_float(encoder, frame, 960, packet, 4000)
                        self.assertGreater(length, 0)
                        for _ in range(17):
                            await device.send(packet.raw[:length])
                    finally:
                        lib.opus_encoder_destroy(encoder)
                    request = await asyncio.wait_for(observed, 5)
                    self.assertEqual(len(base64.b64decode(request['input']['audio'])), 16000 * 4)
                    self.assertEqual(base64.b64decode(request['input']['video_frames'][0]), jpeg)
                    self.assertEqual(json.loads(await asyncio.wait_for(device.recv(), 5))['state'], 'start')
                    output = await asyncio.wait_for(device.recv(), 5)
                    self.assertIsInstance(output, bytes)
                    self.assertGreater(len(output), 0)
                    self.assertEqual(json.loads(await asyncio.wait_for(device.recv(), 5))['state'], 'stop')


if __name__ == '__main__':
    unittest.main()
