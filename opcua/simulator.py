"""模拟一台 OPC UA 服务器：节点树 + Hello/OPN/Read/Write 应答。

真实流程：Hello/ACK 协商 -> OpenSecureChannel 建安全通道 ->
CreateSession + ActivateSession 建会话（认证）-> Read/Write/
Browse/Subscription 读写订阅 -> CloseSession/CLO 关闭。
这里省略 Session 两步的字节（见 principles.md），演示
Hello -> OPN -> Read/Write 的完整消息往返，本地函数喂消息。
运行：python3 -m opcua.simulator
"""
from .frames import (ATTR_BROWSE_NAME, ATTR_DISPLAY_NAME, ATTR_VALUE,
                     MSG_HELLO, MSG_MESSAGE, MSG_OPEN_SECURE_CHANNEL,
                     SERVICE_READ_REQUEST, SERVICE_WRITE_REQUEST,
                     STATUS_BAD_ATTRIBUTE_ID_INVALID,
                     STATUS_BAD_NODE_ID_UNKNOWN, STATUS_BAD_NOT_WRITABLE,
                     STATUS_BAD_TYPE_MISMATCH, STATUS_GOOD, VT_BOOLEAN,
                     VT_DOUBLE, VT_INT32, VT_LOCALIZED_TEXT,
                     VT_QUALIFIED_NAME, VT_STRING, VT_UINT32, NodeId,
                     build_acknowledge, build_hello,
                     build_open_secure_channel_request,
                     build_open_secure_channel_response,
                     build_read_request_body, build_read_response_body,
                     build_write_request_body, build_write_response_body,
                     decode_node_id, parse_hello, parse_message_header,
                     parse_read_request_body, parse_read_response_body,
                     parse_service_message, parse_write_request_body,
                     wrap_service_message)

# 示例节点：ns=2 是应用命名空间（ns=0 标准、ns=1 服务器本地）
NODE_TEMPERATURE = NodeId(2, "Boiler.Temperature")
NODE_PRESSURE = NodeId(2, "Boiler.Pressure")
NODE_SETPOINT = NodeId(2, "Boiler.Setpoint")
NODE_RUNNING = NodeId(2, "Boiler.Running")
NODE_CYCLE_COUNT = NodeId(2, 1001)
# 标准节点示例：ns=0;i=2253 Server 对象，i=2261 ServerStatus_State
NODE_SERVER = NodeId(0, 2253)
NODE_SERVER_STATE = NodeId(0, 2261)


class OpcUaServerSimulator:
    """一台服务器：{NodeId: {value:(类型,值), browse_name, writable}}。

    读属性 13（Value）回 DataValue；读 BrowseName/DisplayName
    回 QualifiedName/LocalizedText；写只允许 writable 节点且
    类型须一致，否则回对应 Bad StatusCode（逐项，不整包失败）。
    """

    def __init__(self):
        self.nodes = {
            NODE_TEMPERATURE: {"value": (VT_DOUBLE, 86.5),
                               "browse_name": (2, "Temperature"),
                               "writable": False},
            NODE_PRESSURE: {"value": (VT_DOUBLE, 1.02),
                            "browse_name": (2, "Pressure"),
                            "writable": False},
            NODE_SETPOINT: {"value": (VT_DOUBLE, 90.0),
                            "browse_name": (2, "Setpoint"),
                            "writable": True},
            NODE_RUNNING: {"value": (VT_BOOLEAN, True),
                           "browse_name": (2, "Running"),
                           "writable": True},
            NODE_CYCLE_COUNT: {"value": (VT_UINT32, 123456),
                               "browse_name": (2, "CycleCount"),
                               "writable": False},
            NODE_SERVER_STATE: {"value": (VT_INT32, 0),  # 0=Running
                                "browse_name": (0, "State"),
                                "writable": False},
        }
        self.channel_id = 0
        self.token_id = 0
        self._sequence = 0

    # ---------------------------------------------------------- 服务层
    def read(self, nodes):
        """nodes=[(NodeId,属性号)]，返回 DataValue 入参 dict 列表。"""
        results = []
        for node, attribute in nodes:
            entry = self.nodes.get(node)
            if entry is None:
                results.append({"status": STATUS_BAD_NODE_ID_UNKNOWN})
            elif attribute == ATTR_VALUE:
                results.append({"variant": entry["value"]})
            elif attribute == ATTR_BROWSE_NAME:
                results.append({"variant": (VT_QUALIFIED_NAME,
                                            entry["browse_name"])})
            elif attribute == ATTR_DISPLAY_NAME:
                results.append({"variant": (VT_LOCALIZED_TEXT,
                                            (None, entry["browse_name"][1]))})
            else:
                results.append({"status": STATUS_BAD_ATTRIBUTE_ID_INVALID})
        return results

    def write(self, writes):
        """writes=[(NodeId,属性号,DataValue dict)]，返回 StatusCode 列表。"""
        statuses = []
        for node, attribute, data_value in writes:
            entry = self.nodes.get(node)
            variant = data_value.get("variant")
            if entry is None:
                statuses.append(STATUS_BAD_NODE_ID_UNKNOWN)
            elif attribute != ATTR_VALUE:
                statuses.append(STATUS_BAD_ATTRIBUTE_ID_INVALID)
            elif not entry["writable"]:
                statuses.append(STATUS_BAD_NOT_WRITABLE)
            elif variant is None or variant[0] != entry["value"][0]:
                statuses.append(STATUS_BAD_TYPE_MISMATCH)
            else:
                entry["value"] = variant
                statuses.append(STATUS_GOOD)
        return statuses

    # ---------------------------------------------------------- 消息层
    def handle(self, message: bytes) -> bytes:
        """处理一条 UA-TCP 消息（HEL/OPN/MSG），返回应答消息。"""
        msg_type, _chunk, _size = parse_message_header(message)
        if msg_type == MSG_HELLO:
            hello = parse_hello(message)
            return build_acknowledge(
                receive_buffer=min(hello["receive_buffer"], 65535),
                send_buffer=min(hello["send_buffer"], 65535))
        info = parse_service_message(message)
        if msg_type == MSG_OPEN_SECURE_CHANNEL:
            self.channel_id = 1
            self.token_id = 1
            self._sequence = 0
            return build_open_secure_channel_response(
                self.channel_id, self.token_id,
                sequence=self._next_sequence(),
                request_id=info["request_id"])
        if msg_type == MSG_MESSAGE:
            service, _pos = decode_node_id(message, info["offset"])
            if service.identifier == SERVICE_READ_REQUEST:
                handle, nodes = parse_read_request_body(message,
                                                        info["offset"])
                body = build_read_response_body(self.read(nodes), handle)
            elif service.identifier == SERVICE_WRITE_REQUEST:
                handle, writes = parse_write_request_body(message,
                                                          info["offset"])
                body = build_write_response_body(self.write(writes), handle)
            else:
                raise ValueError(f"不支持的服务 {service}")
            return wrap_service_message(body, self.channel_id,
                                        self.token_id,
                                        self._next_sequence(),
                                        info["request_id"])
        raise ValueError(f"不支持的消息类型 {msg_type!r}")

    def _next_sequence(self):
        self._sequence += 1
        return self._sequence


def demo():
    server = OpcUaServerSimulator()
    hello = build_hello("opc.tcp://localhost:4840")
    print("Hello:      ", hello.hex(" ").upper())
    print("Acknowledge:", server.handle(hello).hex(" ").upper(), "\n")
    opn = build_open_secure_channel_request()
    print("OpenSecureChannel 请求:", opn.hex(" ").upper())
    print("OpenSecureChannel 应答:", server.handle(opn).hex(" ").upper(), "\n")
    read = wrap_service_message(
        build_read_request_body([(NODE_TEMPERATURE, ATTR_VALUE),
                                 (NODE_SETPOINT, ATTR_VALUE)]),
        channel_id=1, token_id=1, sequence=2, request_id=2)
    response = server.handle(read)
    print("Read 请求:", read.hex(" ").upper())
    print("Read 应答:", response.hex(" ").upper())
    info = parse_service_message(response)
    for node, result in zip((NODE_TEMPERATURE, NODE_SETPOINT),
                            parse_read_response_body(response,
                                                     info["offset"])):
        print(f"  -> {node} = {result['variant'][1]} "
              f"(StatusCode 0x{result['status']:08X})")


if __name__ == "__main__":
    demo()
