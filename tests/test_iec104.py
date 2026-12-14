import socket
import struct
import threading
import unittest

from iec104 import frames
from iec104.simulator import Station, _handle_conn


def hx(s):
    return bytes.fromhex(s.replace(" ", ""))


class TestFrames(unittest.TestCase):
    """用讲解中的具体报文做黄金样例。"""

    def test_startdt(self):
        self.assertEqual(frames.build_u_frame(frames.U_STARTDT_ACT),
                         hx("68 04 07 00 00 00"))
        self.assertEqual(frames.build_u_frame(frames.U_STARTDT_CON),
                         hx("68 04 0B 00 00 00"))

    def test_interrogation_frame(self):
        asdu = frames.build_asdu(frames.TYPE_INTERROGATION,
                                 frames.COT_ACTIVATION, 1,
                                 frames.obj_interrogation())
        self.assertEqual(frames.build_i_frame(0, 0, asdu),
                         hx("68 0E 00 00 00 00 64 01 06 00 01 00 00 00 00 14"))

    def test_measured_float_frame(self):
        asdu = frames.build_asdu(frames.TYPE_MEASURED_FLOAT,
                                 frames.COT_SPONTANEOUS, 1,
                                 frames.obj_measured_float(0x4001, 95.0))
        self.assertEqual(frames.build_i_frame(0, 0, asdu),
                         hx("68 12 00 00 00 00 0D 01 03 00 01 00 01 40 00 00 00 BE 42 00"))

    def test_single_point_frame(self):
        asdu = frames.build_asdu(frames.TYPE_SINGLE_POINT,
                                 frames.COT_SPONTANEOUS, 1,
                                 frames.obj_single_point(0x0001, 1))
        self.assertEqual(frames.build_i_frame(1, 1, asdu),
                         hx("68 0E 02 00 02 00 01 01 03 00 01 00 01 00 00 01"))

    def test_s_frame(self):
        self.assertEqual(frames.build_s_frame(2), hx("68 04 01 00 04 00"))

    def test_command_select_frame(self):
        asdu = frames.build_asdu(frames.TYPE_SINGLE_COMMAND,
                                 frames.COT_ACTIVATION, 1,
                                 frames.obj_single_command(0x0005, on=True, select=True))
        self.assertEqual(frames.build_i_frame(1, 2, asdu),
                         hx("68 0E 02 00 04 00 2D 01 06 00 01 00 05 00 00 81"))

    def test_parse_roundtrip(self):
        apdu = frames.parse_apdu(hx("68 0E 02 00 04 00 2D 01 06 00 01 00 05 00 00 81"))
        self.assertEqual(apdu["kind"], "I")
        self.assertEqual((apdu["n_s"], apdu["n_r"]), (1, 2))
        asdu = frames.parse_asdu(apdu["asdu"])
        self.assertEqual(asdu["type"], 45)
        self.assertEqual(asdu["cot"], 6)


class TestStation(unittest.TestCase):
    def test_full_session(self):
        station = Station()
        replies = station.handle(frames.build_u_frame(frames.U_STARTDT_ACT))
        self.assertEqual(replies, [hx("68 04 0B 00 00 00")])

        asdu = frames.build_asdu(frames.TYPE_INTERROGATION,
                                 frames.COT_ACTIVATION, 1,
                                 frames.obj_interrogation())
        replies = station.handle(frames.build_i_frame(0, 0, asdu))
        self.assertEqual(len(replies), 4)  # 确认+遥信+遥测+结束
        types = [frames.parse_asdu(frames.parse_apdu(r)["asdu"])["type"]
                 for r in replies]
        self.assertEqual(types, [100, 1, 13, 100])
        seqs = [frames.parse_apdu(r)["n_s"] for r in replies]
        self.assertEqual(seqs, [0, 1, 2, 3])

    def test_select_execute(self):
        station = Station()
        station.breaker_on = False
        for select in (True, False):
            asdu = frames.build_asdu(
                frames.TYPE_SINGLE_COMMAND, frames.COT_ACTIVATION, 1,
                frames.obj_single_command(0x0005, on=True, select=select))
            station.handle(frames.build_i_frame(0, 0, asdu))
            if select:
                self.assertFalse(station.breaker_on)  # 选择阶段不动
        self.assertTrue(station.breaker_on)  # 执行后合闸


class TestTcpEndToEnd(unittest.TestCase):
    def test_master_against_station(self):
        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        threading.Thread(
            target=lambda: _handle_conn(server.accept()[0]), daemon=True).start()
        from iec104.client import Master
        Master(port=port).run()  # 不抛异常即全流程通
        server.close()


class TestAdvancedGoldenFrames(unittest.TestCase):
    """advanced.md 中的具体报文。"""
    def _frame(self, type_id, cot, ioa, payload):
        obj = ioa.to_bytes(3, "little") + payload
        return frames.build_i_frame(0, 0, frames.build_asdu(type_id, cot, 1, obj))

    def test_normalized_half(self):
        f = self._frame(9, 3, 0x4002, (16384).to_bytes(2, "little") + b"\x00")
        self.assertEqual(f, hx("68 10 00 00 00 00 09 01 03 00 01 00 02 40 00 00 40 00"))

    def test_scaled_negative(self):
        f = self._frame(11, 3, 0x4003, (-250).to_bytes(2, "little", signed=True) + b"\x00")
        self.assertEqual(f, hx("68 10 00 00 00 00 0B 01 03 00 01 00 03 40 00 06 FF 00"))

    def test_integrated_total(self):
        f = self._frame(15, 3, 0x6001, (123456).to_bytes(4, "little") + b"\x00")
        self.assertEqual(f, hx("68 12 00 00 00 00 0F 01 03 00 01 00 01 60 00 40 E2 01 00 00"))

    def test_double_point_and_command(self):
        self.assertEqual(self._frame(3, 3, 0x0001, b"\x02"),
                         hx("68 0E 00 00 00 00 03 01 03 00 01 00 01 00 00 02"))
        self.assertEqual(self._frame(46, 6, 0x0005, b"\x82"),
                         hx("68 0E 00 00 00 00 2E 01 06 00 01 00 05 00 00 82"))


if __name__ == "__main__":
    unittest.main()
