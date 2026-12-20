"""DNP3 黄金帧测试：完整帧字节写死断言。

地址：主站 1、子站 10。CRC 为 CRC-16/DNP（多项式 0x3D65 反射
0xA6BC、初值 0、结果取反、小端传输），校验值 crc(b"123456789")
= 0xEA82 与 CRC 目录一致；黄金帧 CRC 另经查表法独立复核。
例：Class 1 事件轮询请求用户数据 C2 C2 01 3C 02 06
（传输头/应用控制序号 2、READ、g60v2、限定符 06），
长度 0B=5+6，控制 C4，目的 0A 00，源 01 00。
"""
import unittest

from dnp3 import frames
from dnp3.frames import (CROB_CLOSE, CROB_TRIP, Crob, FC_DIRECT_OPERATE,
                         FC_OPERATE, FC_SELECT, build_crob_request,
                         build_link_frame, class_poll, decode_analog_g30v1,
                         dnp3_crc, encode_analog_g30v1, make_control,
                         parse_link_frame, parse_objects, read_points,
                         segment_application, unwrap_frame, wrap_frame)
from dnp3.simulator import Outstation, master_frame

MASTER, OUTSTATION = 1, 10


class TestGoldenFrames(unittest.TestCase):
    def test_crc_check_value(self):
        self.assertEqual(dnp3_crc(b"123456789"), 0xEA82)

    def test_link_status_frame_no_user_data(self):
        # 纯链路帧：长度 5，控制 C9（主站请求链路状态），总长 10 字节
        frame = build_link_frame(OUTSTATION, MASTER, b"",
                                 make_control(True, True, 9))
        self.assertEqual(
            frame, bytes.fromhex("05 64 05 C9 0A 00 01 00 FE DA"))
        link = parse_link_frame(frame)
        self.assertEqual((link.dest, link.src, link.function_name),
                         (OUTSTATION, MASTER, "REQUEST_LINK_STATUS"))
        self.assertEqual(link.user_data, b"")

    def test_class1_poll_golden(self):
        frame = master_frame(class_poll((1,), seq=2), seq=2)
        self.assertEqual(frame, bytes.fromhex(
            "05 64 0B C4 0A 00 01 00 AC D1 C2 C2 01 3C 02 06 EF 80"))
        link, app = unwrap_frame(frame)
        self.assertTrue(link.from_master)
        self.assertEqual((app.function_name, app.seq), ("READ", 2))
        blocks = parse_objects(app.objects, with_data=False)
        self.assertEqual([(b.group, b.variation) for b in blocks],
                         [(60, 2)])

    def test_integrity_poll_app_bytes(self):
        # Class 0+1+2+3 = g60v1..v4，限定符 06（全部）
        self.assertEqual(
            class_poll((0, 1, 2, 3), seq=1),
            bytes.fromhex("C1 01 3C 01 06 3C 02 06 3C 03 06 3C 04 06"))

    def test_read_analog_golden(self):
        frame = master_frame(read_points(30, 1, 0, 2, seq=3), seq=3)
        self.assertEqual(frame, bytes.fromhex(
            "05 64 0D C4 0A 00 01 00 75 BA C3 C3 01 1E 01 00 00 02 12 B0"))

    def test_crob_select_golden(self):
        # SELECT 合闸出口 0：CROB 控制码 81、次数 1、时长 0、状态 0
        app = build_crob_request(FC_SELECT, 0, CROB_CLOSE, seq=4)
        self.assertEqual(app, bytes.fromhex(
            "C4 03 0C 01 17 01 00 81 01 00 00 00 00 00 00 00 00 00"))
        frame = master_frame(app, seq=4)
        self.assertEqual(frame, bytes.fromhex(
            "05 64 18 C4 0A 00 01 00 3D 3A"
            " C4 C4 03 0C 01 17 01 00 81 01 00 00 00 00 00 00"
            " 39 51"
            " 00 00 00"
            " FF FF"))   # 末块 3 字节，CRC=0xFFFF（数据全零的巧合值）

    def test_crc_blocking_over_16_bytes(self):
        user = bytes(range(40))            # 40 字节 -> 3 块 CRC
        frame = build_link_frame(OUTSTATION, MASTER, user)
        self.assertEqual(frame[2], 5 + 40)             # 长度不含 CRC
        self.assertEqual(len(frame), 10 + 40 + 2 * 3)
        self.assertEqual(parse_link_frame(frame).user_data, user)

    def test_corruption_detected(self):
        frame = bytearray(master_frame(class_poll((1,), seq=2), seq=2))
        frame[12] ^= 0xFF                              # 改用户数据
        with self.assertRaises(ValueError):
            parse_link_frame(bytes(frame))
        frame = bytearray(master_frame(class_poll((1,), seq=2), seq=2))
        frame[4] ^= 0xFF                               # 改地址（头 CRC）
        with self.assertRaises(ValueError):
            parse_link_frame(bytes(frame))
        with self.assertRaises(ValueError):
            parse_link_frame(b"\x05\x65" + bytes(8))   # 起始符错

    def test_point_codecs(self):
        raw = encode_analog_g30v1(11050)
        self.assertEqual(raw, bytes.fromhex("01 2A 2B 00 00"))
        self.assertEqual(decode_analog_g30v1(raw), (11050, 0x01))
        self.assertEqual(encode_analog_g30v1(-120),
                         bytes.fromhex("01 88 FF FF FF"))
        crob = Crob(CROB_TRIP, count=1, on_time_ms=500)
        self.assertEqual(crob.encode(), bytes.fromhex(
            "41 01 F4 01 00 00 00 00 00 00 00"))
        self.assertEqual(Crob.decode(crob.encode()), crob)

    def test_transport_segmentation(self):
        segments = segment_application(bytes(600), start_seq=0)
        self.assertEqual(len(segments), 3)             # 249+249+102
        self.assertEqual([s[0] for s in segments],
                         [0x80, 0x01, 0x42])           # FIR / 中间 / FIN+序号2
        self.assertEqual(b"".join(s[1:] for s in segments), bytes(600))


class TestSimulator(unittest.TestCase):
    def setUp(self):
        self.rtu = Outstation()

    def exchange(self, app, seq=0):
        response = self.rtu.handle(master_frame(app, seq))
        self.assertIsNotNone(response)
        return unwrap_frame(response)[1]

    def test_integrity_poll_returns_static_data(self):
        app = self.exchange(class_poll((0, 1, 2, 3), seq=1), 1)
        self.assertEqual(app.function_name, "RESPONSE")
        self.assertEqual(app.seq, 1)
        self.assertEqual(app.iin, (0x80, 0x00))        # 设备重启位
        blocks = parse_objects(app.objects, with_data=True)
        self.assertEqual([(b.group, b.variation) for b in blocks],
                         [(1, 2), (30, 1), (10, 2)])
        analog = [decode_analog_g30v1(raw)[0]
                  for _i, raw in blocks[1].points]
        self.assertEqual(analog, [11050, 523, -120])
        binary = [raw[0] for _i, raw in blocks[0].points]
        self.assertEqual(binary, [0x81, 0x01, 0x81, 0x01])

    def test_class1_event_poll_clears_queue(self):
        self.rtu.set_binary_input(1, True, cls=1)
        app = self.exchange(class_poll((1,), seq=2), 2)
        blocks = parse_objects(app.objects, with_data=True)
        self.assertEqual([(b.group, b.variation, b.points)
                          for b in blocks],
                         [(2, 1, [(1, b"\x81")])])
        app = self.exchange(class_poll((1,), seq=3), 3)   # 再读已空
        self.assertEqual(app.objects, b"")

    def test_select_before_operate(self):
        app = self.exchange(build_crob_request(
            FC_SELECT, 0, CROB_CLOSE, seq=4), 4)
        self.assertFalse(self.rtu.binary_outputs[0])      # SELECT 不动作
        status = Crob.decode(parse_objects(
            app.objects, with_data=True)[0].points[0][1]).status
        self.assertEqual(status, 0)
        self.exchange(build_crob_request(
            FC_OPERATE, 0, CROB_CLOSE, seq=5), 5)
        self.assertTrue(self.rtu.binary_outputs[0])       # OPERATE 执行

    def test_operate_without_select_rejected(self):
        app = self.exchange(build_crob_request(
            FC_OPERATE, 0, CROB_CLOSE, seq=1), 1)
        status = Crob.decode(parse_objects(
            app.objects, with_data=True)[0].points[0][1]).status
        self.assertEqual(status, 2)                       # NO_SELECT
        self.assertFalse(self.rtu.binary_outputs[0])

    def test_direct_operate_trip(self):
        self.rtu.binary_outputs[0] = True
        self.exchange(build_crob_request(
            FC_DIRECT_OPERATE, 0, CROB_TRIP, seq=6), 6)
        self.assertFalse(self.rtu.binary_outputs[0])

    def test_wrong_address_silent(self):
        frame = wrap_frame(99, MASTER, class_poll((0,), seq=1),
                           from_master=True, transport_seq=1)
        self.assertIsNone(self.rtu.handle(frame))

    def test_write_clears_restart_iin(self):
        # WRITE g80v1[0]=0x00 清 IIN1 全部位
        app = frames.build_app_request(
            frames.FC_WRITE, bytes([80, 1, 0x17, 1, 0, 0x00]), seq=7)
        reply = self.exchange(app, 7)
        self.assertEqual(reply.iin[0] & 0x80, 0)


if __name__ == "__main__":
    unittest.main()
