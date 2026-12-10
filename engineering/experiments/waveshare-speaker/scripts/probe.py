#!/usr/bin/env python3
"""Send one local WAV and JPEG to an initialized llama-omni-server."""
import argparse
import json
from pathlib import Path
import urllib.request
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True, help='Local llama-omni-server URL')
    parser.add_argument('--audio', required=True, type=Path, help='16 kHz mono PCM WAV')
    parser.add_argument('--image', required=True, type=Path, help='JPEG camera frame')
    parser.add_argument('--output', required=True, type=Path, help='Existing server output directory')
    parser.add_argument('--count', required=True, type=int, help='Next stream counter (starts at 1)')
    args = parser.parse_args()
    audio = args.audio.resolve(strict=True)
    image = args.image.resolve(strict=True)
    output = args.output.resolve(strict=True)
    if not output.is_dir() or args.count < 1:
        parser.error('output must be a directory and count must be at least 1')
    with wave.open(str(audio), 'rb') as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 16000, 'NONE'):
            parser.error('audio must be 16 kHz mono 16-bit PCM WAV')

    def post(path, payload):
        request = urllib.request.Request(args.server.rstrip('/') + path,
            data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
        return urllib.request.urlopen(request, timeout=180)

    with post('/v1/stream/prefill', {'audio_path_prefix': str(audio),
                                     'img_path_prefix': str(image), 'cnt': args.count}) as response:
        result = json.load(response)
        if result.get('success') is not True:
            raise RuntimeError(f'prefill failed: {result}')
    with post('/v1/stream/decode', {'debug_dir': str(output), 'stream': True}) as response:
        for line in response:
            print(line.decode('utf-8'), end='', flush=True)
            if line.strip() == b'data: [DONE]':
                break


if __name__ == '__main__':
    main()
