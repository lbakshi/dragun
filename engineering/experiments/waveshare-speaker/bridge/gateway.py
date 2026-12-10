#!/usr/bin/env python3
"""Experimental single-device XiaoZhi v1 to MiniCPM-o WebSocket bridge."""
import argparse
import asyncio
import base64
import ctypes
import ctypes.util
from email.parser import BytesParser
from email.policy import default as email_policy
import json
import os
import secrets
import struct
import sys
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed


def append_microphone(buffer, pcm, max_bytes):
    """Keep the newest complete float32 samples when the consumer falls behind."""
    if len(pcm) % 4 or max_bytes <= 0 or max_bytes % 4:
        raise ValueError('Microphone buffer must contain complete float32 samples')
    buffer.extend(pcm)
    dropped = max(0, len(buffer) - max_bytes)
    if dropped:
        del buffer[:dropped]
    return dropped


class Opus:
    def __init__(self, library):
        self.lib = ctypes.CDLL(library)
        i = ctypes.c_int
        p = ctypes.c_void_p
        self.lib.opus_decoder_create.argtypes = [i, i, ctypes.POINTER(i)]
        self.lib.opus_decoder_create.restype = p
        self.lib.opus_decoder_destroy.argtypes = [p]
        self.lib.opus_decode_float.argtypes = [p, p, i, ctypes.POINTER(ctypes.c_float), i, i]
        self.lib.opus_decode_float.restype = i
        self.lib.opus_encoder_create.argtypes = [i, i, i, ctypes.POINTER(i)]
        self.lib.opus_encoder_create.restype = p
        self.lib.opus_encoder_destroy.argtypes = [p]
        self.lib.opus_encode_float.argtypes = [p, ctypes.POINTER(ctypes.c_float), i, p, i]
        self.lib.opus_encode_float.restype = i
        err = i()
        self.decoder = self.lib.opus_decoder_create(16000, 1, ctypes.byref(err))
        if err.value != 0 or not self.decoder:
            raise RuntimeError(f'Opus decoder initialization failed: {err.value}')
        self.encoder = self.lib.opus_encoder_create(24000, 1, 2048, ctypes.byref(err))
        if err.value != 0 or not self.encoder:
            self.lib.opus_decoder_destroy(self.decoder)
            raise RuntimeError(f'Opus encoder initialization failed: {err.value}')

    def decode(self, packet):
        payload = ctypes.create_string_buffer(packet)
        samples = (ctypes.c_float * 1920)()
        count = self.lib.opus_decode_float(self.decoder, payload, len(packet), samples, 1920, 0)
        if count < 0:
            raise ValueError(f'Invalid Opus packet: {count}')
        return struct.pack(f'<{count}f', *samples[:count])

    def encode(self, pcm):
        # Exactly 60 ms of 24 kHz mono float32.
        if len(pcm) != 1440 * 4:
            raise ValueError('Output frame must be 60 ms at 24 kHz')
        samples = (ctypes.c_float * 1440).from_buffer_copy(pcm)
        output = ctypes.create_string_buffer(4000)
        count = self.lib.opus_encode_float(self.encoder, samples, 1440, output, len(output))
        if count < 0:
            raise ValueError(f'Opus encoding failed: {count}')
        return output.raw[:count]

    def close(self):
        self.lib.opus_decoder_destroy(self.decoder)
        self.lib.opus_encoder_destroy(self.encoder)


async def bridge(device, model_url, library, camera=None):
    hello = json.loads(await asyncio.wait_for(device.recv(), timeout=10))
    params = hello.get('audio_params', {})
    if (hello.get('type') != 'hello' or hello.get('version') != 1 or
            params.get('format') != 'opus' or params.get('sample_rate') != 16000 or
            params.get('channels') != 1):
        await device.close(1003, 'Expected XiaoZhi v1, 16 kHz mono Opus')
        return
    codec = Opus(library)
    session = secrets.token_hex(12)
    print('Board connected; starting model session', flush=True)
    await device.send(json.dumps({'type': 'hello', 'transport': 'websocket',
        'session_id': session, 'audio_params': {'format': 'opus', 'sample_rate': 24000,
        'channels': 1, 'frame_duration': 60}}))
    try:
        async with connect(model_url, max_size=8 * 1024 * 1024, open_timeout=20) as model:
            await model.send(json.dumps({'type': 'session.init', 'payload':
                                         {'mode': 'full_duplex', 'use_tts': True}}))
            created = json.loads(await asyncio.wait_for(model.recv(), timeout=120))
            if created.get('type') != 'session.created':
                raise RuntimeError(f'Model session failed: {created.get("type")}')
            print('Model session ready', flush=True)
            microphone = bytearray()
            speaker = bytearray()
            last_frame = None
            speaking = False
            last_audio = 0.0
            finish_requested = False
            silence_tail = 0
            warned_backlog = False
            camera_replies = asyncio.Queue()

            async def incoming():
                nonlocal last_frame, finish_requested, silence_tail, warned_backlog
                async for message in device:
                    if isinstance(message, bytes):
                        dropped = append_microphone(microphone, codec.decode(message), 16000 * 4 * 4)
                        if dropped and not warned_backlog:
                            print('Microphone backlog trimmed while model caught up', flush=True)
                            warned_backlog = True
                    else:
                        event = json.loads(message)
                        # This extension requires device firmware that sends JPEG frames.
                        if event.get('type') == 'camera':
                            image = base64.b64decode(event.get('jpeg', ''), validate=True)
                            if not image.startswith(b'\xff\xd8') or len(image) > 512000:
                                raise ValueError('Invalid or oversized camera JPEG')
                            last_frame = base64.b64encode(image).decode('ascii')
                        elif camera and event.get('type') == 'mcp':
                            await camera_replies.put(event.get('payload', {}))
                        elif event.get('type') == 'listen' and event.get('state') == 'stop':
                            finish_requested = True
                        elif event.get('type') == 'listen' and event.get('state') == 'start':
                            finish_requested = False
                            silence_tail = 0
                        elif event.get('type') == 'abort':
                            raise RuntimeError('Device requested session abort')

            async def send_audio():
                nonlocal finish_requested, silence_tail
                # A bounded backlog and paced chunks avoid unbounded memory growth.
                while True:
                    is_tail = False
                    if len(microphone) >= 16000 * 4:
                        chunk = bytes(microphone[:16000 * 4])
                        del microphone[:16000 * 4]
                    elif finish_requested:
                        chunk = bytes(microphone) + bytes(16000 * 4 - len(microphone))
                        microphone.clear()
                        finish_requested = False
                        silence_tail = 3
                        is_tail = True
                    elif silence_tail:
                        chunk = bytes(16000 * 4)
                        silence_tail -= 1
                        is_tail = True
                    else:
                        await asyncio.sleep(0.02)
                        continue
                    if chunk:
                        data = {'audio': base64.b64encode(chunk).decode('ascii')}
                        frame = camera.jpeg if camera else last_frame
                        if frame:
                            data['video_frames'] = [frame]
                        await model.send(json.dumps({'type': 'input.append', 'input': data}))
                    await asyncio.sleep(1 if is_tail else 0.02)

            async def responses():
                nonlocal speaking, last_audio
                async for message in model:
                    event = json.loads(message)
                    if event.get('type') == 'session.closed':
                        raise RuntimeError(f'Model session closed: {event.get("reason")}')
                    if event.get('kind') == 'text':
                        await device.send(json.dumps({'type': 'tts', 'state': 'sentence_start',
                                                      'text': event.get('text', '')}))
                    elif event.get('kind') == 'audio':
                        raw = base64.b64decode(event.get('audio', ''), validate=True)
                        if len(raw) % 4:
                            raise ValueError('Malformed model audio')
                        speaker.extend(raw)
                        last_audio = asyncio.get_running_loop().time()
                        if not speaking:
                            await device.send(json.dumps({'type': 'tts', 'state': 'start'}))
                            speaking = True
                        while len(speaker) >= 1440 * 4:
                            frame = bytes(speaker[:1440 * 4])
                            del speaker[:1440 * 4]
                            await device.send(codec.encode(frame))
                        if event.get('audio_final') is True:
                            await stop_speech()

            async def stop_speech():
                nonlocal speaking
                if not speaking:
                    return
                if speaker:
                    frame = bytes(speaker) + bytes(1440 * 4 - len(speaker))
                    speaker.clear()
                    await device.send(codec.encode(frame))
                await device.send(json.dumps({'type': 'tts', 'state': 'stop'}))
                speaking = False

            async def finish_speech():
                nonlocal speaking
                while True:
                    await asyncio.sleep(0.2)
                    # Some server versions do not send a final marker for an
                    # empty last audio window; do not leave the speaker stuck.
                    if speaking and asyncio.get_running_loop().time() - last_audio > 8:
                        await stop_speech()

            async def capture_camera():
                # Legacy XiaoZhi MCP configures the image-upload URL during initialize.
                await device.send(json.dumps({'type': 'mcp', 'session_id': session,
                    'payload': {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                        'params': {'capabilities': {'vision': {
                            'url': camera.url, 'token': camera.token}}}}}))
                async def wait_reply(request_id, timeout):
                    async with asyncio.timeout(timeout):
                        while True:
                            reply = await camera_replies.get()
                            if reply.get('id') == request_id:
                                return reply
                reply = await wait_reply(1, 15)
                if 'error' in reply:
                    raise RuntimeError('Device rejected camera initialization')
                counter = 2
                while True:
                    await device.send(json.dumps({'type': 'mcp', 'session_id': session,
                        'payload': {'jsonrpc': '2.0', 'id': counter, 'method': 'tools/call',
                            'params': {'name': 'self.camera.take_photo',
                                       'arguments': {'question': 'Capture a frame.'}}}}))
                    reply = await wait_reply(counter, 30)
                    if 'error' in reply or reply.get('result', {}).get('isError'):
                        camera.jpeg = None
                        print('Device camera capture failed; audio session remains active', file=sys.stderr, flush=True)
                        counter += 1
                        await asyncio.sleep(max(camera.interval, 15))
                        continue
                    counter += 1
                    await asyncio.sleep(camera.interval)

            functions = [incoming, send_audio, responses, finish_speech]
            if camera:
                functions.append(capture_camera)
            tasks = [asyncio.create_task(fn()) for fn in functions]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
    finally:
        codec.close()


class LocalProvisioning:
    def __init__(self, args, token):
        self.token = token
        self.device_id = args.device_id.lower()
        self.url = f'http://{args.advertise_host}:{args.http_port}/camera'
        self.websocket_url = f'ws://{args.advertise_host}:{args.port}/'
        self.interval = args.camera_interval
        self.jpeg = None

    async def handle(self, reader, writer):
        status, result = '400 Bad Request', b'{}'
        try:
            head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 10)
            lines = head.decode('iso-8859-1').split('\r\n')
            method, path, _ = lines[0].split(' ', 2)
            headers = {}
            for line in lines[1:]:
                if line:
                    key, value = line.split(':', 1)
                    headers[key.lower()] = value.strip()
            size = int(headers.get('content-length', '0'))
            if method != 'POST' or size < 0 or size > 1024 * 1024:
                raise ValueError('invalid request')
            body = await asyncio.wait_for(reader.readexactly(size), 10)
            if path == '/ota' and headers.get('device-id', '').lower() == self.device_id:
                result = json.dumps({'websocket': {'url': self.websocket_url,
                                                   'token': self.token, 'version': 1}}).encode()
                status = '200 OK'
                print('Board requested local provisioning', flush=True)
            elif path == '/camera' and secrets.compare_digest(
                    headers.get('authorization', ''), 'Bearer ' + self.token):
                content_type = headers.get('content-type', '')
                mime = BytesParser(policy=email_policy).parsebytes(
                    b'Content-Type: ' + content_type.encode('ascii') + b'\r\nMIME-Version: 1.0\r\n\r\n' + body)
                files = [part.get_payload(decode=True) for part in mime.iter_parts()
                         if part.get_param('name', header='content-disposition') == 'file']
                if len(files) != 1 or not files[0].startswith(b'\xff\xd8') or len(files[0]) > 512000:
                    raise ValueError('invalid JPEG')
                self.jpeg = base64.b64encode(files[0]).decode('ascii')
                status, result = '200 OK', b'{"success":true}'
            else:
                status, result = '403 Forbidden', b'{}'
        except (ValueError, UnicodeError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                asyncio.TimeoutError, AttributeError):
            pass
        writer.write(f'HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(result)}\r\nConnection: close\r\n\r\n'.encode() + result)
        try:
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()


async def run(args):
    token = os.environ.get(args.token_env)
    if not token:
        raise SystemExit(f'Missing bearer token in environment variable {args.token_env}')
    lock = asyncio.Lock()
    provisioning = LocalProvisioning(args, token)
    async def handler(device):
        auth = device.request.headers.get('Authorization', '')
        if not secrets.compare_digest(auth, 'Bearer ' + token):
            await device.close(1008, 'Unauthorized')
            return
        if lock.locked():
            await device.close(1013, 'Only one device supported')
            return
        async with lock:
            try:
                provisioning.jpeg = None
                await bridge(device, args.model, args.opus_library,
                             provisioning if args.camera == 'mcp' else None)
            except (ConnectionClosed, asyncio.CancelledError):
                pass
            except Exception as error:
                print(f'Bridge session failed: {type(error).__name__}: {error}', file=sys.stderr)
                await device.close(1011, 'Bridge session failed')
    http = await asyncio.start_server(provisioning.handle, args.host, args.http_port)
    async with http, serve(handler, args.host, args.port, max_size=1024 * 1024):
        print(f'Bridge listening on {args.host}:{args.port}', flush=True)
        print(f'Provisioning HTTP listening on {args.host}:{args.http_port}', flush=True)
        await asyncio.Future()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--model', required=True, help='MiniCPM WebSocket URL, including /backend')
    parser.add_argument('--token-env', required=True, help='Environment variable holding the device bearer token')
    parser.add_argument('--opus-library', required=True, help='Absolute path to libopus')
    parser.add_argument('--http-port', required=True, type=int)
    parser.add_argument('--advertise-host', required=True, help='Mac LAN address reachable by the board')
    parser.add_argument('--device-id', required=True, help='Allowed board MAC address')
    parser.add_argument('--camera', required=True, choices=('mcp', 'off'))
    parser.add_argument('--camera-interval', required=True, type=float,
                        help='Seconds between board camera capture calls')
    args = parser.parse_args()
    if args.camera_interval <= 0:
        parser.error('--camera-interval must be greater than zero')
    if not 1 <= args.port <= 65535 or not 1 <= args.http_port <= 65535 or args.port == args.http_port:
        parser.error('ports must be distinct and between 1 and 65535')
    parsed = urlsplit(args.model)
    if parsed.scheme not in ('ws', 'wss') or not parsed.hostname or parsed.path != '/backend':
        parser.error('--model must be a WebSocket URL ending in /backend')
    asyncio.run(run(args))


if __name__ == '__main__':
    main()
