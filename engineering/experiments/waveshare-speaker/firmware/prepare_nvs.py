#!/usr/bin/env python3
"""Prepare, but do not flash, a minimally modified ESP-IDF NVS image.

Only appends a previously absent wifi/ota_url to an unencrypted NVS
partition with one newest active page. Refuses unsupported layouts.
"""
import argparse
import os
from pathlib import Path
import struct
from urllib.parse import urlsplit
import zlib

PAGE = 4096
ENTRIES = 126


def crc(data):
    return zlib.crc32(data, 0xffffffff) & 0xffffffff


def prepare(data, url):
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or not url.isascii() or len(url) > 255:
        raise ValueError('Expected an absolute ASCII HTTP(S) URL')
    if len(data) % PAGE:
        raise ValueError('Partition must contain complete NVS pages')
    active = []
    pages = []
    sequences = set()
    for page_number in range(len(data) // PAGE):
        page = data[page_number * PAGE:(page_number + 1) * PAGE]
        state, sequence = struct.unpack_from('<II', page)
        if state == 0xffffffff and page == bytes([0xff]) * PAGE:
            continue
        if state not in (0xfffffffe, 0xfffffffc) or sequence in sequences:
            raise ValueError('Unexpected page state or sequence')
        if crc(page[4:28]) != struct.unpack_from('<I', page, 28)[0]:
            raise ValueError('Page header CRC mismatch')
        sequences.add(sequence)
        pages.append((sequence, page_number, page))
        if state == 0xfffffffe:
            active.append((sequence, page_number, page))
    if len(active) != 1 or active[0][0] != max(sequences):
        raise ValueError('Expected exactly one newest active page')
    entries = []
    for _, _, current in sorted(pages):
        bitmap = current[32:64]
        position = 0
        while position < ENTRIES:
            state = (bitmap[position // 4] >> (2 * (position % 4))) & 3
            if state in (0, 3):
                position += 1
                continue
            if state != 2:
                raise ValueError('Invalid entry state')
            start = 64 + position * 32
            entry = current[start:start + 32]
            namespace, kind, span, _ = entry[:4]
            if not 1 <= span <= ENTRIES - position:
                raise ValueError('Invalid entry span')
            if crc(entry[:4] + entry[8:]) != struct.unpack_from('<I', entry, 4)[0]:
                raise ValueError('Entry CRC mismatch')
            if kind in (0x21, 0x41, 0x42):
                size = struct.unpack_from('<H', entry, 24)[0]
                payload = current[start + 32:start + 32 + size]
                if size > (span - 1) * 32 or crc(payload) != struct.unpack_from('<I', entry, 28)[0]:
                    raise ValueError('Variable-length entry CRC mismatch')
            for index in range(position, position + span):
                if ((bitmap[index // 4] >> (2 * (index % 4))) & 3) != 2:
                    raise ValueError('Entry span disagrees with bitmap')
            entries.append((namespace, kind, entry[8:24].split(b'\0', 1)[0], entry[24]))
            position += span
    _, page_number, page = active[0]
    offset = page_number * PAGE
    bitmap = page[32:64]
    wifi = [value for ns, kind, key, value in entries if ns == 0 and kind == 1 and key == b'wifi']
    if len(wifi) != 1 or any(ns == wifi[0] and key == b'ota_url' for ns, _, key, _ in entries):
        raise ValueError('Expected one wifi namespace without an existing ota_url')
    value = url.encode('ascii') + b'\0'
    span = 1 + (len(value) + 31) // 32
    indices = range(ENTRIES - span + 1)
    start_index = next((i for i in indices if all(
        ((bitmap[j // 4] >> (2 * (j % 4))) & 3) == 3 and
        page[64 + j * 32:96 + j * 32] == b'\xff' * 32
        for j in range(i, i + span))), None)
    if start_index is None:
        raise ValueError('No contiguous space for URL')
    header = bytearray(b'\xff' * 32)
    header[0:4] = bytes([wifi[0], 0x21, span, 0xff])
    header[8:24] = b'ota_url\0'.ljust(16, b'\0')
    struct.pack_into('<H', header, 24, len(value))
    struct.pack_into('<I', header, 28, crc(value))
    struct.pack_into('<I', header, 4, crc(header[:4] + header[8:]))
    result = bytearray(data)
    entry_offset = offset + 64 + start_index * 32
    result[entry_offset:entry_offset + 32] = header
    result[entry_offset + 32:entry_offset + 32 + len(value)] = value
    for index in range(start_index, start_index + span):
        result[offset + 32 + index // 4] &= ~(1 << (2 * (index % 4)))
    return bytes(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--url', required=True)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error('input and output must be different files')
    result = prepare(args.input.read_bytes(), args.url)
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as output:
        output.write(result)
    print('Prepared NVS image; existing settings retained. No device was modified.')


if __name__ == '__main__':
    main()
