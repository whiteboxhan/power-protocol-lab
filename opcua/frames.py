"""OPC UA 二进制协议（UA-TCP + SecureChannel + 服务）的编解码。

分层看这套协议：
- UA-TCP 层：Hello/Acknowledge 协商缓冲区，之后每条消息
  3 字节类型 + 1 字节分块标志 + 4 字节小端总长。
- SecureChannel 层：OPN 开安全通道（安全策略/证书/令牌），
  之后 MSG 消息带通道号 + 令牌号 + 序列号。
- 服务层：每条请求先是服务类型 NodeId（如 Read=631），
  再 RequestHeader，最后服务参数；应答同理（ReadResponse=634）。
- 数据模型：节点用 NodeId（命名空间 + 标识）定位，值用
  Variant（类型掩码 + 值）编码，属性号区分 Value/DisplayName 等。

全部小端。简化处：安全策略只演示 None（无签名加密），
Session 的 Create/Activate 只在笔记里讲流程，代码实现
Hello/ACK、OpenSecureChannel、Read/Write 的真实字节。
"""
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# 消息类型（3 字符）+ 分块标志 F=最终块 C=中间块 A=中止
MSG_HELLO = b"HEL"
MSG_ACKNOWLEDGE = b"ACK"
MSG_OPEN_SECURE_CHANNEL = b"OPN"
MSG_MESSAGE = b"MSG"
MSG_CLOSE_SECURE_CHANNEL = b"CLO"
MSG_ERROR = b"ERR"

SECURITY_POLICY_NONE = "http://opcfoundation.org/UA/SecurityPolicy#None"
SECURITY_MODE_NONE = 1
SECURITY_MODE_SIGN = 2
SECURITY_MODE_SIGN_AND_ENCRYPT = 3

# 服务类型号（ns=0 的编码默认二进制 NodeId）
SERVICE_OPEN_SECURE_CHANNEL_REQUEST = 446
SERVICE_OPEN_SECURE_CHANNEL_RESPONSE = 449
SERVICE_CREATE_SESSION_REQUEST = 461
SERVICE_CREATE_SESSION_RESPONSE = 464
SERVICE_ACTIVATE_SESSION_REQUEST = 467
SERVICE_ACTIVATE_SESSION_RESPONSE = 470
SERVICE_CLOSE_SESSION_REQUEST = 473
SERVICE_BROWSE_REQUEST = 527
SERVICE_BROWSE_RESPONSE = 530
SERVICE_READ_REQUEST = 631
SERVICE_READ_RESPONSE = 634
SERVICE_WRITE_REQUEST = 673
SERVICE_WRITE_RESPONSE = 676
SERVICE_SUBSCRIPTION = 787  # CreateSubscription 请求

# 属性号（AttributeId）
ATTR_NODE_ID = 1
ATTR_NODE_CLASS = 2
ATTR_BROWSE_NAME = 3
ATTR_DISPLAY_NAME = 4
ATTR_DESCRIPTION = 5
ATTR_VALUE = 13
ATTR_DATA_TYPE = 14
ATTR_VALUE_RANK = 15
ATTR_ACCESS_LEVEL = 17
ATTR_USER_ACCESS_LEVEL = 18

# StatusCode 常用值
STATUS_GOOD = 0x00000000
STATUS_BAD_NODE_ID_UNKNOWN = 0x80340000
STATUS_BAD_ATTRIBUTE_ID_INVALID = 0x80350000
STATUS_BAD_NOT_WRITABLE = 0x803B0000
STATUS_BAD_TYPE_MISMATCH = 0x80740000
STATUS_BAD_SESSION_ID_INVALID = 0x80250000
STATUS_BAD_SECURE_CHANNEL_ID_INVALID = 0x80220000

# TimestampsToReturn
TIMESTAMPS_SOURCE = 0
TIMESTAMPS_SERVER = 1
TIMESTAMPS_BOTH = 2
TIMESTAMPS_NEITHER = 3

# Variant 内置类型号
VT_BOOLEAN = 1
VT_SBYTE = 2
VT_BYTE = 3
VT_INT16 = 4
VT_UINT16 = 5
VT_INT32 = 6
VT_UINT32 = 7
VT_INT64 = 8
VT_UINT64 = 9
VT_FLOAT = 10
VT_DOUBLE = 11
VT_STRING = 12
VT_DATE_TIME = 13
VT_GUID = 14
VT_BYTE_STRING = 15
VT_XML_ELEMENT = 16
VT_NODE_ID = 17
VT_EXPANDED_NODE_ID = 18
VT_STATUS_CODE = 19
VT_QUALIFIED_NAME = 20
VT_LOCALIZED_TEXT = 21
VT_EXTENSION_OBJECT = 22
VT_DATA_VALUE = 23
VT_VARIANT = 24

_VARIANT_FIXED = {  # 类型号 -> struct 格式（小端）
    VT_BOOLEAN: "<B", VT_SBYTE: "<b", VT_BYTE: "<B",
    VT_INT16: "<h", VT_UINT16: "<H", VT_INT32: "<i", VT_UINT32: "<I",
    VT_INT64: "<q", VT_UINT64: "<Q", VT_FLOAT: "<f", VT_DOUBLE: "<d",
    VT_DATE_TIME: "<q", VT_STATUS_CODE: "<I",
}

_EPOCH_1601 = datetime(1601, 1, 1, tzinfo=timezone.utc)


def datetime_to_ticks(moment: datetime) -> int:
    """OPC UA DateTime：1601-01-01 起的 100ns 计数（int64）。"""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    delta = moment - _EPOCH_1601
    return (delta.days * 86400 + delta.seconds) * 10_000_000 \
        + delta.microseconds * 10


def ticks_to_datetime(ticks: int) -> datetime:
    return _EPOCH_1601 + timedelta(microseconds=ticks // 10)


# ---------------------------------------------------------------- 基础类型
def encode_string(value) -> bytes:
    """UA String：int32 长度 + UTF-8；None 编成 -1（空串是长度 0）。"""
    if value is None:
        return struct.pack("<i", -1)
    raw = value.encode() if isinstance(value, str) else bytes(value)
    return struct.pack("<i", len(raw)) + raw


def decode_string(raw: bytes, offset: int = 0):
    """返回 (字符串或 None, 下一偏移)。ByteString 同格式，见下。"""
    (size,) = struct.unpack_from("<i", raw, offset)
    pos = offset + 4
    if size < 0:
        return None, pos
    return raw[pos:pos + size].decode(), pos + size


def decode_byte_string(raw: bytes, offset: int = 0):
    (size,) = struct.unpack_from("<i", raw, offset)
    pos = offset + 4
    if size < 0:
        return None, pos
    return raw[pos:pos + size], pos + size


# ---------------------------------------------------------------- NodeId
@dataclass(frozen=True)
class NodeId:
    """节点标识：命名空间索引 + 标识（int 数值型或 str 字符串型）。

    ns=0 是 OPC UA 标准命名空间（Server、Types 等），
    厂商/应用节点在 ns>=2（ns=1 是服务器本地 URI）。
    """
    namespace: int = 0
    identifier: object = 0  # int 或 str

    def __str__(self):
        kind = "s" if isinstance(self.identifier, str) else "i"
        return f"ns={self.namespace};{kind}={self.identifier}"


def encode_node_id(node: NodeId) -> bytes:
    """NodeId 编码，自动选最短形式：
    两字节 00+id（ns=0,id<256）；四字节 01+ns+id(uint16)；
    数值型 02+ns(uint16)+id(uint32)；字符串型 03+ns+String。"""
    ns, ident = node.namespace, node.identifier
    if isinstance(ident, str):
        return b"\x03" + struct.pack("<H", ns) + encode_string(ident)
    if ns == 0 and ident < 256:
        return bytes([0x00, ident])
    if ns < 256 and ident < 65536:
        return b"\x01" + bytes([ns]) + struct.pack("<H", ident)
    return b"\x02" + struct.pack("<HI", ns, ident)


def decode_node_id(raw: bytes, offset: int = 0):
    """返回 (NodeId, 下一偏移)。不支持 GUID/ByteString 型（抛错）。"""
    form = raw[offset] & 0x3F  # 高两位是 ExpandedNodeId 标志
    pos = offset + 1
    if form == 0x00:
        return NodeId(0, raw[pos]), pos + 1
    if form == 0x01:
        return NodeId(raw[pos],
                      struct.unpack_from("<H", raw, pos + 1)[0]), pos + 3
    if form == 0x02:
        ns, ident = struct.unpack_from("<HI", raw, pos)
        return NodeId(ns, ident), pos + 6
    if form == 0x03:
        ns = struct.unpack_from("<H", raw, pos)[0]
        ident, pos = decode_string(raw, pos + 2)
        return NodeId(ns, ident), pos
    raise ValueError(f"不支持的 NodeId 编码形式 0x{form:02X}")


def encode_expanded_node_id(node: NodeId) -> bytes:
    """ExpandedNodeId（无命名空间 URI/服务器索引时与 NodeId 相同）。"""
    return encode_node_id(node)


def decode_expanded_node_id(raw: bytes, offset: int = 0):
    flags = raw[offset]
    node, pos = decode_node_id(raw, offset)
    if flags & 0x80:  # 带命名空间 URI 字符串，本模块丢弃只定位
        _uri, pos = decode_string(raw, pos)
    if flags & 0x40:  # 带服务器索引 uint32
        pos += 4
    return node, pos


# ---------------------------------------------------------------- Variant
def _encode_variant_value(type_id: int, value) -> bytes:
    if type_id in _VARIANT_FIXED:
        if type_id == VT_BOOLEAN:
            value = 1 if value else 0
        if type_id == VT_DATE_TIME and isinstance(value, datetime):
            value = datetime_to_ticks(value)
        return struct.pack(_VARIANT_FIXED[type_id], value)
    if type_id == VT_STRING:
        return encode_string(value)
    if type_id == VT_BYTE_STRING:
        return encode_string(value)  # 同为长度前缀，value 传 bytes/None
    if type_id == VT_NODE_ID:
        return encode_node_id(value)
    if type_id == VT_EXPANDED_NODE_ID:
        return encode_expanded_node_id(value)
    if type_id == VT_QUALIFIED_NAME:
        ns, name = value
        return struct.pack("<H", ns) + encode_string(name)
    if type_id == VT_LOCALIZED_TEXT:
        # 掩码：bit0 有 locale，bit1 有 text
        locale, text = value if isinstance(value, tuple) else (None, value)
        mask = (1 if locale else 0) | (2 if text else 0)
        body = bytes([mask])
        if locale:
            body += encode_string(locale)
        if text:
            body += encode_string(text)
        return body
    if type_id == VT_VARIANT:
        return encode_variant(*value)
    raise ValueError(f"不支持的 Variant 类型 {type_id}")


def encode_variant(type_id: int, value) -> bytes:
    """Variant：1 字节掩码（低 6 位类型，bit7 数组）+ 值。
    value 为 list 时编码成数组（int32 长度 + 逐个值）。"""
    if isinstance(value, list):
        body = struct.pack("<i", len(value)) + b"".join(
            _encode_variant_value(type_id, item) for item in value)
        return bytes([0x80 | type_id]) + body
    return bytes([type_id]) + _encode_variant_value(type_id, value)


def _decode_variant_value(type_id: int, raw: bytes, offset: int):
    if type_id in _VARIANT_FIXED:
        fmt = _VARIANT_FIXED[type_id]
        value = struct.unpack_from(fmt, raw, offset)[0]
        if type_id == VT_BOOLEAN:
            value = bool(value)
        return value, offset + struct.calcsize(fmt)
    if type_id == VT_STRING:
        return decode_string(raw, offset)
    if type_id == VT_BYTE_STRING:
        return decode_byte_string(raw, offset)
    if type_id == VT_NODE_ID:
        return decode_node_id(raw, offset)
    if type_id == VT_EXPANDED_NODE_ID:
        return decode_expanded_node_id(raw, offset)
    if type_id == VT_QUALIFIED_NAME:
        ns = struct.unpack_from("<H", raw, offset)[0]
        name, pos = decode_string(raw, offset + 2)
        return (ns, name), pos
    if type_id == VT_LOCALIZED_TEXT:
        mask = raw[offset]
        pos = offset + 1
        locale = text = None
        if mask & 1:
            locale, pos = decode_string(raw, pos)
        if mask & 2:
            text, pos = decode_string(raw, pos)
        return (locale, text), pos
    if type_id == VT_VARIANT:
        return decode_variant(raw, offset)
    raise ValueError(f"不支持的 Variant 类型 {type_id}")


def decode_variant(raw: bytes, offset: int = 0):
    """返回 ((类型号, 值), 下一偏移)；数组值是 list。
    空 Variant（掩码 0）返回 ((0, None), ...)。"""
    mask = raw[offset]
    type_id = mask & 0x3F
    pos = offset + 1
    if type_id == 0:
        return (0, None), pos
    if mask & 0x80:
        (count,) = struct.unpack_from("<i", raw, pos)
        pos += 4
        items = []
        for _ in range(count):
            item, pos = _decode_variant_value(type_id, raw, pos)
            items.append(item)
        if mask & 0x40:  # 数组维度：int32 个数 + 逐个 int32，跳过
            (dims,) = struct.unpack_from("<i", raw, pos)
            pos += 4 + 4 * max(dims, 0)
        return (type_id, items), pos
    value, pos = _decode_variant_value(type_id, raw, pos)
    return (type_id, value), pos


# ---------------------------------------------------------------- UA-TCP
def build_message(message_type: bytes, body: bytes,
                  chunk: bytes = b"F") -> bytes:
    """UA-TCP 消息头：3 字符类型 + 分块标志 + uint32 总长（含头）。"""
    return message_type + chunk + struct.pack("<I", 8 + len(body)) + body


def parse_message_header(raw: bytes):
    """返回 (消息类型 bytes, 分块标志 bytes, 总长)。"""
    if len(raw) < 8:
        raise ValueError("UA-TCP 消息太短")
    return raw[:3], raw[3:4], struct.unpack_from("<I", raw, 4)[0]


def build_hello(endpoint_url: str, receive_buffer: int = 65535,
                send_buffer: int = 65535, max_message: int = 0,
                max_chunk: int = 0, protocol_version: int = 0) -> bytes:
    """Hello：协议版本 + 收/发缓冲区 + 最大消息/分块（0=不限）
    + 端点 URL。服务器据此回 Acknowledge。"""
    body = struct.pack("<IIIII", protocol_version, receive_buffer,
                       send_buffer, max_message, max_chunk)
    return build_message(MSG_HELLO, body + encode_string(endpoint_url))


def parse_hello(raw: bytes) -> dict:
    msg_type, _chunk, size = parse_message_header(raw)
    if msg_type != MSG_HELLO or size != len(raw):
        raise ValueError("不是完整的 Hello 消息")
    version, recv_buf, send_buf, max_msg, max_chunk = \
        struct.unpack_from("<IIIII", raw, 8)
    url, _ = decode_string(raw, 28)
    return {"protocol_version": version, "receive_buffer": recv_buf,
            "send_buffer": send_buf, "max_message": max_msg,
            "max_chunk": max_chunk, "endpoint_url": url}


def build_acknowledge(receive_buffer: int = 65535, send_buffer: int = 65535,
                      max_message: int = 0, max_chunk: int = 0,
                      protocol_version: int = 0) -> bytes:
    """Acknowledge：与 Hello 同字段（无 URL），取双方较小缓冲区。"""
    body = struct.pack("<IIIII", protocol_version, receive_buffer,
                       send_buffer, max_message, max_chunk)
    return build_message(MSG_ACKNOWLEDGE, body)


def parse_acknowledge(raw: bytes) -> dict:
    msg_type, _chunk, size = parse_message_header(raw)
    if msg_type != MSG_ACKNOWLEDGE or size != len(raw):
        raise ValueError("不是完整的 Acknowledge 消息")
    version, recv_buf, send_buf, max_msg, max_chunk = \
        struct.unpack_from("<IIIII", raw, 8)
    return {"protocol_version": version, "receive_buffer": recv_buf,
            "send_buffer": send_buf, "max_message": max_msg,
            "max_chunk": max_chunk}


# ------------------------------------------------------- SecureChannel/服务
def _request_header(auth_token: NodeId = NodeId(0, 0), timestamp=None,
                    request_handle: int = 1, timeout_ms: int = 10000) -> bytes:
    """RequestHeader：认证令牌 NodeId + 时间戳 + 请求句柄 +
    诊断开关 + 审计条目(空) + 超时 + 附加头(空 ExtensionObject)。"""
    ticks = datetime_to_ticks(timestamp) if timestamp else 0
    return (encode_node_id(auth_token) + struct.pack("<q", ticks)
            + struct.pack("<II", request_handle, 0)
            + encode_string(None) + struct.pack("<I", timeout_ms)
            + b"\x00\x00\x00")  # ExtensionObject: NodeId(0,0)+无体标志


def _response_header(request_handle: int = 1, timestamp=None,
                     service_result: int = STATUS_GOOD) -> bytes:
    """ResponseHeader：时间戳 + 请求句柄 + 服务结果 + 诊断(空) +
    字符串表(空数组) + 附加头(空)。"""
    ticks = datetime_to_ticks(timestamp) if timestamp else 0
    return (struct.pack("<q", ticks) + struct.pack("<I", request_handle)
            + struct.pack("<I", service_result) + b"\x00"
            + struct.pack("<i", 0) + b"\x00\x00\x00")


def _parse_request_header(raw: bytes, offset: int):
    """返回 (请求句柄, 下一偏移)，其余字段定位跳过。"""
    _token, pos = decode_node_id(raw, offset)
    pos += 8  # 时间戳
    (handle,) = struct.unpack_from("<I", raw, pos)
    pos += 4 + 4  # 句柄 + 诊断开关
    _audit, pos = decode_string(raw, pos)
    pos += 4  # 超时
    _ext, pos = decode_node_id(raw, pos)
    pos += 1  # ExtensionObject 体标志
    return handle, pos


def build_open_secure_channel_request(
        sequence: int = 1, request_id: int = 1,
        client_nonce: bytes = b"", requested_lifetime_ms: int = 3600000,
        security_mode: int = SECURITY_MODE_NONE) -> bytes:
    """OPN 消息（安全策略 None 的简化但字节真实版）：
    OPN F 长 通道号(0) | 策略 URI + 发送者证书(空) + 接收者指纹(空)
    | 序列号 + 请求号 | 服务 446 + RequestHeader + 协议版本 +
    请求类型(Issue=0) + 安全模式 + 客户端随机数 + 请求寿命。"""
    body = struct.pack("<I", 0)  # SecureChannelId，首开为 0
    body += encode_string(SECURITY_POLICY_NONE)
    body += encode_string(None) + encode_string(None)  # 证书/指纹
    body += struct.pack("<II", sequence, request_id)
    body += encode_node_id(NodeId(0, SERVICE_OPEN_SECURE_CHANNEL_REQUEST))
    body += _request_header(request_handle=request_id)
    body += struct.pack("<III", 0, 0, security_mode)
    body += encode_string(client_nonce)
    body += struct.pack("<I", requested_lifetime_ms)
    return build_message(MSG_OPEN_SECURE_CHANNEL, body)


def build_open_secure_channel_response(
        channel_id: int, token_id: int, sequence: int = 1,
        request_id: int = 1, revised_lifetime_ms: int = 3600000,
        server_nonce: bytes = b"") -> bytes:
    """OPN 应答：通道号 + 安全头（None 策略）+ 序列头 +
    服务 449 + ResponseHeader + 服务器协议版本 + 安全令牌
    （通道号/令牌号/创建时间/修订寿命）+ 服务器随机数。"""
    body = struct.pack("<I", channel_id)
    body += encode_string(SECURITY_POLICY_NONE)
    body += encode_string(None) + encode_string(None)
    body += struct.pack("<II", sequence, request_id)
    body += encode_node_id(NodeId(0, SERVICE_OPEN_SECURE_CHANNEL_RESPONSE))
    body += _response_header(request_handle=request_id)
    body += struct.pack("<I", 0)  # 服务器协议版本
    body += struct.pack("<IIqI", channel_id, token_id, 0,
                        revised_lifetime_ms)
    body += encode_string(server_nonce)
    return build_message(MSG_OPEN_SECURE_CHANNEL, body)


def wrap_service_message(service_body: bytes, channel_id: int,
                         token_id: int, sequence: int,
                         request_id: int) -> bytes:
    """MSG 消息：通道号 + 令牌号 + 序列号 + 请求号 + 服务体。"""
    body = struct.pack("<IIII", channel_id, token_id, sequence,
                       request_id) + service_body
    return build_message(MSG_MESSAGE, body)


def parse_service_message(raw: bytes):
    """解析 MSG/OPN 消息头，返回 dict（含 service_body 起始偏移）。"""
    msg_type, chunk, size = parse_message_header(raw)
    if size != len(raw):
        raise ValueError("消息长度字段与实际不符")
    if msg_type == MSG_MESSAGE:
        channel, token, sequence, request = struct.unpack_from("<IIII",
                                                               raw, 8)
        return {"type": msg_type, "chunk": chunk, "channel_id": channel,
                "token_id": token, "sequence": sequence,
                "request_id": request, "offset": 24}
    if msg_type == MSG_OPEN_SECURE_CHANNEL:
        (channel,) = struct.unpack_from("<I", raw, 8)
        _policy, pos = decode_string(raw, 12)
        _cert, pos = decode_byte_string(raw, pos)
        _thumb, pos = decode_byte_string(raw, pos)
        sequence, request = struct.unpack_from("<II", raw, pos)
        return {"type": msg_type, "chunk": chunk, "channel_id": channel,
                "sequence": sequence, "request_id": request,
                "offset": pos + 8}
    raise ValueError(f"不支持的消息类型 {msg_type!r}")


# ---------------------------------------------------------------- Read/Write
def build_read_request_body(nodes, request_handle: int = 1,
                            max_age_ms: float = 0.0,
                            timestamps: int = TIMESTAMPS_BOTH) -> bytes:
    """ReadRequest 服务体：631 + RequestHeader + MaxAge(double) +
    时间戳选择 + ReadValueId 数组。nodes 是 [(NodeId, 属性号), ...]。"""
    body = encode_node_id(NodeId(0, SERVICE_READ_REQUEST))
    body += _request_header(request_handle=request_handle)
    body += struct.pack("<dI", max_age_ms, timestamps)
    body += struct.pack("<i", len(nodes))
    for node, attribute in nodes:
        body += encode_node_id(node) + struct.pack("<I", attribute)
        body += encode_string(None)          # IndexRange
        body += struct.pack("<H", 0) + encode_string(None)  # DataEncoding
    return body


def parse_read_request_body(raw: bytes, offset: int = 0):
    """返回 (请求句柄, [(NodeId, 属性号), ...])。"""
    service, pos = decode_node_id(raw, offset)
    if service != NodeId(0, SERVICE_READ_REQUEST):
        raise ValueError("不是 ReadRequest")
    handle, pos = _parse_request_header(raw, pos)
    pos += 8 + 4  # MaxAge + TimestampsToReturn
    (count,) = struct.unpack_from("<i", raw, pos)
    pos += 4
    nodes = []
    for _ in range(max(count, 0)):
        node, pos = decode_node_id(raw, pos)
        (attribute,) = struct.unpack_from("<I", raw, pos)
        pos += 4
        _index_range, pos = decode_string(raw, pos)
        pos += 2
        _encoding, pos = decode_string(raw, pos)
        nodes.append((node, attribute))
    return handle, nodes


def encode_data_value(variant=None, status: int = STATUS_GOOD,
                      source_ticks: int = 0, server_ticks: int = 0) -> bytes:
    """DataValue：掩码（bit0 值/bit1 状态/bit2 源时间/bit3 服务器时间）
    + Variant + 状态 + 时间戳。variant 是 (类型号, 值) 或 None。"""
    mask = 0
    body = b""
    if variant is not None:
        mask |= 0x01
        body += encode_variant(*variant)
    if status != STATUS_GOOD:
        mask |= 0x02
        body += struct.pack("<I", status)
    if source_ticks:
        mask |= 0x04
        body += struct.pack("<q", source_ticks)
    if server_ticks:
        mask |= 0x08
        body += struct.pack("<q", server_ticks)
    return bytes([mask]) + body


def decode_data_value(raw: bytes, offset: int = 0):
    """返回 (dict{variant,status,source_ticks,server_ticks}, 下一偏移)。"""
    mask = raw[offset]
    pos = offset + 1
    result = {"variant": None, "status": STATUS_GOOD,
              "source_ticks": 0, "server_ticks": 0}
    if mask & 0x01:
        result["variant"], pos = decode_variant(raw, pos)
    if mask & 0x02:
        result["status"] = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
    if mask & 0x04:
        result["source_ticks"] = struct.unpack_from("<q", raw, pos)[0]
        pos += 8
    if mask & 0x08:
        result["server_ticks"] = struct.unpack_from("<q", raw, pos)[0]
        pos += 8
    if mask & 0x30:  # 源/服务器皮秒（uint16），跳过
        pos += 2 * bin(mask & 0x30).count("1")
    return result, pos


def build_read_response_body(results, request_handle: int = 1) -> bytes:
    """ReadResponse 服务体：634 + ResponseHeader + DataValue 数组 +
    诊断数组（空）。results 是 encode_data_value 的入参 dict 列表，
    或直接 DataValue 字节列表。"""
    body = encode_node_id(NodeId(0, SERVICE_READ_RESPONSE))
    body += _response_header(request_handle=request_handle)
    body += struct.pack("<i", len(results))
    for item in results:
        body += item if isinstance(item, bytes) else encode_data_value(**item)
    body += struct.pack("<i", 0)  # DiagnosticInfos
    return body


def parse_read_response_body(raw: bytes, offset: int = 0):
    """返回 DataValue dict 列表。"""
    service, pos = decode_node_id(raw, offset)
    if service != NodeId(0, SERVICE_READ_RESPONSE):
        raise ValueError("不是 ReadResponse")
    pos += 8 + 4 + 4 + 1  # 时间戳+句柄+服务结果+诊断掩码
    (strings,) = struct.unpack_from("<i", raw, pos)
    pos += 4
    for _ in range(max(strings, 0)):
        _s, pos = decode_string(raw, pos)
    _ext, pos = decode_node_id(raw, pos)
    pos += 1
    (count,) = struct.unpack_from("<i", raw, pos)
    pos += 4
    results = []
    for _ in range(max(count, 0)):
        value, pos = decode_data_value(raw, pos)
        results.append(value)
    return results


def build_write_request_body(writes, request_handle: int = 1) -> bytes:
    """WriteRequest 服务体：673 + RequestHeader + WriteValue 数组。
    writes 是 [(NodeId, 属性号, (Variant 类型号, 值)), ...]。"""
    body = encode_node_id(NodeId(0, SERVICE_WRITE_REQUEST))
    body += _request_header(request_handle=request_handle)
    body += struct.pack("<i", len(writes))
    for node, attribute, variant in writes:
        body += encode_node_id(node) + struct.pack("<I", attribute)
        body += encode_string(None)  # IndexRange
        body += encode_data_value(variant=variant)
    return body


def parse_write_request_body(raw: bytes, offset: int = 0):
    """返回 (请求句柄, [(NodeId, 属性号, DataValue dict), ...])。"""
    service, pos = decode_node_id(raw, offset)
    if service != NodeId(0, SERVICE_WRITE_REQUEST):
        raise ValueError("不是 WriteRequest")
    handle, pos = _parse_request_header(raw, pos)
    (count,) = struct.unpack_from("<i", raw, pos)
    pos += 4
    writes = []
    for _ in range(max(count, 0)):
        node, pos = decode_node_id(raw, pos)
        (attribute,) = struct.unpack_from("<I", raw, pos)
        pos += 4
        _index_range, pos = decode_string(raw, pos)
        value, pos = decode_data_value(raw, pos)
        writes.append((node, attribute, value))
    return handle, writes


def build_write_response_body(statuses, request_handle: int = 1) -> bytes:
    """WriteResponse 服务体：676 + ResponseHeader + StatusCode 数组 +
    诊断数组（空），与请求逐项对应。"""
    body = encode_node_id(NodeId(0, SERVICE_WRITE_RESPONSE))
    body += _response_header(request_handle=request_handle)
    body += struct.pack("<i", len(statuses))
    body += b"".join(struct.pack("<I", s) for s in statuses)
    body += struct.pack("<i", 0)
    return body


def parse_write_response_body(raw: bytes, offset: int = 0):
    """返回 StatusCode 列表。"""
    service, pos = decode_node_id(raw, offset)
    if service != NodeId(0, SERVICE_WRITE_RESPONSE):
        raise ValueError("不是 WriteResponse")
    pos += 8 + 4 + 4 + 1
    (strings,) = struct.unpack_from("<i", raw, pos)
    pos += 4
    for _ in range(max(strings, 0)):
        _s, pos = decode_string(raw, pos)
    _ext, pos = decode_node_id(raw, pos)
    pos += 1
    (count,) = struct.unpack_from("<i", raw, pos)
    pos += 4
    return [struct.unpack_from("<I", raw, pos + 4 * i)[0]
            for i in range(max(count, 0))]
