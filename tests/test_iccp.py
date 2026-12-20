"""ICCP/TASE.2 黄金报文测试：字节手工算好后写死断言。

简化报文头：版本 01 | 块 01 | 服务码 | 调用号(2B大端) | 条目数(2B大端)。
读请求 GEN.P：01 01 01 0001 0001 | 05 "GEN.P" 00（00=只报名字）。
模拟量 100.0 的 float32 大端为 42 C8 00 00。
质量「可疑+状态估计+异常」= 2 + (3<<2) + (1<<4) = 0x1E。
时标 1700000000 = 0x6553F100。
"""
import unittest

from iccp.frames import (ERR_ACCESS_DENIED, ERR_UNKNOWN_POINT, SVC_ERROR,
                         SVC_READ_RESPONSE, SVC_REPORT, BilateralTable,
                         CurrentSource, DataSet, DataValue, Entry, Quality,
                         StatusState, Validity, build_define_dataset,
                         build_message, build_read_request,
                         build_write_request, decode_value, parse_message)
from iccp.simulator import make_north_center


class TestGoldenMessages(unittest.TestCase):
    def test_read_request(self):
        self.assertEqual(build_read_request(1, ["GEN.P"]),
                         bytes.fromhex("01 01 01 00 01 00 01 "
                                       "05 47 45 4E 2E 50 00"))

    def test_analog_value_encoding(self):
        # 类型01 + float32(100.0)=42C80000 + 质量00 + 时标00000000
        self.assertEqual(DataValue.analog(100.0).encode(),
                         bytes.fromhex("01 42 C8 00 00 00 00 00 00 00"))

    def test_status_value_encoding_with_quality(self):
        quality = Quality(Validity.SUSPECT, CurrentSource.ESTIMATED,
                          abnormal=True)
        self.assertEqual(quality.encode(), 0x1E)
        value = DataValue.status(StatusState.ON, quality, 1_700_000_000)
        # 类型02 + 状态01 + 质量1E + 时标 6553F100
        self.assertEqual(value.encode(),
                         bytes.fromhex("02 01 1E 65 53 F1 00"))
        decoded, offset = decode_value(value.encode())
        self.assertEqual(offset, 7)
        self.assertEqual(decoded, value)

    def test_report_message_roundtrip(self):
        raw = build_message(SVC_REPORT, 100,
                            [Entry("GEN.P", DataValue.analog(350.5))])
        msg = parse_message(raw)
        self.assertEqual((msg.service, msg.invoke_id, msg.block),
                         (SVC_REPORT, 100, 1))
        self.assertEqual(msg.entries[0].name, "GEN.P")
        self.assertEqual(msg.entries[0].value.value, 350.5)

    def test_parse_rejects_bad_version_and_trailing(self):
        raw = bytearray(build_read_request(1, ["GEN.P"]))
        raw[0] = 0x02
        with self.assertRaises(ValueError):
            parse_message(bytes(raw))
        with self.assertRaises(ValueError):
            parse_message(build_read_request(1, ["GEN.P"]) + b"\x00")


class TestBilateralTableAndDataSet(unittest.TestCase):
    def test_negotiate_blocks_intersection(self):
        a = BilateralTable("甲", "乙", version=3,
                           supported_blocks=frozenset({1, 2, 5}))
        b = BilateralTable("乙", "甲", version=3,
                           supported_blocks=frozenset({1, 2}))
        self.assertEqual(a.negotiate_blocks(b), {1, 2})

    def test_negotiate_version_mismatch(self):
        a = BilateralTable("甲", "乙", version=3)
        b = BilateralTable("乙", "甲", version=2)
        with self.assertRaises(ValueError):
            a.negotiate_blocks(b)

    def test_dataset_deadband(self):
        dataset = DataSet("DS", ["GEN.P"], deadband=1.0)
        old = DataValue.analog(350.5)
        self.assertFalse(dataset.should_report(old, DataValue.analog(351.0)))
        self.assertTrue(dataset.should_report(old, DataValue.analog(355.0)))
        # 质量变化即使值不变也上送
        held = DataValue.analog(350.5, Quality(Validity.HELD))
        self.assertTrue(dataset.should_report(old, held))
        # 状态变化上送
        self.assertTrue(dataset.should_report(
            DataValue.status(StatusState.ON),
            DataValue.status(StatusState.OFF)))


class TestSimulator(unittest.TestCase):
    def setUp(self):
        self.north = make_north_center()

    def test_read_authorized_points(self):
        msg = parse_message(self.north.handle(
            build_read_request(1, ["GEN.P", "TIE.P"])))
        self.assertEqual(msg.service, SVC_READ_RESPONSE)
        values = {e.name: e.value.value for e in msg.entries}
        self.assertEqual(values, {"GEN.P": 350.5, "TIE.P": -120.25})

    def test_read_unauthorized_denied(self):
        msg = parse_message(self.north.handle(
            build_read_request(2, ["SECRET.P"])))
        self.assertEqual(msg.service, SVC_ERROR)
        self.assertEqual(msg.error_code, ERR_ACCESS_DENIED)

    def test_read_unknown_point(self):
        msg = parse_message(self.north.handle(
            build_read_request(3, ["NOPE.P"])))
        self.assertEqual(msg.error_code, ERR_UNKNOWN_POINT)

    def test_dataset_report_by_exception(self):
        dataset = DataSet("DS_TIE", ["GEN.P", "TIE.P", "BRK.ST"],
                          deadband=1.0)
        self.north.handle(build_define_dataset(4, dataset))
        self.north.datasets["DS_TIE"].deadband = 1.0
        full = parse_message(self.north.build_report("DS_TIE"))
        self.assertEqual(len(full.entries), 3)
        # 小幅波动未越死区：无变位上送
        self.north.points["GEN.P"] = DataValue.analog(351.0)
        self.assertIsNone(self.north.build_report("DS_TIE",
                                                  only_changed=True))
        # 越死区：只上送变化点
        self.north.points["GEN.P"] = DataValue.analog(355.0)
        changed = parse_message(self.north.build_report(
            "DS_TIE", only_changed=True))
        self.assertEqual([e.name for e in changed.entries], ["GEN.P"])
        self.assertEqual(changed.entries[0].value.value, 355.0)

    def test_remote_control_links_status(self):
        self.north.handle(build_write_request(
            5, {"BRK.CTL": DataValue.control(0)}))
        msg = parse_message(self.north.handle(
            build_read_request(6, ["BRK.ST"])))
        self.assertEqual(msg.entries[0].value.value, StatusState.OFF)

    def test_write_setpoint_and_denied_control(self):
        # GEN.PSET 授权可写设定值
        self.north.handle(build_write_request(
            7, {"GEN.PSET": DataValue.setpoint(320.0)}))
        self.assertEqual(self.north.points["GEN.PSET"].value, 320.0)
        # GEN.P 只授权读，写设定被拒且原值不变
        msg = parse_message(self.north.handle(build_write_request(
            8, {"GEN.P": DataValue.setpoint(1.0)})))
        self.assertEqual(msg.error_code, ERR_ACCESS_DENIED)
        self.assertEqual(self.north.points["GEN.P"].value, 350.5)


if __name__ == "__main__":
    unittest.main()
