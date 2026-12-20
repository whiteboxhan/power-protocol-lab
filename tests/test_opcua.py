"""OPC UA 黄金帧测试：完整消息字节手工算好后写死断言。

Hello：48 45 4C 46 = "HELF"，总长 0x38=56（小端），协议版本 0，
收/发缓冲 0xFFFF，最大消息/分块 0，URL 长度 0x18=24 + ASCII。
Read 服务 NodeId 631=0x0277 四字节形式：01 00 77 02。
Variant Double 86.5：掩码 0B + IEEE754 小端 00..A0 55 40。
"""
import unittest
from datetime import datetime, timezone

from opcua.frames import (ATTR_BROWSE_NAME, ATTR_VALUE,
                         SERVICE_READ_REQUEST, STATUS_BAD_NODE_ID_UNKNOWN,
                         STATUS_BAD_NOT_WRITABLE, STATUS_BAD_TYPE_MISMATCH,
                         STATUS_GOOD, VT_BOOLEAN, VT_DOUBLE, VT_INT32,
                         VT_QUALIFIED_NAME, VT_STRING, VT_UINT32, NodeId,
                         build_acknowledge, build_hello,
                         build_open_secure_channel_request,
                         build_read_request_body, build_write_request_body,
                         datetime_to_ticks, decode_node_id, decode_string,
                         decode_variant, encode_node_id, encode_string,
                         encode_variant, parse_acknowledge, parse_hello,
                         parse_message_header, parse_read_request_body,
                         parse_read_response_body, parse_service_message,
                         parse_write_request_body, parse_write_response_body,
                         ticks_to_datetime, wrap_service_message)
from opcua.simulator import (NODE_CYCLE_COUNT, NODE_RUNNING, NODE_SETPOINT,
                             NODE_TEMPERATURE, OpcUaServerSimulator)

HELLO_GOLDEN = bytes.fromhex(
    "48 45 4C 46 38 00 00 00 00 00 00 00 FF FF 00 00 FF FF 00 00 "
    "00 00 00 00 00 00 00 00 18 00 00 00 "
    "6F 70 63 2E 74 63 70 3A 2F 2F 6C 6F 63 61 6C 68 6F 73 74 3A 34 38 34 30")


class TestGoldenMessages(unittest.TestCase):
    def test_hello(self):
        self.assertEqual(build_hello("opc.tcp://localhost:4840"),
                         HELLO_GOLDEN)
        hello = parse_hello(HELLO_GOLDEN)
        self.assertEqual(hello["endpoint_url"], "opc.tcp://localhost:4840")
        self.assertEqual(hello["receive_buffer"], 65535)

    def test_acknowledge(self):
        ack = bytes.fromhex(
            "41 43 4B 46 1C 00 00 00 00 00 00 00 FF FF 00 00 "
            "FF FF 00 00 00 00 00 00 00 00 00 00")
        self.assertEqual(build_acknowledge(), ack)
        self.assertEqual(parse_acknowledge(ack)["send_buffer"], 65535)

    def test_message_header(self):
        self.assertEqual(parse_message_header(HELLO_GOLDEN),
                         (b"HEL", b"F", 56))

    def test_open_secure_channel_request(self):
        message = build_open_secure_channel_request()
        info = parse_service_message(message)
        self.assertEqual(info["type"], b"OPN")
        self.assertEqual(info["channel_id"], 0)
        service, _ = decode_node_id(message, info["offset"])
        self.assertEqual(service, NodeId(0, 446))
        # 安全策略 URI 在通道号之后
        policy, _ = decode_string(message, 12)
        self.assertEqual(
            policy, "http://opcfoundation.org/UA/SecurityPolicy#None")


class TestNodeIdVariant(unittest.TestCase):
    def test_node_id_forms(self):
        self.assertEqual(encode_node_id(NodeId(0, 84)),
                         bytes.fromhex("00 54"))          # 两字节
        self.assertEqual(encode_node_id(NodeId(0, SERVICE_READ_REQUEST)),
                         bytes.fromhex("01 00 77 02"))    # 四字节
        self.assertEqual(encode_node_id(NodeId(2, 1001)),
                         bytes.fromhex("01 02 E9 03"))
        self.assertEqual(encode_node_id(NodeId(2, 70000)),
                         bytes.fromhex("02 02 00 70 11 01 00"))  # 数值型
        self.assertEqual(encode_node_id(NODE_TEMPERATURE), bytes.fromhex(
            "03 02 00 12 00 00 00 "
            "42 6F 69 6C 65 72 2E 54 65 6D 70 65 72 61 74 75 72 65"))
        for node in (NodeId(0, 84), NodeId(0, 631), NodeId(2, 70000),
                     NODE_TEMPERATURE):
            decoded, _ = decode_node_id(encode_node_id(node))
            self.assertEqual(decoded, node)

    def test_variant_scalars(self):
        self.assertEqual(encode_variant(VT_DOUBLE, 86.5),
                         bytes.fromhex("0B 00 00 00 00 00 A0 55 40"))
        self.assertEqual(encode_variant(VT_BOOLEAN, True),
                         bytes.fromhex("01 01"))
        self.assertEqual(encode_variant(VT_UINT32, 123456),
                         bytes.fromhex("07 40 E2 01 00"))
        self.assertEqual(decode_variant(
            encode_variant(VT_STRING, "hello"))[0], (VT_STRING, "hello"))

    def test_variant_array(self):
        raw = bytes.fromhex(
            "86 03 00 00 00 01 00 00 00 02 00 00 00 03 00 00 00")
        self.assertEqual(encode_variant(VT_INT32, [1, 2, 3]), raw)
        self.assertEqual(decode_variant(raw)[0], (VT_INT32, [1, 2, 3]))

    def test_string_null_vs_empty(self):
        self.assertEqual(encode_string(None), bytes.fromhex("FF FF FF FF"))
        self.assertEqual(encode_string(""), bytes.fromhex("00 00 00 00"))
        self.assertEqual(decode_string(encode_string(None))[0], None)
        self.assertEqual(decode_string(encode_string(""))[0], "")

    def test_datetime_ticks(self):
        # Unix 纪元在 OPC UA 计数中的已知值
        self.assertEqual(
            datetime_to_ticks(datetime(1970, 1, 1, tzinfo=timezone.utc)),
            116444736000000000)
        moment = datetime(2026, 12, 20, 14, 35, tzinfo=timezone.utc)
        self.assertEqual(ticks_to_datetime(datetime_to_ticks(moment)),
                         moment)


class TestReadWrite(unittest.TestCase):
    def test_read_request_body_golden(self):
        body = build_read_request_body([(NODE_TEMPERATURE, ATTR_VALUE)])
        self.assertEqual(body[:4], bytes.fromhex("01 00 77 02"))
        handle, nodes = parse_read_request_body(body)
        self.assertEqual(handle, 1)
        self.assertEqual(nodes, [(NODE_TEMPERATURE, ATTR_VALUE)])

    def test_write_request_body_roundtrip(self):
        body = build_write_request_body(
            [(NODE_SETPOINT, ATTR_VALUE, (VT_DOUBLE, 95.0))])
        self.assertEqual(body[:4], bytes.fromhex("01 00 A1 02"))  # 673
        _handle, writes = parse_write_request_body(body)
        self.assertEqual(writes[0][0], NODE_SETPOINT)
        self.assertEqual(writes[0][2]["variant"], (VT_DOUBLE, 95.0))

    def _connected_server(self):
        server = OpcUaServerSimulator()
        server.handle(build_hello("opc.tcp://localhost:4840"))
        server.handle(build_open_secure_channel_request())
        return server

    def test_full_read_flow(self):
        server = self._connected_server()
        request = wrap_service_message(
            build_read_request_body([(NODE_TEMPERATURE, ATTR_VALUE),
                                     (NODE_CYCLE_COUNT, ATTR_VALUE),
                                     (NodeId(2, "Nope"), ATTR_VALUE)]),
            channel_id=1, token_id=1, sequence=2, request_id=2)
        response = server.handle(request)
        info = parse_service_message(response)
        results = parse_read_response_body(response, info["offset"])
        self.assertEqual(results[0]["variant"], (VT_DOUBLE, 86.5))
        self.assertEqual(results[0]["status"], STATUS_GOOD)
        self.assertEqual(results[1]["variant"], (VT_UINT32, 123456))
        # 逐项状态：未知节点只坏这一项
        self.assertEqual(results[2]["status"], STATUS_BAD_NODE_ID_UNKNOWN)
        self.assertIsNone(results[2]["variant"])

    def test_read_browse_name(self):
        server = OpcUaServerSimulator()
        results = server.read([(NODE_TEMPERATURE, ATTR_BROWSE_NAME)])
        self.assertEqual(results[0]["variant"],
                         (VT_QUALIFIED_NAME, (2, "Temperature")))

    def test_write_flow_and_errors(self):
        server = self._connected_server()
        request = wrap_service_message(
            build_write_request_body([
                (NODE_SETPOINT, ATTR_VALUE, (VT_DOUBLE, 95.0)),
                (NODE_TEMPERATURE, ATTR_VALUE, (VT_DOUBLE, 0.0)),
                (NODE_RUNNING, ATTR_VALUE, (VT_INT32, 1)),
                (NodeId(2, "Nope"), ATTR_VALUE, (VT_DOUBLE, 1.0))]),
            channel_id=1, token_id=1, sequence=3, request_id=3)
        response = server.handle(request)
        info = parse_service_message(response)
        statuses = parse_write_response_body(response, info["offset"])
        self.assertEqual(statuses, [STATUS_GOOD, STATUS_BAD_NOT_WRITABLE,
                                    STATUS_BAD_TYPE_MISMATCH,
                                    STATUS_BAD_NODE_ID_UNKNOWN])
        # 写入生效
        self.assertEqual(server.read([(NODE_SETPOINT, ATTR_VALUE)])[0]
                         ["variant"], (VT_DOUBLE, 95.0))


if __name__ == "__main__":
    unittest.main()
