"""DLMS/COSEM 黄金帧测试：完整帧字节手工算好后写死断言。

CRC-16/X25 校验值 "123456789" -> 0x906E（标准 check 值）。
SNRM：7E A007（长 7）03（服务器 1）21（客户机 16）93（SNRM）
FCS 为 A0 07 03 21 93 的 CRC 低字节在前 = 0F 01。
GET 电量 APDU：C0 01 C1（调用号）0003（Register 类）
01 00 01 08 00 FF（OBIS 1.0.1.8.0.255）02（属性）00（无选择）。
"""
import unittest

from dlms.frames import (AXDR_ARRAY, AXDR_DATE_TIME,
                         AXDR_DOUBLE_LONG_UNSIGNED, AXDR_ENUM, AXDR_LONG,
                         AXDR_OCTET_STRING, AXDR_STRUCTURE,
                         AXDR_VISIBLE_STRING, CLASS_CLOCK,
                         CLASS_DISCONNECT_CONTROL, CLASS_REGISTER,
                         CLIENT_PUBLIC, OBIS_ACTIVE_ENERGY_IMPORT, OBIS_CLOCK,
                         OBIS_VOLTAGE_L1, RESULT_OBJECT_UNDEFINED,
                         RESULT_READ_WRITE_DENIED, build_action_request,
                         build_get_error_response, build_get_request,
                         build_get_response, build_set_request, build_snrm,
                         build_ua, crc16_x25, decode_axdr,
                         decode_hdlc_address, decode_obis, encode_axdr,
                         encode_date_time, encode_hdlc_address, encode_obis,
                         format_obis, parse_get_response, parse_hdlc_frame,
                         parse_service_request, unwrap_apdu, wrap_apdu)
from dlms.simulator import DlmsMeterSimulator


class TestGoldenFrames(unittest.TestCase):
    def test_crc_check_value(self):
        self.assertEqual(crc16_x25(b"123456789"), 0x906E)

    def test_snrm_ua(self):
        self.assertEqual(build_snrm(),
                         bytes.fromhex("7E A0 07 03 21 93 0F 01 7E"))
        self.assertEqual(build_ua(),
                         bytes.fromhex("7E A0 07 21 03 73 01 40 7E"))
        frame = parse_hdlc_frame(build_snrm())
        self.assertEqual((frame.destination, frame.source, frame.control),
                         (1, 16, 0x93))

    def test_hdlc_address(self):
        self.assertEqual(encode_hdlc_address(16), b"\x21")
        self.assertEqual(encode_hdlc_address(1), b"\x03")
        self.assertEqual(encode_hdlc_address(0x0065, 2),
                         bytes.fromhex("00 CB"))
        self.assertEqual(decode_hdlc_address(bytes.fromhex("00 CB")),
                         (0x0065, 2))

    def test_get_request_apdu(self):
        self.assertEqual(
            build_get_request(CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT),
            bytes.fromhex("C0 01 C1 00 03 01 00 01 08 00 FF 02 00"))

    def test_get_response_apdu(self):
        apdu = bytes.fromhex("C4 01 C1 00 06 00 01 E2 40")
        self.assertEqual(build_get_response(AXDR_DOUBLE_LONG_UNSIGNED,
                                            123456), apdu)
        self.assertEqual(parse_get_response(apdu),
                         (1, AXDR_DOUBLE_LONG_UNSIGNED, 123456))

    def test_hdlc_get_roundtrip_golden(self):
        request = wrap_apdu(
            build_get_request(CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT),
            1, CLIENT_PUBLIC)
        self.assertEqual(request, bytes.fromhex(
            "7E A0 19 03 21 10 7F DA E6 E6 00 "
            "C0 01 C1 00 03 01 00 01 08 00 FF 02 00 32 68 7E"))
        meter = DlmsMeterSimulator()
        meter.handle(build_snrm())
        self.assertEqual(meter.handle(request), bytes.fromhex(
            "7E A0 15 21 03 30 49 CA E6 E7 00 "
            "C4 01 C1 00 06 00 01 E2 40 8C DA 7E"))

    def test_fcs_error(self):
        frame = bytearray(build_snrm())
        frame[-2] ^= 0xFF
        with self.assertRaises(ValueError):
            parse_hdlc_frame(bytes(frame))

    def test_obis(self):
        self.assertEqual(encode_obis("1.0.1.8.0.255"),
                         bytes([1, 0, 1, 8, 0, 255]))
        self.assertEqual(decode_obis(bytes([1, 0, 32, 7, 0, 255])),
                         OBIS_VOLTAGE_L1)
        self.assertEqual(format_obis(OBIS_CLOCK), "0.0.1.0.0.255")


class TestAxdr(unittest.TestCase):
    def test_scaler_unit_structure(self):
        raw = bytes.fromhex("02 02 0F FE 16 1E")
        self.assertEqual(encode_axdr(AXDR_STRUCTURE,
                                     [(15, -2), (AXDR_ENUM, 30)]), raw)
        tag, value, _ = decode_axdr(raw)
        self.assertEqual((tag, value),
                         (AXDR_STRUCTURE, [(15, -2), (AXDR_ENUM, 30)]))

    def test_string_and_array(self):
        self.assertEqual(encode_axdr(AXDR_VISIBLE_STRING, "DLMS"),
                         bytes.fromhex("0A 04 44 4C 4D 53"))
        tag, value, _ = decode_axdr(encode_axdr(
            AXDR_ARRAY, [(17, 1), (17, 2)]))  # 17 = unsigned
        self.assertEqual((tag, value), (AXDR_ARRAY, [(17, 1), (17, 2)]))

    def test_long_length(self):
        # 200 字节 octet-string：长度 0x81 0xC8
        raw = encode_axdr(AXDR_OCTET_STRING, bytes(200))
        self.assertEqual(raw[:3], bytes.fromhex("09 81 C8"))
        self.assertEqual(decode_axdr(raw)[1], bytes(200))

    def test_signed_and_datetime(self):
        self.assertEqual(encode_axdr(AXDR_LONG, -1),
                         bytes.fromhex("10 FF FF"))
        raw = encode_axdr(AXDR_DATE_TIME,
                          encode_date_time(2026, 12, 20, 14, 35, 0))
        self.assertEqual(raw, bytes.fromhex(
            "19 07 EA 0C 14 FF 0E 23 00 00 80 00 FF"))


class TestSimulator(unittest.TestCase):
    def test_get_energy_and_scaler(self):
        meter = DlmsMeterSimulator()
        _i, _t, value = parse_get_response(meter.handle_apdu(
            build_get_request(CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT)))
        _i, _t, scaler = parse_get_response(meter.handle_apdu(
            build_get_request(CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT, 3)))
        self.assertEqual(value, 123456)
        self.assertEqual(scaler, [(15, -2), (AXDR_ENUM, 30)])
        self.assertEqual(value * 10 ** scaler[0][1], 1234.56)  # Wh

    def test_get_unknown_object(self):
        meter = DlmsMeterSimulator()
        response = meter.handle_apdu(
            build_get_request(CLASS_REGISTER, (1, 0, 99, 8, 0, 255)))
        self.assertEqual(response,
                         build_get_error_response(RESULT_OBJECT_UNDEFINED))
        with self.assertRaises(RuntimeError):
            parse_get_response(response)

    def test_set_clock_and_denied(self):
        meter = DlmsMeterSimulator()
        new_time = encode_date_time(2027, 1, 1, 0, 0, 0)
        response = meter.handle_apdu(build_set_request(
            CLASS_CLOCK, OBIS_CLOCK, 2, AXDR_DATE_TIME, new_time))
        self.assertEqual(response, bytes.fromhex("C5 01 C1 00"))
        _i, _t, value = parse_get_response(meter.handle_apdu(
            build_get_request(CLASS_CLOCK, OBIS_CLOCK)))
        self.assertEqual(value, new_time)
        denied = meter.handle_apdu(build_set_request(
            CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT, 2,
            AXDR_DOUBLE_LONG_UNSIGNED, 0))
        self.assertEqual(denied[3], RESULT_READ_WRITE_DENIED)

    def test_action_disconnect(self):
        meter = DlmsMeterSimulator()
        request = build_action_request(CLASS_DISCONNECT_CONTROL,
                                       (0, 0, 96, 3, 10, 255), 1)
        self.assertEqual(request, bytes.fromhex(
            "C3 01 C1 00 46 00 00 60 03 0A FF 01 00"))
        self.assertEqual(meter.handle_apdu(request),
                         bytes.fromhex("C7 01 C1 00 00"))
        _i, _t, state = parse_get_response(meter.handle_apdu(
            build_get_request(CLASS_DISCONNECT_CONTROL,
                              (0, 0, 96, 3, 10, 255))))
        self.assertFalse(state)

    def test_wrong_address_silent(self):
        meter = DlmsMeterSimulator()
        frame = wrap_apdu(build_get_request(CLASS_REGISTER,
                                            OBIS_ACTIVE_ENERGY_IMPORT),
                          99, CLIENT_PUBLIC)
        self.assertIsNone(meter.handle(frame))

    def test_parse_service_request(self):
        req = parse_service_request(
            build_get_request(CLASS_REGISTER, OBIS_VOLTAGE_L1))
        self.assertEqual((req.class_id, req.obis, req.attribute),
                         (CLASS_REGISTER, OBIS_VOLTAGE_L1, 2))
        frame = parse_hdlc_frame(wrap_apdu(
            build_get_request(CLASS_REGISTER, OBIS_VOLTAGE_L1),
            1, CLIENT_PUBLIC))
        self.assertTrue(frame.is_information)
        self.assertEqual(unwrap_apdu(frame)[:1], b"\xc0")


if __name__ == "__main__":
    unittest.main()
