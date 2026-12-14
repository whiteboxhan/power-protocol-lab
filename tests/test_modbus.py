import socket
import struct
import threading
import unittest

from modbus import frames
from modbus.client import ModbusTcpClient
from modbus.simulator import InverterSlave, _handle_conn


class TestFrames(unittest.TestCase):
    def test_crc_known_value(self):
        # 经典样例：01 03 00 00 00 0A 的 CRC 为 0xCDC5，线上低字节在前 C5 CD
        frame = frames.build_rtu_frame(1, frames.pdu_read_registers(0x03, 0, 10))
        self.assertEqual(frame.hex(), "01030000000ac5cd")

    def test_rtu_roundtrip(self):
        pdu = frames.pdu_write_single(5, 80)
        slave, parsed = frames.parse_rtu_frame(frames.build_rtu_frame(7, pdu))
        self.assertEqual(slave, 7)
        self.assertEqual(parsed, pdu)

    def test_rtu_bad_crc(self):
        frame = bytearray(frames.build_rtu_frame(1, frames.pdu_read_registers(0x03, 0, 1)))
        frame[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            frames.parse_rtu_frame(bytes(frame))

    def test_tcp_roundtrip(self):
        pdu = frames.pdu_read_registers(0x03, 0, 6)
        tid, unit, parsed = frames.parse_tcp_frame(frames.build_tcp_frame(42, 1, pdu))
        self.assertEqual((tid, unit, parsed), (42, 1, pdu))


class TestSlave(unittest.TestCase):
    def setUp(self):
        self.slave = InverterSlave()

    def test_read_holding(self):
        resp = self.slave.handle_pdu(frames.pdu_read_registers(0x03, 0, 6))
        self.assertEqual(frames.parse_read_response(resp), [7500, 1250, 950, 4321, 1, 100])

    def test_write_single_then_read(self):
        self.slave.handle_pdu(frames.pdu_write_single(5, 80))
        resp = self.slave.handle_pdu(frames.pdu_read_registers(0x03, 5, 1))
        self.assertEqual(frames.parse_read_response(resp), [80])

    def test_illegal_address_exception(self):
        resp = self.slave.handle_pdu(frames.pdu_read_registers(0x03, 100, 1))
        self.assertEqual(resp, bytes([0x83, frames.EX_ILLEGAL_ADDRESS]))

    def test_illegal_function_exception(self):
        resp = self.slave.handle_pdu(bytes([0x11, 0, 0, 0, 1]))
        self.assertEqual(resp, bytes([0x91, frames.EX_ILLEGAL_FUNCTION]))


class TestTcpEndToEnd(unittest.TestCase):
    def test_client_against_simulator(self):
        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        slave = InverterSlave()
        thread = threading.Thread(
            target=lambda: _handle_conn(server.accept()[0], slave), daemon=True)
        thread.start()
        client = ModbusTcpClient(port=port)
        self.assertEqual(client.read_holding(0, 2), [7500, 1250])
        client.write_single(5, 60)
        self.assertEqual(client.read_holding(5, 1), [60])
        server.close()


class TestExceptionGoldenFrame(unittest.TestCase):
    def test_illegal_address_golden(self):
        # 读不存在的寄存器 0x2710 -> 异常帧 01 83 02 C0 F1
        request = frames.build_rtu_frame(
            1, frames.pdu_read_registers(0x03, 0x2710, 2))
        self.assertEqual(request.hex().upper(), "010327100002CF7A")
        response = frames.build_rtu_frame(1, frames.pdu_exception(0x03, 0x02))
        self.assertEqual(response.hex().upper(), "018302C0F1")
        slave, pdu = frames.parse_rtu_frame(response)
        self.assertEqual(slave, 1)
        self.assertEqual(pdu, bytes([0x83, 0x02]))


class TestAdvancedGoldenFrames(unittest.TestCase):
    def test_coil_on_is_ff00(self):
        frame = frames.build_rtu_frame(1, bytes([5, 0, 3, 0xFF, 0x00]))
        self.assertEqual(frame.hex().upper(), "01050003FF007C3A")

    def test_write_float95_abcd(self):
        frame = frames.build_rtu_frame(1, frames.pdu_write_multiple(10, [0x42BE, 0x0000]))
        self.assertEqual(frame.hex().upper(), "0110000A00020442BE0000078C")

    def test_broadcast_write(self):
        frame = frames.build_rtu_frame(0, frames.pdu_write_single(5, 60))
        self.assertEqual(frame.hex().upper(), "00060005003C980B")

    def test_mbap_header(self):
        frame = frames.build_tcp_frame(1, 1, frames.pdu_read_registers(3, 0, 2))
        self.assertEqual(frame.hex().upper(), "000100000006010300000002")


if __name__ == "__main__":
    unittest.main()
