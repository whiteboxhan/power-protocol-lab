"""DL/T 645-2007 帧的构造与解析。

核心概念：
- 主从结构：主站（采集终端/集中器）发请求，电表只应答。
- 帧格式：68 + 地址(6字节,低字节在前) + 68 + 控制码 + 长度
  + 数据域(每字节 +0x33) + 校验和 CS + 16。
- 数据标识 DI 是 4 字节编码，指出读/写的是哪个量，
  如 00010000 = 正向有功总电能。
- 数值基本都是 BCD 编码，低字节在前传输。
"""
from dataclasses import dataclass

# 控制码（2007 版）
CTRL_READ_DATA = 0x11        # 读数据，正常应答 0x91，有后续帧 0xB1
CTRL_READ_ADDRESS = 0x13     # 读通信地址，应答 0x93（地址域用 AA 通配）
CTRL_WRITE_DATA = 0x14       # 写数据，应答 0x94
CTRL_BROADCAST_TIME = 0x08   # 广播校时，无应答，地址用 999999999999
CTRL_READ_RESPONSE = 0x91
CTRL_ERROR_RESPONSE = 0xD1   # 读数据异常应答，数据域 1 字节 ERR

BROADCAST_ADDRESS = "999999999999"
WILDCARD_ADDRESS = "AAAAAAAAAAAA"

# 常用数据标识 DI：(名称, 数据字节数, 小数位数, 单位)
DATA_IDENTIFIERS = {
    0x00010000: ("正向有功总电能", 4, 2, "kWh"),
    0x00010100: ("正向有功尖电能", 4, 2, "kWh"),
    0x00010200: ("正向有功峰电能", 4, 2, "kWh"),
    0x00010300: ("正向有功平电能", 4, 2, "kWh"),
    0x00010400: ("正向有功谷电能", 4, 2, "kWh"),
    0x00020000: ("反向有功总电能", 4, 2, "kWh"),
    0x02010100: ("A相电压", 2, 1, "V"),
    0x02020100: ("A相电流", 3, 3, "A"),
    0x02030000: ("瞬时总有功功率", 3, 4, "kW"),
    0x02060000: ("总功率因数", 2, 3, ""),
    0x02800001: ("电网频率", 2, 2, "Hz"),
}


@dataclass
class Frame:
    address: str        # 12 位表地址字符串，如 "123456789012"
    control: int        # 控制码
    data: bytes         # 已去掉 +0x33 偏移的数据域明文


def checksum(data: bytes) -> int:
    """校验和 CS：从第一个 68 到数据域末字节的算术和 mod 256。"""
    return sum(data) & 0xFF


def encode_address(address: str) -> bytes:
    """12 位十进制表地址 -> 6 字节 BCD，低字节在前。AA 通配原样。"""
    if len(address) != 12:
        raise ValueError("表地址必须是 12 位")
    if address.upper() == WILDCARD_ADDRESS:
        return bytes([0xAA] * 6)
    if not address.isdigit():
        raise ValueError("表地址必须是数字")
    pairs = [int(address[i:i + 2], 16) for i in range(0, 12, 2)]  # BCD: 数字串直接按十六进制读
    return bytes(reversed(pairs))


def decode_address(raw: bytes) -> str:
    if raw == bytes([0xAA] * 6):
        return WILDCARD_ADDRESS
    return "".join(f"{b:02X}" for b in reversed(raw))


def bcd_encode(value: int, byte_count: int) -> bytes:
    """非负整数 -> BCD，低字节在前。如 123456 -> 56 34 12。"""
    digits = str(value).zfill(byte_count * 2)
    if len(digits) > byte_count * 2:
        raise ValueError("数值超出字节数能表示的范围")
    pairs = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
    return bytes(reversed(pairs))


def bcd_decode(raw: bytes) -> int:
    """BCD（低字节在前）-> 整数。"""
    return int("".join(f"{b:02X}" for b in reversed(raw)) or "0")


def encode_di(di: int) -> bytes:
    """数据标识 4 字节，低字节在前：00010000 -> 00 00 01 00。"""
    return di.to_bytes(4, "little")


def decode_di(raw: bytes) -> int:
    return int.from_bytes(raw[:4], "little")


def build_frame(address: str, control: int, data: bytes = b"") -> bytes:
    """组帧：68 地址 68 控制码 长度 数据域(+0x33) CS 16。"""
    body = (b"\x68" + encode_address(address) + b"\x68"
            + bytes([control, len(data)])
            + bytes((b + 0x33) & 0xFF for b in data))
    return body + bytes([checksum(body), 0x16])


def parse_frame(frame: bytes) -> Frame:
    """解析一帧，剥掉前导 FE，校验 CS。错误抛 ValueError。"""
    frame = frame.lstrip(b"\xfe")  # 主站常发 1~4 个 FE 唤醒前导
    if len(frame) < 12:
        raise ValueError("帧太短")
    if frame[0] != 0x68 or frame[7] != 0x68:
        raise ValueError("起始符应为 68")
    if frame[-1] != 0x16:
        raise ValueError("结束符应为 16")
    length = frame[9]
    if len(frame) != 12 + length:
        raise ValueError("长度字段与实际不符")
    if checksum(frame[:-2]) != frame[-2]:
        raise ValueError("校验和 CS 错误")
    data = bytes((b - 0x33) & 0xFF for b in frame[10:10 + length])
    return Frame(decode_address(frame[1:7]), frame[8], data)


def build_read_request(address: str, di: int) -> bytes:
    """读数据请求：控制码 0x11，数据域只有 DI。"""
    return build_frame(address, CTRL_READ_DATA, encode_di(di))


def build_read_response(address: str, di: int, value_bytes: bytes) -> bytes:
    """读数据正常应答：控制码 0x91，数据域 = DI + 数据。"""
    return build_frame(address, CTRL_READ_RESPONSE, encode_di(di) + value_bytes)


def build_error_response(address: str, err: int) -> bytes:
    """异常应答：控制码 0xD1，数据域 1 字节错误信息字 ERR。"""
    return build_frame(address, CTRL_ERROR_RESPONSE, bytes([err]))


def build_read_address_request() -> bytes:
    """读通信地址：地址域全 AA 通配，控制码 0x13，无数据域。"""
    return build_frame(WILDCARD_ADDRESS, CTRL_READ_ADDRESS)


def build_broadcast_time(year: int, month: int, day: int,
                         hour: int, minute: int, second: int) -> bytes:
    """广播校时：地址 999999999999，控制码 0x08，
    数据域为秒分时日月年（BCD，低字节在前），无应答。"""
    data = b"".join(bcd_encode(v, 1) for v in (second, minute, hour, day, month, year % 100))
    return build_frame(BROADCAST_ADDRESS, CTRL_BROADCAST_TIME, data)


def parse_read_response(frame: bytes):
    """解析读数据应答，返回 (表地址, DI, 数值, 单位)。
    异常应答抛 RuntimeError，未知 DI 返回原始字节。"""
    parsed = parse_frame(frame)
    if parsed.control == CTRL_ERROR_RESPONSE:
        raise RuntimeError(f"电表异常应答，ERR=0x{parsed.data[0]:02X}")
    if parsed.control not in (CTRL_READ_RESPONSE, 0xB1):
        raise ValueError(f"不是读数据应答，控制码 0x{parsed.control:02X}")
    di = decode_di(parsed.data)
    raw = parsed.data[4:]
    info = DATA_IDENTIFIERS.get(di)
    if info is None:
        return parsed.address, di, raw, ""
    _name, _size, decimals, unit = info
    return parsed.address, di, bcd_decode(raw) / (10 ** decimals), unit
