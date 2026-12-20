import unittest

from canbus.frames import (arbitration_winner, build_frame, crc15, heartbeat,
                           nmt_command, parse_cob_id, parse_frame,
                           parse_heartbeat, parse_sdo, sdo_download_request,
                           sdo_upload_request, sdo_upload_response, stuff_bits)
from canbus.simulator import BmsNode


class TestCanFrame(unittest.TestCase):
    def test_golden_frame(self):
        # 标准帧 ID=0x123, 数据 11 22，CRC15 手工验算 = 0x04B7
        f = build_frame(0x123, bytes([0x11, 0x22]))
        self.assertEqual(f["crc"], 0x04B7)
        self.assertEqual("".join(map(str, f["bits"])),
                         "0001001000110000011000010001001000100000110010110111"
                         "1111111111")

    def test_all_zero_frame_stuffing(self):
        # ID=0 DLC=0：34 个 0 位（含 CRC），每 5 个 0 插一个 1
        f = build_frame(0x000)
        self.assertEqual(f["crc"], 0)
        self.assertEqual("".join(map(str, f["bits"])),
                         "0000010000010000010000010000010000010000"
                         "1111111111")

    def test_stuff_bits(self):
        self.assertEqual(stuff_bits([0] * 10), [0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1])
        self.assertEqual(stuff_bits([1, 0, 1, 0]), [1, 0, 1, 0])

    def test_parse_roundtrip_extended(self):
        f = build_frame(0x18FF50E5, bytes([0xDE, 0xAD, 0xBE, 0xEF]), extended=True)
        p = parse_frame(f["bits"])
        self.assertEqual((p["id"], p["extended"], p["data"]),
                         (0x18FF50E5, True, bytes([0xDE, 0xAD, 0xBE, 0xEF])))

    def test_crc_error_detected(self):
        f = build_frame(0x123, bytes([0x11, 0x22]))
        bits = list(f["bits"])
        bits[20] ^= 1
        with self.assertRaises(ValueError):
            parse_frame(bits)

    def test_arbitration(self):
        # ID 越小优先级越高：0x080(NMT类) 赢 0x185(TPDO1) 赢 0x605(SDO)
        self.assertEqual(arbitration_winner([0x605, 0x185, 0x080]), 0x080)


class TestCanopen(unittest.TestCase):
    def test_cob_id(self):
        self.assertEqual(parse_cob_id(0x185),
                         {"function": "TPDO1", "function_code": 0x3, "node_id": 5})
        self.assertEqual(parse_cob_id(0x605)["function"], "SDO请求")

    def test_sdo_upload(self):
        cob, data = sdo_upload_request(5, 0x2000, 0)
        self.assertEqual((cob, data), (0x605, bytes.fromhex("40 00 20 00 00 00 00 00")))
        cob, data = sdo_upload_response(5, 0x2000, 0, 856, 2)
        self.assertEqual((cob, data), (0x585, bytes.fromhex("4B 00 20 00 58 03 00 00")))
        parsed = parse_sdo(data)
        self.assertEqual((parsed["type"], parsed["index"], parsed["value"], parsed["size"]),
                         ("上传应答", 0x2000, 856, 2))

    def test_sdo_download(self):
        cob, data = sdo_download_request(5, 0x1017, 0, 1000, 2)
        self.assertEqual(data, bytes.fromhex("2B 17 10 00 E8 03 00 00"))

    def test_nmt_and_heartbeat(self):
        self.assertEqual(nmt_command(0x01, 5), (0x000, bytes([0x01, 0x05])))
        cob, data = heartbeat(5, 0x05)
        self.assertEqual((cob, data), (0x705, bytes([0x05])))
        self.assertEqual(parse_heartbeat(cob, data),
                         {"node_id": 5, "state": "Operational"})


class TestBmsSimulator(unittest.TestCase):
    def test_tpdo1_content(self):
        # SOC 85.6% / 768.0V / -125.0A，小端
        cob, data = BmsNode().tpdo1()
        self.assertEqual((cob, data), (0x185, bytes.fromhex("58 03 00 1E 1E FB")))

    def test_nmt_state_and_sdo(self):
        bms = BmsNode()
        self.assertEqual(parse_heartbeat(*bms.heartbeat_frame())["state"],
                         "Pre-operational")
        bms.handle_nmt(bytes([0x01, 0x05]))
        self.assertEqual(parse_heartbeat(*bms.heartbeat_frame())["state"],
                         "Operational")
        _, req = sdo_upload_request(5, 0x2001, 0)
        resp = parse_sdo(bms.handle_sdo(req)[1])
        self.assertEqual(resp["value"], 7680)
        _, req = sdo_upload_request(5, 0x9999, 0)
        self.assertEqual(parse_sdo(bms.handle_sdo(req)[1])["type"], "中止")


if __name__ == "__main__":
    unittest.main()
