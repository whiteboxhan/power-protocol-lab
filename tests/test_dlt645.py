"""DL/T 645 黄金帧测试：完整帧字节手工算好后写死断言。

地址 123456789012 的地址域（BCD 低字节在前）：12 90 78 56 34 12。
读正向有功总电能请求：DI=00010000 -> 00 00 01 00，每字节 +0x33
得 33 33 34 33，校验和为全帧（除 CS、16）算术和 mod 256 = 0x68。
"""
import unittest

from dlt645.frames import (bcd_decode, bcd_encode, build_broadcast_time,
                           build_read_address_request, build_read_request,
                           build_read_response, parse_frame,
                           parse_read_response)
from dlt645.simulator import MeterSimulator

ADDR = "123456789012"


class TestGoldenFrames(unittest.TestCase):
    def test_read_request(self):
        self.assertEqual(
            build_read_request(ADDR, 0x00010000),
            bytes.fromhex("68 12 90 78 56 34 12 68 11 04 33 33 34 33 68 16"))

    def test_read_response_energy(self):
        # 电量 1234.56 kWh：BCD 123456 -> 56 34 12 00，+0x33 -> 89 67 45 33
        frame = bytes.fromhex(
            "68 12 90 78 56 34 12 68 91 08 33 33 34 33 89 67 45 33 54 16")
        self.assertEqual(
            build_read_response(ADDR, 0x00010000, bcd_encode(123456, 4)), frame)
        address, di, value, unit = parse_read_response(frame)
        self.assertEqual((address, di, value, unit),
                         (ADDR, 0x00010000, 1234.56, "kWh"))

    def test_read_address_request(self):
        self.assertEqual(
            build_read_address_request(),
            bytes.fromhex("68 AA AA AA AA AA AA 68 13 00 DF 16"))

    def test_broadcast_time(self):
        # 2026-12-20 14:35:00，数据域秒分时日月年 BCD +0x33
        self.assertEqual(
            build_broadcast_time(2026, 12, 20, 14, 35, 0),
            bytes.fromhex("68 99 99 99 99 99 99 68 08 06 33 68 47 53 45 59 47 16"))

    def test_fe_prefix_stripped(self):
        frame = b"\xfe\xfe\xfe\xfe" + build_read_request(ADDR, 0x00010000)
        parsed = parse_frame(frame)
        self.assertEqual(parsed.address, ADDR)
        self.assertEqual(parsed.control, 0x11)

    def test_checksum_error(self):
        frame = bytearray(build_read_request(ADDR, 0x00010000))
        frame[-2] ^= 0xFF
        with self.assertRaises(ValueError):
            parse_frame(bytes(frame))

    def test_bcd_roundtrip(self):
        self.assertEqual(bcd_encode(123456, 4), bytes.fromhex("56 34 12 00"))
        self.assertEqual(bcd_decode(bytes.fromhex("56 34 12 00")), 123456)


class TestSimulator(unittest.TestCase):
    def test_read_energy(self):
        meter = MeterSimulator(ADDR)
        response = meter.handle(build_read_request(ADDR, 0x00010000))
        self.assertEqual(parse_read_response(response)[2], 1234.56)

    def test_wrong_address_silent(self):
        meter = MeterSimulator(ADDR)
        self.assertIsNone(meter.handle(build_read_request("000000000001",
                                                          0x00010000)))

    def test_unknown_di_error_response(self):
        meter = MeterSimulator(ADDR)
        response = meter.handle(build_read_request(ADDR, 0x99999999))
        with self.assertRaises(RuntimeError):
            parse_read_response(response)


if __name__ == "__main__":
    unittest.main()
