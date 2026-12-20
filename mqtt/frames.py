"""MQTT 3.1.1 报文构造与解析（纯标准库，看得清每个字节）。

报文 = 固定头（1 字节类型/标志 + 变长剩余长度）+ 可变头 + 载荷。
本模块覆盖 CONNECT/CONNACK、PUBLISH 与 QoS1/2 四步握手、
SUBSCRIBE/SUBACK、UNSUBSCRIBE、PINGREQ/PINGRESP、DISCONNECT。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

# 报文类型（固定头高 4 位）
CONNECT, CONNACK, PUBLISH = 1, 2, 3
PUBACK, PUBREC, PUBREL, PUBCOMP = 4, 5, 6, 7
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK = 8, 9, 10, 11
PINGREQ, PINGRESP, DISCONNECT = 12, 13, 14

TYPE_NAMES = {1: "CONNECT", 2: "CONNACK", 3: "PUBLISH", 4: "PUBACK",
              5: "PUBREC", 6: "PUBREL", 7: "PUBCOMP", 8: "SUBSCRIBE",
              9: "SUBACK", 10: "UNSUBSCRIBE", 11: "UNSUBACK",
              12: "PINGREQ", 13: "PINGRESP", 14: "DISCONNECT"}


# ---------- 剩余长度：变长编码，每字节低 7 位有效，最高位为续位 ----------
def encode_remaining_length(n: int) -> bytes:
    if not 0 <= n <= 268_435_455:
        raise ValueError("剩余长度超出 MQTT 上限")
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        if n:
            b |= 0x80
        out.append(b)
        if not n:
            return bytes(out)


def decode_remaining_length(data: bytes, offset: int = 0) -> tuple[int, int]:
    """返回 (剩余长度, 消耗字节数)。"""
    value, multiplier = 0, 1
    for i in range(4):
        if offset + i >= len(data):
            raise ValueError("剩余长度字段不完整")
        b = data[offset + i]
        value += (b & 0x7F) * multiplier
        if not b & 0x80:
            return value, i + 1
        multiplier *= 128
    raise ValueError("剩余长度编码超过 4 字节，报文非法")


def _utf8(s: str) -> bytes:
    raw = s.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def _packet(ptype: int, flags: int, body: bytes) -> bytes:
    return bytes([(ptype << 4) | flags]) + encode_remaining_length(len(body)) + body


# ---------- 构造 ----------
def build_connect(client_id: str, keep_alive: int = 60, clean_session: bool = True,
                  username: str | None = None, password: str | None = None,
                  will_topic: str | None = None, will_payload: bytes = b"",
                  will_qos: int = 0, will_retain: bool = False) -> bytes:
    flags = 0
    if username is not None:
        flags |= 0x80
    if password is not None:
        flags |= 0x40
    if will_topic is not None:
        flags |= 0x04 | (will_qos << 3)
        if will_retain:
            flags |= 0x20
    if clean_session:
        flags |= 0x02
    var = _utf8("MQTT") + bytes([4, flags]) + struct.pack("!H", keep_alive)
    payload = _utf8(client_id)
    if will_topic is not None:
        payload += _utf8(will_topic) + struct.pack("!H", len(will_payload)) + will_payload
    if username is not None:
        payload += _utf8(username)
    if password is not None:
        payload += _utf8(password)
    return _packet(CONNECT, 0, var + payload)


def build_connack(session_present: bool = False, return_code: int = 0) -> bytes:
    return _packet(CONNACK, 0, bytes([1 if session_present else 0, return_code]))


def build_publish(topic: str, payload: bytes, qos: int = 0, retain: bool = False,
                  dup: bool = False, packet_id: int = 1) -> bytes:
    if qos not in (0, 1, 2):
        raise ValueError("QoS 只能是 0/1/2")
    if "+" in topic or "#" in topic:
        raise ValueError("PUBLISH 主题不能含通配符")
    flags = (0x08 if dup else 0) | (qos << 1) | (0x01 if retain else 0)
    body = _utf8(topic)
    if qos > 0:
        body += struct.pack("!H", packet_id)
    return _packet(PUBLISH, flags, body + payload)


def build_puback(packet_id: int) -> bytes:
    return _packet(PUBACK, 0, struct.pack("!H", packet_id))


def build_pubrec(packet_id: int) -> bytes:
    return _packet(PUBREC, 0, struct.pack("!H", packet_id))


def build_pubrel(packet_id: int) -> bytes:
    return _packet(PUBREL, 0x02, struct.pack("!H", packet_id))  # 标志位固定 0010


def build_pubcomp(packet_id: int) -> bytes:
    return _packet(PUBCOMP, 0, struct.pack("!H", packet_id))


def build_subscribe(packet_id: int, topics: list[tuple[str, int]]) -> bytes:
    body = struct.pack("!H", packet_id)
    for topic, qos in topics:
        body += _utf8(topic) + bytes([qos])
    return _packet(SUBSCRIBE, 0x02, body)


def build_suback(packet_id: int, return_codes: list[int]) -> bytes:
    return _packet(SUBACK, 0, struct.pack("!H", packet_id) + bytes(return_codes))


def build_unsubscribe(packet_id: int, topics: list[str]) -> bytes:
    body = struct.pack("!H", packet_id) + b"".join(_utf8(t) for t in topics)
    return _packet(UNSUBSCRIBE, 0x02, body)


def build_pingreq() -> bytes:
    return _packet(PINGREQ, 0, b"")


def build_pingresp() -> bytes:
    return _packet(PINGRESP, 0, b"")


def build_disconnect() -> bytes:
    return _packet(DISCONNECT, 0, b"")


# ---------- 解析 ----------
@dataclass
class Packet:
    ptype: int
    flags: int
    body: bytes
    # 以下按类型填充
    client_id: str = ""
    keep_alive: int = 0
    clean_session: bool = True
    will_topic: str | None = None
    will_payload: bytes = b""
    session_present: bool = False
    return_code: int = 0
    topic: str = ""
    payload: bytes = b""
    qos: int = 0
    retain: bool = False
    dup: bool = False
    packet_id: int = 0
    subscriptions: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return TYPE_NAMES.get(self.ptype, f"UNKNOWN({self.ptype})")


def _read_utf8(body: bytes, off: int) -> tuple[str, int]:
    (n,) = struct.unpack_from("!H", body, off)
    return body[off + 2:off + 2 + n].decode("utf-8"), off + 2 + n


def parse_packet(data: bytes) -> Packet:
    if len(data) < 2:
        raise ValueError("报文太短")
    ptype, flags = data[0] >> 4, data[0] & 0x0F
    remaining, used = decode_remaining_length(data, 1)
    body = data[1 + used:1 + used + remaining]
    if len(body) < remaining:
        raise ValueError("报文不完整：剩余长度大于实际字节")
    pkt = Packet(ptype=ptype, flags=flags, body=body)

    if ptype == CONNECT:
        proto, off = _read_utf8(body, 0)
        if proto != "MQTT" or body[off] != 4:
            raise ValueError("不是 MQTT 3.1.1 CONNECT")
        cflags = body[off + 1]
        pkt.keep_alive = struct.unpack_from("!H", body, off + 2)[0]
        pkt.clean_session = bool(cflags & 0x02)
        pkt.client_id, off = _read_utf8(body, off + 4)
        if cflags & 0x04:  # 遗嘱
            pkt.will_topic, off = _read_utf8(body, off)
            (n,) = struct.unpack_from("!H", body, off)
            pkt.will_payload = body[off + 2:off + 2 + n]
    elif ptype == CONNACK:
        pkt.session_present = bool(body[0] & 0x01)
        pkt.return_code = body[1]
    elif ptype == PUBLISH:
        pkt.dup = bool(flags & 0x08)
        pkt.qos = (flags >> 1) & 0x03
        pkt.retain = bool(flags & 0x01)
        pkt.topic, off = _read_utf8(body, 0)
        if pkt.qos > 0:
            pkt.packet_id = struct.unpack_from("!H", body, off)[0]
            off += 2
        pkt.payload = body[off:]
    elif ptype in (PUBACK, PUBREC, PUBREL, PUBCOMP, SUBACK, UNSUBACK):
        pkt.packet_id = struct.unpack_from("!H", body, 0)[0]
        pkt.payload = body[2:]
    elif ptype == SUBSCRIBE:
        pkt.packet_id = struct.unpack_from("!H", body, 0)[0]
        off = 2
        while off < len(body):
            topic, off = _read_utf8(body, off)
            pkt.subscriptions.append((topic, body[off]))
            off += 1
    elif ptype == UNSUBSCRIBE:
        pkt.packet_id = struct.unpack_from("!H", body, 0)[0]
        off = 2
        while off < len(body):
            topic, off = _read_utf8(body, off)
            pkt.subscriptions.append((topic, 0))
    return pkt


# ---------- 主题通配匹配 ----------
def topic_match(topic_filter: str, topic: str) -> bool:
    """+ 匹配一级，# 匹配剩余所有级（必须在最后且独占一级）。"""
    f_parts, t_parts = topic_filter.split("/"), topic.split("/")
    for i, fp in enumerate(f_parts):
        if fp == "#":
            return i == len(f_parts) - 1
        if i >= len(t_parts):
            return False
        if fp != "+" and fp != t_parts[i]:
            return False
    return len(f_parts) == len(t_parts)
