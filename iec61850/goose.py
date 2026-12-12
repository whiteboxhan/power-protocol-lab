"""GOOSE 帧构造与解析（学习简化版）。

以太网帧：目的组播MAC | 源MAC | VLAN(8100) | EtherType 88B8 |
APPID | 长度 | 保留(4) | GOOSE PDU(ASN.1 BER, tag 0x61)

PDU 字段（上下文标签）：
  80 gocbRef 控制块引用    81 timeAllowedToLive 存活时间ms
  82 datSet 数据集引用     83 goID
  84 t 时标(UtcTime 8字节) 85 stNum 状态序号
  86 sqNum 重发序号        87 test 测试标志
  88 confRev 配置版本      89 ndsCom 需重新配置
  8A numDatSetEntries      AB allData 数据集值
allData 内布尔值用标签 83（与标准一致）；其余类型为简化编码。
"""
import struct

GOOSE_ETHERTYPE = 0x88B8
SV_ETHERTYPE = 0x88BA
DEFAULT_DST_MAC = bytes.fromhex("010CCD010001")  # 61850 GOOSE 组播段


def _ber(tag: int, value: bytes) -> bytes:
    if len(value) < 128:
        return bytes([tag, len(value)]) + value
    length = len(value).to_bytes(2, "big")
    return bytes([tag, 0x82]) + length + value


def _ber_int(tag: int, value: int) -> bytes:
    raw = value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True)
    return _ber(tag, raw)


def _read_ber(data: bytes, pos: int):
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return tag, data[pos:pos + length], pos + length


def build_goose_frame(src_mac: bytes, appid: int, gocb_ref: str, dat_set: str,
                      go_id: str, st_num: int, sq_num: int,
                      values, time_allowed_ms: int = 2000,
                      vlan_priority: int = 4, vlan_id: int = 0,
                      conf_rev: int = 1, timestamp: bytes = b"\x00" * 8) -> bytes:
    """values: 布尔列表（数据集值，学习版只支持布尔）。"""
    all_data = b"".join(_ber(0x83, b"\xFF" if v else b"\x00") for v in values)
    pdu_body = b"".join([
        _ber(0x80, gocb_ref.encode()),
        _ber_int(0x81, time_allowed_ms),
        _ber(0x82, dat_set.encode()),
        _ber(0x83, go_id.encode()),
        _ber(0x84, timestamp),
        _ber_int(0x85, st_num),
        _ber_int(0x86, sq_num),
        _ber(0x87, b"\x00"),
        _ber_int(0x88, conf_rev),
        _ber(0x89, b"\x00"),
        _ber_int(0x8A, len(values)),
        _ber(0xAB, all_data),
    ])
    pdu = _ber(0x61, pdu_body)
    vlan = struct.pack(">HH", 0x8100, (vlan_priority << 13) | vlan_id)
    header = (DEFAULT_DST_MAC + src_mac + vlan +
              struct.pack(">HHH", GOOSE_ETHERTYPE, appid, len(pdu) + 8) +
              b"\x00" * 4)
    return header + pdu


def parse_goose_frame(frame: bytes) -> dict:
    """解析 GOOSE 帧，返回字段 dict。"""
    if len(frame) < 26:
        raise ValueError("帧太短")
    dst, src = frame[0:6], frame[6:12]
    pos = 12
    vlan_priority = None
    if frame[pos:pos + 2] == b"\x81\x00":
        vlan_priority = struct.unpack(">H", frame[pos + 2:pos + 4])[0] >> 13
        pos += 4
    ethertype, appid, length = struct.unpack(">HHH", frame[pos:pos + 6])
    if ethertype != GOOSE_ETHERTYPE:
        raise ValueError(f"EtherType 0x{ethertype:04X} 不是 GOOSE(88B8)")
    pos += 6 + 4  # 跳过保留字段
    tag, pdu_body, _ = _read_ber(frame, pos)
    if tag != 0x61:
        raise ValueError("GOOSE PDU 标签应为 0x61")
    fields = {}
    p = 0
    while p < len(pdu_body):
        tag, value, p = _read_ber(pdu_body, p)
        fields[tag] = value
    values = []
    raw = fields.get(0xAB, b"")
    p = 0
    while p < len(raw):
        tag, value, p = _read_ber(raw, p)
        if tag == 0x83:
            values.append(value != b"\x00")
    return {
        "dst_mac": dst.hex(":"),
        "src_mac": src.hex(":"),
        "vlan_priority": vlan_priority,
        "appid": appid,
        "gocb_ref": fields[0x80].decode(),
        "time_allowed_ms": int.from_bytes(fields[0x81], "big", signed=True),
        "dat_set": fields[0x82].decode(),
        "go_id": fields[0x83].decode(),
        "st_num": int.from_bytes(fields[0x85], "big", signed=True),
        "sq_num": int.from_bytes(fields[0x86], "big", signed=True),
        "conf_rev": int.from_bytes(fields[0x88], "big", signed=True),
        "values": values,
    }
