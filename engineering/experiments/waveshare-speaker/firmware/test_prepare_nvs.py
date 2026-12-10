import importlib.util
from pathlib import Path
import struct
import unittest

spec = importlib.util.spec_from_file_location('prepare_nvs', Path(__file__).with_name('prepare_nvs.py'))
nvs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nvs)


def partition():
    data = bytearray(b'\xff' * (4 * nvs.PAGE))
    struct.pack_into('<I', data, 0, 0xfffffffe)
    struct.pack_into('<I', data, 4, 0)
    data[8] = 0xfe
    struct.pack_into('<I', data, 28, nvs.crc(data[4:28]))
    entry = bytearray(b'\xff' * 32)
    entry[0:4] = b'\x00\x01\x01\xff'
    entry[8:24] = b'wifi\0'.ljust(16, b'\0')
    entry[24] = 1
    struct.pack_into('<I', entry, 4, nvs.crc(entry[:4] + entry[8:]))
    data[64:96] = entry
    data[32] &= ~1
    return bytes(data)


class PrepareNvsTest(unittest.TestCase):
    def test_append_url_without_touching_existing_setting(self):
        original = partition()
        url = 'http://192.0.2.5:19062/ota'
        result = nvs.prepare(original, url)
        self.assertEqual(result[:32], original[:32])
        self.assertEqual(result[64:96], original[64:96])
        self.assertEqual(result[nvs.PAGE:], original[nvs.PAGE:])
        entry = result[96:128]
        self.assertEqual(entry[:4], bytes([1, 0x21, 2, 0xff]))
        self.assertEqual(entry[8:24].split(b'\0')[0], b'ota_url')
        value = url.encode() + b'\0'
        self.assertEqual(result[128:128 + len(value)], value)
        self.assertEqual(struct.unpack_from('<I', entry, 4)[0], nvs.crc(entry[:4] + entry[8:]))
        self.assertEqual(struct.unpack_from('<I', entry, 28)[0], nvs.crc(value))
        self.assertEqual(result[32] & 0x3f, 0b101010)
        with self.assertRaisesRegex(ValueError, 'existing ota_url'):
            nvs.prepare(result, url)

    def test_rejects_corruption_and_invalid_url(self):
        damaged = bytearray(partition())
        damaged[64 + 8] ^= 1
        with self.assertRaisesRegex(ValueError, 'CRC mismatch'):
            nvs.prepare(bytes(damaged), 'http://192.0.2.5/ota')
        with self.assertRaisesRegex(ValueError, 'HTTP'):
            nvs.prepare(partition(), 'file:///tmp/ota')

    def test_rejects_complex_layout(self):
        data = bytearray(partition())
        struct.pack_into('<I', data, nvs.PAGE, 0xfffffff8)
        with self.assertRaisesRegex(ValueError, 'Unexpected page state'):
            nvs.prepare(bytes(data), 'http://192.0.2.5/ota')

    def test_append_to_active_page_after_full_page(self):
        data = bytearray(partition())
        struct.pack_into('<I', data, 0, 0xfffffffc)
        struct.pack_into('<II', data, nvs.PAGE, 0xfffffffe, 1)
        data[nvs.PAGE + 8] = 0xfe
        struct.pack_into('<I', data, nvs.PAGE + 28, nvs.crc(data[nvs.PAGE + 4:nvs.PAGE + 28]))
        original = bytes(data)
        result = nvs.prepare(original, 'http://192.0.2.5/ota')
        self.assertEqual(result[:nvs.PAGE], original[:nvs.PAGE])
        self.assertEqual(result[2 * nvs.PAGE:], original[2 * nvs.PAGE:])
        self.assertEqual(result[nvs.PAGE + 64], 1)
        self.assertEqual(result[nvs.PAGE + 72:nvs.PAGE + 79], b'ota_url')


if __name__ == '__main__':
    unittest.main()
