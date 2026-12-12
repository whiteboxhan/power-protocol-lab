"""Modbus 帧的构造与解析。

核心概念：
- 主从结构：主站发请求，从站应答，从站之间不说话。
- 数据模型：线圈（可读写开关量）、离散输入（只读开关量）、
  保持寄存器（可读写 16 位）、输入寄存器（只读 16 位）。
- 功能码决定做什么：03 读保持寄存器、04 读输入寄存器、
  06 写单个寄存器、16(0x10) 写多个寄存器。
- RTU 帧靠 CRC16 校验，TCP 帧靠 MBAP 头里的长度字段分帧。
"""
import struct

# 功能码
FC_READ_HOLDING = 0x03
FC_READ_INPUT = 0x04
FC_WRITE_SINGLE = 0x06
FC_WRITE_MULTIPLE = 0x10

# 异常码
EX_ILLEGAL_FUNCTION = 0x01
EX_ILLEGAL_ADDRESS = 0x02
EX_ILLEGAL_VALUE = 0x03


def crc16(data: bytes) -> int:
    """Modbus CRC16：多项式 0xA001，初值 0xFFFF。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def build_rtu_frame(slave: int, pdu: bytes) -> bytes:
    """RTU 帧 = 从站地址 + PDU + CRC（低字节在前）。"""
    body = bytes([slave]) + pdu
    return body + struct.pack("<H", crc16(body))


def parse_rtu_frame(frame: bytes):
    """解析 RTU 帧，返回 (从站地址, PDU)。CRC 不对抛 ValueError。"""
    if len(frame) < 4:
        raise ValueError("帧太短")
    body, crc_bytes = frame[:-2], frame[-2:]
    if struct.unpack("<H", crc_bytes)[0] != crc16(body):
        raise ValueError("CRC 校验失败")
    return body[0], body[1:]


def build_tcp_frame(transaction_id: int, unit_id: int, pdu: bytes) -> bytes:
    """TCP 帧 = MBAP 头（事务ID+协议ID+长度+单元ID）+ PDU。"""
    mbap = struct.pack(">HHHB", transaction_id, 0, len(pdu) + 1, unit_id)
    return mbap + pdu


def parse_tcp_frame(frame: bytes):
    """解析 TCP 帧，返回 (事务ID, 单元ID, PDU)。"""
    if len(frame) < 8:
        raise ValueError("帧太短")
    tid, pid, length, unit = struct.unpack(">HHHB", frame[:7])
    if pid != 0:
        raise ValueError("协议 ID 应为 0")
    pdu = frame[7:]
    if len(pdu) != length - 1:
        raise ValueError("长度字段与实际不符")
    return tid, unit, pdu


def pdu_read_registers(function: int, address: int, quantity: int) -> bytes:
    """读寄存器请求 PDU：功能码 + 起始地址 + 数量。"""
    return struct.pack(">BHH", function, address, quantity)


def pdu_write_single(address: int, value: int) -> bytes:
    return struct.pack(">BHH", FC_WRITE_SINGLE, address, value)


def pdu_write_multiple(address: int, values) -> bytes:
    data = b"".join(struct.pack(">H", v) for v in values)
    return struct.pack(">BHHB", FC_WRITE_MULTIPLE, address, len(values), len(data)) + data


def pdu_exception(function: int, code: int) -> bytes:
    """异常应答：功能码最高位置 1 + 异常码。"""
    return bytes([function | 0x80, code])


def parse_read_response(pdu: bytes):
    """解析读寄存器应答，返回寄存器值列表。异常应答抛 RuntimeError。"""
    function = pdu[0]
    if function & 0x80:
        raise RuntimeError(f"从站异常应答，异常码 0x{pdu[1]:02X}")
    byte_count = pdu[1]
    data = pdu[2:2 + byte_count]
    return list(struct.unpack(f">{byte_count // 2}H", data))
