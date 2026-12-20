"""DL/T 698.45 黄金帧测试。

通配读通信地址帧采用公开示例逐字节断言，用于同时锁定长度域、
地址特征、HCS/FCS 的 CRC-16/X25 算法与小端放置方式。
"""
import unittest
from datetime import datetime

from dlt698.frames import (ADDRESS_WILDCARD, OAD, bcd_address, build_frame,
                           build_get_request, crc16_x25, decode_data,
                           encode_data, parse_frame, parse_get_response)
from dlt698.simulator import MeterSimulator

ADDR = bcd_address("123456789012")


class TestGoldenFrames(unittest.TestCase):
    def test_wildcard_read_address_frame(self):
        frame = bytes.fromhex(
            "68 17 00 43 45 AA AA AA AA AA AA 00 5B 4F "
            "05 01 01 40 01 02 00 00 C6 07 16")
        self.assertEqual(
            build_frame(bytes.fromhex("05 01 01 40 01 02 00 00"),
                        b"\xAA" * 6, address_type=ADDRESS_WILDCARD),
            frame)
        parsed = parse_frame(frame)
        self.assertEqual(parsed.length, 23)
        self.assertEqual(parsed.control, 0x43)
        self.assertEqual(parsed.address_type, ADDRESS_WILDCARD)
        self.assertEqual(parsed.server_address, b"\xAA" * 6)
        self.assertEqual(parsed.apdu.hex().upper(), "0501014001020000")

    def test_get_energy_request(self):
        self.assertEqual(
            build_get_request(ADDR, OAD(0x0010, 2, 1)),
            bytes.fromhex(
                "68 17 00 43 05 12 90 78 56 34 12 00 A3 2E "
                "05 01 01 00 10 02 01 00 26 00 16"))

    def test_get_energy_response(self):
        frame = bytes.fromhex(
            "68 1E 00 C3 05 12 90 78 56 34 12 00 4F 03 "
            "85 01 01 00 10 02 01 01 06 00 01 E2 40 00 00 F7 D1 16")
        response = parse_get_response(frame)
        self.assertEqual(response.piid, 1)
        self.assertEqual(response.oad, OAD(0x0010, 2, 1))
        # 原始值 123456，电能量换算 -2，即 1234.56 kWh。
        self.assertEqual(response.value, ("double-long-unsigned", 123456))
        self.assertIsNone(response.dar)

    def test_hcs_and_fcs_errors(self):
        frame = bytearray(build_get_request(ADDR, OAD(0x0010, 2, 1)))
        bad_hcs = bytearray(frame)
        bad_hcs[12] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "HCS"):
            parse_frame(bytes(bad_hcs))
        bad_fcs = bytearray(frame)
        bad_fcs[-3] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "FCS"):
            parse_frame(bytes(bad_fcs))

    def test_crc_known_value(self):
        # CRC-16/X25 对 ASCII "123456789" 的标准校验值为 0x906E。
        self.assertEqual(crc16_x25(b"123456789"), 0x906E)


class TestOADAndData(unittest.TestCase):
    def test_oad_roundtrip(self):
        oad = OAD.from_hex("2000-02-01")
        self.assertEqual((oad.oi, oad.attribute_number, oad.feature, oad.index),
                         (0x2000, 2, 0, 1))
        self.assertEqual(oad.encode(), bytes.fromhex("20 00 02 01"))
        self.assertEqual(OAD.decode(oad.encode()), oad)
        self.assertEqual(str(oad), "20000201")

    def test_axdr_scalar_types(self):
        cases = [
            (("unsigned", 0xAB), "11 AB"),
            (("long-unsigned", 2212), "12 08 A4"),
            (("double-long-unsigned", 123456), "06 00 01 E2 40"),
            (("enum", 3), "16 03"),
            (("visible-string", "OK"), "0A 02 4F 4B"),
            (("octet-string", b"\x01\x02"), "09 02 01 02"),
            (("datetime", datetime(2026, 12, 20, 14, 42, 52)),
             "1C 07 EA 0C 14 0E 2A 34"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                encoded = encode_data(value)
                self.assertEqual(encoded, bytes.fromhex(expected))
                decoded, offset = decode_data(encoded)
                expected_type = "date_time_s" if value[0] == "datetime" else value[0]
                self.assertEqual(decoded, (expected_type, value[1]))
                self.assertEqual(offset, len(encoded))

    def test_axdr_long_length(self):
        value = ("octet-string", bytes(range(128)))
        encoded = encode_data(value)
        self.assertEqual(encoded[:3], bytes.fromhex("09 81 80"))
        self.assertEqual(decode_data(encoded)[0], value)


class TestSimulator(unittest.TestCase):
    def test_read_voltage_element(self):
        meter = MeterSimulator()
        response = meter.handle(build_get_request(ADDR, OAD(0x2000, 2, 1)))
        self.assertEqual(
            response,
            bytes.fromhex(
                "68 1C 00 C3 05 12 90 78 56 34 12 00 6D A8 "
                "85 01 01 20 00 02 01 01 12 08 A4 00 00 70 2E 16"))
        self.assertEqual(parse_get_response(response).value,
                         ("long-unsigned", 2212))

    def test_read_whole_array_and_current(self):
        meter = MeterSimulator()
        voltage = parse_get_response(
            meter.handle(build_get_request(ADDR, OAD(0x2000, 2, 0))))
        self.assertEqual(voltage.value[0], "array")
        self.assertEqual([item[1] for item in voltage.value[1]],
                         [2212, 2208, 2215])
        current = parse_get_response(
            meter.handle(build_get_request(ADDR, OAD(0x2001, 2, 1))))
        self.assertEqual(current.value, ("double-long", 1250))

    def test_wrong_address_silent_and_wildcard_answers(self):
        meter = MeterSimulator()
        wrong = build_get_request(bcd_address("000000000001"), OAD(0x0010, 2, 1))
        self.assertIsNone(meter.handle(wrong))
        wildcard = build_get_request(b"\xAA" * 6, OAD(0x4001, 2, 0),
                                     address_type=ADDRESS_WILDCARD)
        response = meter.handle(wildcard)
        self.assertEqual(parse_frame(response).server_address, ADDR)
        self.assertEqual(parse_get_response(response).value,
                         ("octet-string", ADDR))

    def test_unknown_oad_returns_dar(self):
        meter = MeterSimulator()
        response = parse_get_response(
            meter.handle(build_get_request(ADDR, OAD(0x9999, 2, 0))))
        self.assertIsNone(response.value)
        self.assertEqual(response.dar, 4)  # 对象未定义


if __name__ == "__main__":
    unittest.main()
