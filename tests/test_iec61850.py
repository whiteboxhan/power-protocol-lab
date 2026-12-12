import unittest

from iec61850 import goose
from iec61850.simulator import Publisher, Subscriber


class TestGooseFrame(unittest.TestCase):
    def test_header_golden(self):
        frame = goose.build_goose_frame(
            bytes.fromhex("001B213A4C5D"), appid=1,
            gocb_ref="PROT_IED/LD0/LLN0$GO$gcbTrip",
            dat_set="PROT_IED/LD0/LLN0$dsGOOSE1",
            go_id="TripGOOSE", st_num=2, sq_num=0, values=[True])
        # 目的组播MAC | 源MAC | VLAN8100 优先级4 | EtherType 88B8 | APPID 0001
        self.assertEqual(frame[:20].hex().upper(),
                         "010CCD010001" "001B213A4C5D" "8100" "8000" "88B8" "0001")

    def test_roundtrip(self):
        frame = goose.build_goose_frame(
            bytes.fromhex("001B213A4C5D"), appid=0x1001,
            gocb_ref="PROT_IED/LD0/LLN0$GO$gcbTrip",
            dat_set="PROT_IED/LD0/LLN0$dsGOOSE1",
            go_id="TripGOOSE", st_num=5, sq_num=3, values=[True, False])
        msg = goose.parse_goose_frame(frame)
        self.assertEqual(msg["appid"], 0x1001)
        self.assertEqual(msg["vlan_priority"], 4)
        self.assertEqual((msg["st_num"], msg["sq_num"]), (5, 3))
        self.assertEqual(msg["values"], [True, False])
        self.assertEqual(msg["go_id"], "TripGOOSE")

    def test_reject_non_goose(self):
        frame = bytearray(goose.build_goose_frame(
            bytes.fromhex("001B213A4C5D"), appid=1, gocb_ref="a",
            dat_set="b", go_id="c", st_num=1, sq_num=0, values=[False]))
        frame[16:18] = b"\x08\x00"  # 改成 IP 的 EtherType
        with self.assertRaises(ValueError):
            goose.parse_goose_frame(bytes(frame))


class TestPubSub(unittest.TestCase):
    def test_trip_flow(self):
        pub, sub = Publisher(), Subscriber()
        sub.receive(pub.retransmit())  # 首帧同步
        self.assertIn("重发", sub.receive(pub.retransmit()))
        self.assertFalse(sub.breaker_tripped)
        self.assertIn("跳闸", sub.receive(pub.set_trip(True)))
        self.assertTrue(sub.breaker_tripped)
        # 重发不重复执行
        self.assertIn("忽略", sub.receive(pub.retransmit()))

    def test_st_num_only_on_change(self):
        pub = Publisher()
        pub.set_trip(True)
        st = pub.st_num
        pub.set_trip(True)  # 无变化
        self.assertEqual(pub.st_num, st)


if __name__ == "__main__":
    unittest.main()
