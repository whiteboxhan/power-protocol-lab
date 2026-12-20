"""DL/T 698.45 帧、OAD 与常用 A-XDR 数据编解码。

只实现学习所需的明文、未分帧子集：GET-Request Normal 与
GET-Response Normal。地址参数使用线路上的原始字节，避免把表号的
显示顺序与传输顺序混为一谈；``bcd_address`` 可把常见 12 位表号
转换成低字节在前的地址字节。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

START = 0x68
END = 0x16

CONTROL_CLIENT_REQUEST = 0x43   # DIR=0, PRM=1, 功能码=3（用户数据）
CONTROL_SERVER_RESPONSE = 0xC3  # DIR=1, PRM=1, 功能码=3
CONTROL_SERVER_REPORT = 0x83    # DIR=1, PRM=0, 功能码=3

ADDRESS_SINGLE = 0
ADDRESS_WILDCARD = 1
ADDRESS_GROUP = 2
ADDRESS_BROADCAST = 3

# A-XDR Data CHOICE 标记（DL/T 698.45 通用数据类型）。
TYPE_TAGS = {
    "null": 0,
    "array": 1,
    "structure": 2,
    "bool": 3,
    "double-long": 5,
    "double-long-unsigned": 6,
    "octet-string": 9,
    "visible-string": 10,
    "integer": 15,
    "long": 16,
    "unsigned": 17,
    "long-unsigned": 18,
    "long64": 20,
    "long64-unsigned": 21,
    "enum": 22,
    "date_time_s": 28,
    "datetime": 28,  # 本模块的友好别名，线路标记仍为 date_time_s
}
TAG_TYPES = {tag: name for name, tag in TYPE_TAGS.items() if name != "datetime"}


def crc16_x25(data: bytes) -> int:
    """HDLC CRC-16/X25：反射多项式 0x8408、初值/结果取反。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


@dataclass(frozen=True)
class OAD:
    """对象属性描述符：OI(2B) + 属性字节(1B) + 元素索引(1B)。

    属性字节高 3 位是属性特征，低 5 位是属性编号；例如电能量
    属性 2、特征 0 编码为 0x02。OI 与属性字节均按大端/原样上送。
    """

    oi: int
    attribute: int = 2
    index: int = 0

    def __post_init__(self) -> None:
        if not 0 <= self.oi <= 0xFFFF:
            raise ValueError("OI 必须在 0..65535")
        if not 0 <= self.attribute <= 0xFF or not 0 <= self.index <= 0xFF:
            raise ValueError("属性字节和元素索引必须在 0..255")

    @property
    def attribute_number(self) -> int:
        return self.attribute & 0x1F

    @property
    def feature(self) -> int:
        return self.attribute >> 5

    def encode(self) -> bytes:
        return self.oi.to_bytes(2, "big") + bytes((self.attribute, self.index))

    @classmethod
    def decode(cls, data: bytes) -> "OAD":
        if len(data) != 4:
            raise ValueError("OAD 固定为 4 字节")
        return cls(int.from_bytes(data[:2], "big"), data[2], data[3])

    @classmethod
    def from_hex(cls, text: str) -> "OAD":
        return cls.decode(bytes.fromhex(text.replace(" ", "").replace("-", "")))

    def __str__(self) -> str:
        return self.encode().hex().upper()


@dataclass(frozen=True)
class Frame:
    length: int
    control: int
    address_type: int
    logical_address: int
    server_address: bytes
    client_address: int
    apdu: bytes
    hcs: int
    fcs: int

    @property
    def direction(self) -> int:
        return self.control >> 7

    @property
    def primary(self) -> int:
        return (self.control >> 6) & 1

    @property
    def segmented(self) -> bool:
        return bool(self.control & 0x20)

    @property
    def scrambled(self) -> bool:
        return bool(self.control & 0x08)

    @property
    def function_code(self) -> int:
        return self.control & 0x07


def bcd_address(address: str) -> bytes:
    """12 位十进制表号 -> BCD、低字节在前的线路地址。"""
    if len(address) % 2 or not address.isdigit():
        raise ValueError("BCD 地址必须是偶数位十进制数字")
    pairs = [int(address[i:i + 2], 16) for i in range(0, len(address), 2)]
    return bytes(reversed(pairs))


def format_bcd_address(address: bytes) -> str:
    return "".join(f"{byte:02X}" for byte in reversed(address))


def build_frame(apdu: bytes, server_address: bytes, client_address: int = 0,
                control: int = CONTROL_CLIENT_REQUEST,
                address_type: int = ADDRESS_SINGLE,
                logical_address: int = 0) -> bytes:
    """组装未分帧、未扰码的 698.45 帧。

    长度域为 2 字节小端，bit0..13 是不含起始/结束字符的帧数据
    长度，bit14 为千字节单位标志（本实现只用字节单位）。
    地址特征字节：bit7..6 地址类型，bit5..4 逻辑地址，
    bit3..0 为服务器地址字节数减 1。
    """
    if not 1 <= len(server_address) <= 16:
        raise ValueError("服务器地址长度必须为 1..16 字节")
    if not 0 <= client_address <= 0xFF:
        raise ValueError("客户机地址必须在 0..255")
    if not 0 <= address_type <= 3 or not 0 <= logical_address <= 3:
        raise ValueError("地址类型和逻辑地址均为 2 位")
    if control & 0x28:
        raise ValueError("本实现不支持分帧或扰码帧")

    feature = (address_type << 6) | (logical_address << 4) | (len(server_address) - 1)
    address = bytes((feature,)) + server_address + bytes((client_address,))
    # L 自身 2B + C 1B + A + HCS 2B + APDU + FCS 2B。
    length = 2 + 1 + len(address) + 2 + len(apdu) + 2
    if length > 0x3FFF:
        raise ValueError("帧超过字节单位长度域上限")
    header = length.to_bytes(2, "little") + bytes((control,)) + address
    hcs = crc16_x25(header)
    body = header + hcs.to_bytes(2, "little") + apdu
    fcs = crc16_x25(body)
    return bytes((START,)) + body + fcs.to_bytes(2, "little") + bytes((END,))


def parse_frame(frame: bytes) -> Frame:
    """解析并校验完整帧；校验失败抛 ValueError。"""
    if len(frame) < 12 or frame[0] != START or frame[-1] != END:
        raise ValueError("帧起止字符或最小长度不正确")
    length_word = int.from_bytes(frame[1:3], "little")
    if length_word & 0x8000:
        raise ValueError("长度域保留位必须为 0")
    if length_word & 0x4000:
        raise ValueError("本实现不支持千字节长度单位")
    length = length_word & 0x3FFF
    if length != len(frame) - 2:
        raise ValueError(f"长度域 {length} 与实际帧数据长度 {len(frame) - 2} 不符")

    control = frame[3]
    feature = frame[4]
    address_type = feature >> 6
    logical_address = (feature >> 4) & 0x03
    server_len = (feature & 0x0F) + 1
    address_end = 5 + server_len
    if address_end + 5 > len(frame):
        raise ValueError("地址域长度超出帧长")
    server_address = frame[5:address_end]
    client_address = frame[address_end]
    hcs_offset = address_end + 1
    hcs = int.from_bytes(frame[hcs_offset:hcs_offset + 2], "little")
    if crc16_x25(frame[1:hcs_offset]) != hcs:
        raise ValueError("HCS 帧头校验失败")
    fcs = int.from_bytes(frame[-3:-1], "little")
    if crc16_x25(frame[1:-3]) != fcs:
        raise ValueError("FCS 帧校验失败")
    apdu = frame[hcs_offset + 2:-3]
    return Frame(length, control, address_type, logical_address,
                 server_address, client_address, apdu, hcs, fcs)


def _encode_length(length: int) -> bytes:
    """A-XDR 长度：<128 单字节；否则 0x80|长度字节数 + 大端长度。"""
    if length < 0:
        raise ValueError("长度不能为负")
    if length < 128:
        return bytes((length,))
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes((0x80 | len(raw),)) + raw


def _decode_length(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise ValueError("A-XDR 长度缺失")
    first = data[offset]
    offset += 1
    if first < 128:
        return first, offset
    count = first & 0x7F
    if count == 0 or offset + count > len(data):
        raise ValueError("A-XDR 长长度编码不正确")
    return int.from_bytes(data[offset:offset + count], "big"), offset + count


def encode_data(value: tuple[str, Any]) -> bytes:
    """编码一个带类型标记的 Data 值，如 ("long-unsigned", 2212)。"""
    type_name, raw = value
    if type_name not in TYPE_TAGS:
        raise ValueError(f"不支持的数据类型：{type_name}")
    tag = TYPE_TAGS[type_name]
    if type_name == "null":
        return bytes((tag,))
    if type_name in ("array", "structure"):
        items = list(raw)
        return bytes((tag,)) + _encode_length(len(items)) + b"".join(
            encode_data(item) for item in items)
    if type_name == "bool":
        return bytes((tag, 1 if raw else 0))
    fixed = {
        "integer": (1, True), "unsigned": (1, False), "enum": (1, False),
        "long": (2, True), "long-unsigned": (2, False),
        "double-long": (4, True), "double-long-unsigned": (4, False),
        "long64": (8, True), "long64-unsigned": (8, False),
    }
    if type_name in fixed:
        size, signed = fixed[type_name]
        return bytes((tag,)) + int(raw).to_bytes(size, "big", signed=signed)
    if type_name == "octet-string":
        payload = bytes(raw)
        return bytes((tag,)) + _encode_length(len(payload)) + payload
    if type_name == "visible-string":
        payload = str(raw).encode("ascii")
        return bytes((tag,)) + _encode_length(len(payload)) + payload
    if type_name in ("date_time_s", "datetime"):
        moment = raw
        if isinstance(moment, str):
            moment = datetime.fromisoformat(moment)
        if not isinstance(moment, datetime):
            raise ValueError("datetime 值必须是 datetime 或 ISO 字符串")
        payload = (moment.year.to_bytes(2, "big") + bytes(
            (moment.month, moment.day, moment.hour, moment.minute, moment.second)))
        return bytes((tag,)) + payload
    raise AssertionError(type_name)


def decode_data(data: bytes, offset: int = 0) -> tuple[tuple[str, Any], int]:
    """从 offset 解码一个 Data，返回 ((类型, 值), 下一偏移)。"""
    if offset >= len(data):
        raise ValueError("Data 类型标记缺失")
    tag = data[offset]
    offset += 1
    if tag not in TAG_TYPES:
        raise ValueError(f"不支持的 Data 类型标记：{tag}")
    type_name = TAG_TYPES[tag]
    if type_name == "null":
        return (type_name, None), offset
    if type_name in ("array", "structure"):
        count, offset = _decode_length(data, offset)
        items = []
        for _ in range(count):
            item, offset = decode_data(data, offset)
            items.append(item)
        return (type_name, items), offset
    if type_name == "bool":
        if offset >= len(data):
            raise ValueError("bool 值缺失")
        return (type_name, data[offset] != 0), offset + 1
    fixed = {
        "integer": (1, True), "unsigned": (1, False), "enum": (1, False),
        "long": (2, True), "long-unsigned": (2, False),
        "double-long": (4, True), "double-long-unsigned": (4, False),
        "long64": (8, True), "long64-unsigned": (8, False),
    }
    if type_name in fixed:
        size, signed = fixed[type_name]
        end = offset + size
        if end > len(data):
            raise ValueError(f"{type_name} 值不完整")
        return (type_name, int.from_bytes(data[offset:end], "big", signed=signed)), end
    if type_name in ("octet-string", "visible-string"):
        size, offset = _decode_length(data, offset)
        end = offset + size
        if end > len(data):
            raise ValueError(f"{type_name} 值不完整")
        payload = data[offset:end]
        value: Any = payload if type_name == "octet-string" else payload.decode("ascii")
        return (type_name, value), end
    if type_name == "date_time_s":
        end = offset + 7
        if end > len(data):
            raise ValueError("date_time_s 值不完整")
        payload = data[offset:end]
        value = datetime(int.from_bytes(payload[:2], "big"), *payload[2:])
        return (type_name, value), end
    raise AssertionError(type_name)


def build_get_request_apdu(oad: OAD, piid: int = 1) -> bytes:
    """GET-Request Normal：05 01 PIID OAD 00（无时间标签）。"""
    if not 0 <= piid <= 0xFF:
        raise ValueError("PIID 必须在 0..255")
    return bytes((0x05, 0x01, piid)) + oad.encode() + b"\x00"


def build_get_request(server_address: bytes, oad: OAD, client_address: int = 0,
                      piid: int = 1, address_type: int = ADDRESS_SINGLE,
                      logical_address: int = 0) -> bytes:
    return build_frame(build_get_request_apdu(oad, piid), server_address,
                       client_address, CONTROL_CLIENT_REQUEST,
                       address_type, logical_address)


def parse_get_request_apdu(apdu: bytes) -> tuple[int, OAD]:
    if len(apdu) != 8 or apdu[:2] != b"\x05\x01" or apdu[-1] != 0:
        raise ValueError("不是无时间标签的 GET-Request Normal APDU")
    return apdu[2], OAD.decode(apdu[3:7])


def build_get_response_apdu(oad: OAD, value: tuple[str, Any] | None = None,
                            piid: int = 1, dar: int | None = None) -> bytes:
    """GET-Response Normal。

    成功：85 01 PIID-ACD OAD 01 Data 00 00
    失败：85 01 PIID-ACD OAD 00 DAR 00 00
    末尾两个 00 分别表示无后续上报、无时间标签。
    """
    if (value is None) == (dar is None):
        raise ValueError("value 与 dar 必须二选一")
    if not 0 <= piid <= 0xFF:
        raise ValueError("PIID-ACD 必须在 0..255")
    result = b"\x01" + encode_data(value) if value is not None else bytes((0, dar))
    return bytes((0x85, 0x01, piid)) + oad.encode() + result + b"\x00\x00"


@dataclass(frozen=True)
class GetResponse:
    piid: int
    oad: OAD
    value: tuple[str, Any] | None
    dar: int | None


def parse_get_response_apdu(apdu: bytes) -> GetResponse:
    if len(apdu) < 10 or apdu[:2] != b"\x85\x01":
        raise ValueError("不是 GET-Response Normal APDU")
    piid = apdu[2]
    oad = OAD.decode(apdu[3:7])
    choice = apdu[7]
    if choice == 0:
        if len(apdu) != 11 or apdu[-2:] != b"\x00\x00":
            raise ValueError("DAR 应答长度或可选域不正确")
        return GetResponse(piid, oad, None, apdu[8])
    if choice != 1:
        raise ValueError("Get-Result CHOICE 只能是 0(DAR) 或 1(Data)")
    value, offset = decode_data(apdu, 8)
    if apdu[offset:] != b"\x00\x00":
        raise ValueError("本实现只解析无后续上报、无时间标签的应答")
    return GetResponse(piid, oad, value, None)


def parse_get_response(frame: bytes) -> GetResponse:
    return parse_get_response_apdu(parse_frame(frame).apdu)
