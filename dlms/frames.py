"""DLMS/COSEM（IEC 62056）帧与 APDU 的构造与解析。

分层看这套协议：
- HDLC 层（IEC 62056-46）：0x7E 标志定界，帧格式/地址/控制，
  HCS 护帧头、FCS 护全帧，都是 CRC-16/X25。
- LLC 层：3 字节头 E6 E6 00（客户机->服务器）/ E6 E7 00（反向）。
- 应用层 COSEM：对象用 OBIS 码（6 字节）+ 类号 + 属性号定位，
  值用 A-XDR 编码，服务有 GET / SET / ACTION（LN 关联）。

本模块只做字节编解码，不开串口/网络。真实电表还可能走
IEC 62056-21 光口模式或 TCP 封装（Wrapper，端口 4059），
APDU 本身不变。
"""
import struct
from dataclasses import dataclass

FLAG = 0x7E
LLC_CLIENT_TO_SERVER = bytes([0xE6, 0xE6, 0x00])
LLC_SERVER_TO_CLIENT = bytes([0xE6, 0xE7, 0x00])

# HDLC 控制域：无编号帧（链路建立/拆除）
CTRL_SNRM = 0x93   # Set Normal Response Mode，请求建链（带 P 位）
CTRL_UA = 0x73     # Unnumbered Acknowledge，建链应答
CTRL_DISC = 0x53   # Disconnect，拆链
CTRL_DM = 0x1F     # Disconnected Mode，未建链时收到帧的应答

# 常用 HDLC 地址（逻辑地址）：管理客户机 1，公共客户机 16，
# 电表逻辑设备常为 1。物理地址（表号尾数等）拼在后面成多字节。
CLIENT_MANAGEMENT = 1
CLIENT_PUBLIC = 16
SERVER_LOGICAL_DEVICE = 1

# COSEM 类号（常用）
CLASS_DATA = 1
CLASS_REGISTER = 3
CLASS_EXTENDED_REGISTER = 4
CLASS_DEMAND_REGISTER = 5
CLASS_PROFILE_GENERIC = 7
CLASS_CLOCK = 8
CLASS_ASSOCIATION_LN = 15
CLASS_DISCONNECT_CONTROL = 70
CLASS_LIMITER = 71

# 常用 OBIS 码：A.B.C.D.E.F
OBIS_CLOCK = (0, 0, 1, 0, 0, 255)
OBIS_SERIAL = (0, 0, 96, 1, 0, 255)
OBIS_ACTIVE_ENERGY_IMPORT = (1, 0, 1, 8, 0, 255)    # 正向有功总电能
OBIS_ACTIVE_ENERGY_EXPORT = (1, 0, 2, 8, 0, 255)    # 反向有功总电能
OBIS_ACTIVE_POWER_IMPORT = (1, 0, 1, 7, 0, 255)     # 瞬时正向有功功率
OBIS_VOLTAGE_L1 = (1, 0, 32, 7, 0, 255)             # A 相电压
OBIS_CURRENT_L1 = (1, 0, 31, 7, 0, 255)             # A 相电流
OBIS_FREQUENCY = (1, 0, 14, 7, 0, 255)              # 电网频率

OBIS_NAMES = {
    OBIS_CLOCK: "时钟",
    OBIS_SERIAL: "表号",
    OBIS_ACTIVE_ENERGY_IMPORT: "正向有功总电能",
    OBIS_ACTIVE_ENERGY_EXPORT: "反向有功总电能",
    OBIS_ACTIVE_POWER_IMPORT: "瞬时正向有功功率",
    OBIS_VOLTAGE_L1: "A相电压",
    OBIS_CURRENT_L1: "A相电流",
    OBIS_FREQUENCY: "电网频率",
}

# A-XDR 数据类型标签（IEC 62056-6-2）
AXDR_NULL = 0
AXDR_ARRAY = 1
AXDR_STRUCTURE = 2
AXDR_BOOLEAN = 3
AXDR_BIT_STRING = 4
AXDR_DOUBLE_LONG = 5            # int32
AXDR_DOUBLE_LONG_UNSIGNED = 6   # uint32
AXDR_FLOATING_POINT = 7         # float32（旧式）
AXDR_OCTET_STRING = 9
AXDR_VISIBLE_STRING = 10
AXDR_UTF8_STRING = 12
AXDR_BCD = 13
AXDR_INTEGER = 15               # int8
AXDR_LONG = 16                  # int16
AXDR_UNSIGNED = 17              # uint8
AXDR_LONG_UNSIGNED = 18         # uint16
AXDR_LONG64 = 20                # int64
AXDR_LONG64_UNSIGNED = 21       # uint64
AXDR_ENUM = 22
AXDR_FLOAT32 = 23
AXDR_FLOAT64 = 24
AXDR_DATE_TIME = 25             # 12 字节
AXDR_DATE = 26                  # 5 字节
AXDR_TIME = 27                  # 4 字节

_AXDR_FIXED = {  # 标签 -> (struct 格式, 字节数)，大端
    AXDR_BOOLEAN: (">B", 1),
    AXDR_DOUBLE_LONG: (">i", 4),
    AXDR_DOUBLE_LONG_UNSIGNED: (">I", 4),
    AXDR_FLOATING_POINT: (">f", 4),
    AXDR_BCD: (">b", 1),
    AXDR_INTEGER: (">b", 1),
    AXDR_LONG: (">h", 2),
    AXDR_UNSIGNED: (">B", 1),
    AXDR_LONG_UNSIGNED: (">H", 2),
    AXDR_LONG64: (">q", 8),
    AXDR_LONG64_UNSIGNED: (">Q", 8),
    AXDR_ENUM: (">B", 1),
    AXDR_FLOAT32: (">f", 4),
    AXDR_FLOAT64: (">d", 8),
}
_AXDR_STRING = {AXDR_OCTET_STRING, AXDR_VISIBLE_STRING, AXDR_UTF8_STRING}
_AXDR_RAW_FIXED = {AXDR_DATE_TIME: 12, AXDR_DATE: 5, AXDR_TIME: 4}

# APDU 标签（LN 关联）
APDU_GET_REQUEST = 0xC0
APDU_SET_REQUEST = 0xC1
APDU_EVENT_NOTIFICATION = 0xC2
APDU_ACTION_REQUEST = 0xC3
APDU_GET_RESPONSE = 0xC4
APDU_SET_RESPONSE = 0xC5
APDU_ACTION_RESPONSE = 0xC7
APDU_EXCEPTION_RESPONSE = 0xD8

# Data-Access-Result（GET 失败 / SET 结果）
RESULT_SUCCESS = 0
RESULT_HARDWARE_FAULT = 1
RESULT_TEMPORARY_FAILURE = 2
RESULT_READ_WRITE_DENIED = 3
RESULT_OBJECT_UNDEFINED = 4
RESULT_OBJECT_CLASS_INCONSISTENT = 9
RESULT_OBJECT_UNAVAILABLE = 11
RESULT_TYPE_UNMATCHED = 12
RESULT_SCOPE_OF_ACCESS_VIOLATED = 13
RESULT_DATA_BLOCK_UNAVAILABLE = 14
RESULT_LONG_GET_ABORTED = 15
RESULT_NO_LONG_GET_IN_PROGRESS = 16
RESULT_LONG_SET_ABORTED = 17
RESULT_NO_LONG_SET_IN_PROGRESS = 18
RESULT_OTHER_REASON = 250


# ---------------------------------------------------------------- CRC
def crc16_x25(data: bytes) -> int:
    """CRC-16/X25：多项式 0x1021（反射 0x8408），初值/异或值 0xFFFF。

    校验值："123456789" -> 0x906E。HDLC 的 HCS/FCS 即此算法，
    传输时低字节在前。
    """
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


# ---------------------------------------------------------------- 地址
def encode_hdlc_address(address: int, size: int = 1) -> bytes:
    """HDLC 地址编码：每字节低位是扩展位，最后一字节为 1，其余为 0，
    地址本身占每字节高 7 位，高位组在前。

    例：客户机 16 -> 0x21；服务器逻辑设备 1 -> 0x03；
    两字节地址 0x0065（逻辑 0 + 物理 101）-> 00 CB。
    """
    if size not in (1, 2, 4):
        raise ValueError("HDLC 地址长度只能是 1/2/4 字节")
    if not 0 <= address < (1 << (7 * size)):
        raise ValueError("地址超出长度能表示的范围")
    groups = [(address >> (7 * (size - 1 - i))) & 0x7F for i in range(size)]
    return bytes((g << 1) | (1 if i == size - 1 else 0)
                 for i, g in enumerate(groups))


def decode_hdlc_address(raw: bytes, offset: int = 0):
    """从 offset 处解一个 HDLC 地址，返回 (地址值, 下一偏移)。"""
    value = 0
    pos = offset
    while True:
        if pos >= len(raw):
            raise ValueError("HDLC 地址不完整")
        byte = raw[pos]
        pos += 1
        value = (value << 7) | (byte >> 1)
        if byte & 1:
            return value, pos
        if pos - offset >= 4:
            raise ValueError("HDLC 地址过长")


# ---------------------------------------------------------------- HDLC 帧
@dataclass
class HdlcFrame:
    destination: int
    source: int
    control: int
    info: bytes = b""        # 信息域（含 LLC 头 + APDU），无信息帧为空
    segmented: bool = False  # 帧格式域的分段位

    @property
    def is_information(self) -> bool:
        return self.control & 0x01 == 0

    @property
    def send_sequence(self) -> int:      # I 帧 N(S)
        return (self.control >> 1) & 0x07

    @property
    def receive_sequence(self) -> int:   # I/S 帧 N(R)
        return (self.control >> 5) & 0x07


def i_frame_control(send_seq: int, receive_seq: int, poll: bool = True) -> int:
    """I 帧控制域：0 N(S)(3位) P/F N(R)(3位)。"""
    return ((receive_seq & 7) << 5) | (0x10 if poll else 0) | ((send_seq & 7) << 1)


def build_hdlc_frame(destination: int, source: int, control: int,
                     info: bytes = b"", dest_size: int = 1,
                     src_size: int = 1, segmented: bool = False) -> bytes:
    """组 HDLC 帧：7E 帧格式(2) 目的地址 源地址 控制 [HCS] [信息] FCS 7E。

    帧格式域高 4 位固定 1010，接着分段位，低 11 位是两标志之间
    的总字节数。有信息域时才有 HCS（护帧头），FCS 护全帧。
    """
    dest = encode_hdlc_address(destination, dest_size)
    src = encode_hdlc_address(source, src_size)
    header_len = 2 + len(dest) + len(src) + 1
    total = header_len + (2 if info else 0) + len(info) + 2
    if total > 0x7FF:
        raise ValueError("帧长超过 11 位长度域（2047），需分段")
    frame_format = 0xA000 | (0x0800 if segmented else 0) | total
    header = frame_format.to_bytes(2, "big") + dest + src + bytes([control])
    body = header
    if info:
        body += crc16_x25(header).to_bytes(2, "little") + info
    body += crc16_x25(body).to_bytes(2, "little")
    return b"\x7e" + body + b"\x7e"


def parse_hdlc_frame(frame: bytes) -> HdlcFrame:
    """解析 HDLC 帧，校验标志、长度、HCS、FCS。错误抛 ValueError。"""
    if len(frame) < 8 or frame[0] != FLAG or frame[-1] != FLAG:
        raise ValueError("HDLC 帧应以 0x7E 定界")
    body = frame[1:-1]
    frame_format = int.from_bytes(body[:2], "big")
    if frame_format >> 12 != 0xA:
        raise ValueError("帧格式域高 4 位应为 1010")
    if (frame_format & 0x7FF) != len(body):
        raise ValueError("帧格式长度与实际不符")
    destination, pos = decode_hdlc_address(body, 2)
    source, pos = decode_hdlc_address(body, pos)
    control = body[pos]
    pos += 1
    if crc16_x25(body[:-2]) != int.from_bytes(body[-2:], "little"):
        raise ValueError("FCS 校验错误")
    info = b""
    if len(body) > pos + 2:  # 还有 HCS + 信息域
        if crc16_x25(body[:pos]) != int.from_bytes(body[pos:pos + 2], "little"):
            raise ValueError("HCS 校验错误")
        info = body[pos + 2:-2]
    elif len(body) != pos + 2:
        raise ValueError("帧太短，缺 FCS")
    return HdlcFrame(destination, source, control, info,
                     segmented=bool(frame_format & 0x0800))


def build_snrm(destination: int = SERVER_LOGICAL_DEVICE,
               source: int = CLIENT_PUBLIC) -> bytes:
    """SNRM 建链请求（无信息域的简化版；真实表常带参数协商信息域）。"""
    return build_hdlc_frame(destination, source, CTRL_SNRM)


def build_ua(destination: int = CLIENT_PUBLIC,
             source: int = SERVER_LOGICAL_DEVICE) -> bytes:
    """UA 建链应答。"""
    return build_hdlc_frame(destination, source, CTRL_UA)


def wrap_apdu(apdu: bytes, destination: int, source: int,
              send_seq: int = 0, receive_seq: int = 0,
              from_client: bool = True) -> bytes:
    """APDU 加 LLC 头后装进 I 帧。"""
    llc = LLC_CLIENT_TO_SERVER if from_client else LLC_SERVER_TO_CLIENT
    return build_hdlc_frame(destination, source,
                            i_frame_control(send_seq, receive_seq),
                            llc + apdu)


def unwrap_apdu(frame: HdlcFrame) -> bytes:
    """从 I 帧信息域剥 LLC 头，返回 APDU。"""
    if len(frame.info) < 3 or frame.info[:2] != b"\xe6\xe6" \
            and frame.info[:2] != b"\xe6\xe7":
        raise ValueError("信息域缺少 LLC 头 E6 E6/E7 00")
    return frame.info[3:]


# ---------------------------------------------------------------- OBIS
def encode_obis(obis) -> bytes:
    """OBIS 六元组或 "1.0.1.8.0.255" 字符串 -> 6 字节。"""
    if isinstance(obis, str):
        parts = obis.split(".")
        if len(parts) != 6:
            raise ValueError("OBIS 应为 A.B.C.D.E.F 六段")
        obis = tuple(int(p) for p in parts)
    if len(obis) != 6 or any(not 0 <= v <= 255 for v in obis):
        raise ValueError("OBIS 每段应为 0~255")
    return bytes(obis)


def decode_obis(raw: bytes) -> tuple:
    if len(raw) < 6:
        raise ValueError("OBIS 需 6 字节")
    return tuple(raw[:6])


def format_obis(obis) -> str:
    return ".".join(str(v) for v in decode_obis(encode_obis(obis)))


# ---------------------------------------------------------------- A-XDR
def _encode_length(length: int) -> bytes:
    """A-XDR 长度：<128 一字节；否则 0x80|字节数 + 大端长度。"""
    if length < 128:
        return bytes([length])
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _decode_length(raw: bytes, offset: int):
    first = raw[offset]
    if first < 128:
        return first, offset + 1
    count = first & 0x7F
    return int.from_bytes(raw[offset + 1:offset + 1 + count], "big"), \
        offset + 1 + count


def encode_axdr(tag: int, value=None) -> bytes:
    """编码一个 A-XDR 值。数组/结构体的 value 是 [(标签, 值), ...]。"""
    if tag == AXDR_NULL:
        return bytes([tag])
    if tag in (AXDR_ARRAY, AXDR_STRUCTURE):
        items = b"".join(encode_axdr(t, v) for t, v in value)
        return bytes([tag]) + _encode_length(len(value)) + items
    if tag == AXDR_BIT_STRING:
        # value = (位串字节, 位数)；位数缺省按整字节
        raw, bits = value if isinstance(value, tuple) else (value, len(value) * 8)
        return bytes([tag]) + _encode_length(bits) + raw
    if tag in _AXDR_STRING:
        raw = value.encode() if isinstance(value, str) else bytes(value)
        return bytes([tag]) + _encode_length(len(raw)) + raw
    if tag in _AXDR_RAW_FIXED:
        raw = bytes(value)
        if len(raw) != _AXDR_RAW_FIXED[tag]:
            raise ValueError(f"标签 {tag} 需 {_AXDR_RAW_FIXED[tag]} 字节")
        return bytes([tag]) + raw
    if tag in _AXDR_FIXED:
        fmt, _size = _AXDR_FIXED[tag]
        if tag == AXDR_BOOLEAN:
            value = 1 if value else 0
        return bytes([tag]) + struct.pack(fmt, value)
    raise ValueError(f"不支持的 A-XDR 标签 {tag}")


def decode_axdr(raw: bytes, offset: int = 0):
    """解码一个 A-XDR 值，返回 (标签, 值, 下一偏移)。

    数组/结构体返回 [(标签, 值), ...]；字符串类返回 bytes
    （visible/utf8 已解成 str）；date-time 等返回原始字节。
    """
    if offset >= len(raw):
        raise ValueError("A-XDR 数据不完整")
    tag = raw[offset]
    pos = offset + 1
    if tag == AXDR_NULL:
        return tag, None, pos
    if tag in (AXDR_ARRAY, AXDR_STRUCTURE):
        count, pos = _decode_length(raw, pos)
        items = []
        for _ in range(count):
            t, v, pos = decode_axdr(raw, pos)
            items.append((t, v))
        return tag, items, pos
    if tag == AXDR_BIT_STRING:
        bits, pos = _decode_length(raw, pos)
        size = (bits + 7) // 8
        return tag, (raw[pos:pos + size], bits), pos + size
    if tag in _AXDR_STRING:
        size, pos = _decode_length(raw, pos)
        data = raw[pos:pos + size]
        if len(data) != size:
            raise ValueError("A-XDR 字符串不完整")
        if tag in (AXDR_VISIBLE_STRING, AXDR_UTF8_STRING):
            data = data.decode()
        return tag, data, pos + size
    if tag in _AXDR_RAW_FIXED:
        size = _AXDR_RAW_FIXED[tag]
        return tag, raw[pos:pos + size], pos + size
    if tag in _AXDR_FIXED:
        fmt, size = _AXDR_FIXED[tag]
        value = struct.unpack(fmt, raw[pos:pos + size])[0]
        if tag == AXDR_BOOLEAN:
            value = bool(value)
        return tag, value, pos + size
    raise ValueError(f"不支持的 A-XDR 标签 {tag}")


def encode_date_time(year, month, day, hour=0, minute=0, second=0,
                     hundredths=0, deviation=0x8000, clock_status=0xFF) -> bytes:
    """COSEM date-time 12 字节：年(2) 月 日 星期 时 分 秒 百分秒
    时区偏差(2, 分钟) 时钟状态。星期 1=周一..7=周日，0xFF=未指定；
    偏差 0x8000=未指定。不含 A-XDR 标签，encode_axdr 时作值传入。"""
    return (year.to_bytes(2, "big")
            + bytes([month, day, 0xFF, hour, minute, second, hundredths])
            + deviation.to_bytes(2, "big", signed=False)
            + bytes([clock_status]))


# ---------------------------------------------------------------- 服务 APDU
def _invoke_byte(invoke_id: int = 1, priority: bool = True,
                 confirmed: bool = True) -> int:
    """Invoke-Id-And-Priority：bit7 优先级，bit6 确认服务，低 4 位调用号。
    常用值 0xC1 = 高优先级 + 确认 + 调用号 1。"""
    return (0x80 if priority else 0) | (0x40 if confirmed else 0) \
        | (invoke_id & 0x0F)


def _attribute_descriptor(class_id: int, obis, attribute: int) -> bytes:
    """属性描述符：类号(2,大端) + OBIS(6) + 属性号(1)。"""
    return class_id.to_bytes(2, "big") + encode_obis(obis) + bytes([attribute])


def build_get_request(class_id: int, obis, attribute: int = 2,
                      invoke_id: int = 1) -> bytes:
    """GET-Request-Normal：C0 01 调用号 描述符 00(无访问选择)。"""
    return (bytes([APDU_GET_REQUEST, 0x01, _invoke_byte(invoke_id)])
            + _attribute_descriptor(class_id, obis, attribute) + b"\x00")


def build_get_response(tag: int, value, invoke_id: int = 1) -> bytes:
    """GET-Response-Normal 成功：C4 01 调用号 00(数据) A-XDR 值。"""
    return (bytes([APDU_GET_RESPONSE, 0x01, _invoke_byte(invoke_id), 0x00])
            + encode_axdr(tag, value))


def build_get_error_response(result: int, invoke_id: int = 1) -> bytes:
    """GET-Response-Normal 失败：C4 01 调用号 01(结果码) 结果码。"""
    return bytes([APDU_GET_RESPONSE, 0x01, _invoke_byte(invoke_id),
                  0x01, result])


def build_set_request(class_id: int, obis, attribute: int,
                      tag: int, value, invoke_id: int = 1) -> bytes:
    """SET-Request-Normal：C1 01 调用号 描述符 00(无访问选择) A-XDR 值。"""
    return (bytes([APDU_SET_REQUEST, 0x01, _invoke_byte(invoke_id)])
            + _attribute_descriptor(class_id, obis, attribute) + b"\x00"
            + encode_axdr(tag, value))


def build_set_response(result: int = RESULT_SUCCESS, invoke_id: int = 1) -> bytes:
    """SET-Response-Normal：C5 01 调用号 结果码。"""
    return bytes([APDU_SET_RESPONSE, 0x01, _invoke_byte(invoke_id), result])


def build_action_request(class_id: int, obis, method: int,
                         tag=None, value=None, invoke_id: int = 1) -> bytes:
    """ACTION-Request-Normal：C3 01 调用号 方法描述符
    01+A-XDR 参数（无参数时 00）。如拉合闸 DisconnectControl 方法 1/2。"""
    body = (bytes([APDU_ACTION_REQUEST, 0x01, _invoke_byte(invoke_id)])
            + _attribute_descriptor(class_id, obis, method))
    return body + (b"\x00" if tag is None else b"\x01" + encode_axdr(tag, value))


def build_action_response(result: int = RESULT_SUCCESS,
                          invoke_id: int = 1) -> bytes:
    """ACTION-Response-Normal（无返回数据）：C7 01 调用号 结果码 00。"""
    return bytes([APDU_ACTION_RESPONSE, 0x01, _invoke_byte(invoke_id),
                  result, 0x00])


@dataclass
class ServiceRequest:
    service: int        # APDU 标签 C0/C1/C3
    invoke_id: int
    class_id: int
    obis: tuple
    attribute: int      # GET/SET 是属性号，ACTION 是方法号
    value: tuple = None  # SET/ACTION 参数 (A-XDR 标签, 值)，无则 None


def parse_service_request(apdu: bytes) -> ServiceRequest:
    """解析 GET/SET/ACTION-Request-Normal（类型 01）。"""
    if len(apdu) < 13 or apdu[0] not in (APDU_GET_REQUEST, APDU_SET_REQUEST,
                                         APDU_ACTION_REQUEST):
        raise ValueError("不是 GET/SET/ACTION 请求")
    if apdu[1] != 0x01:
        raise ValueError("只支持 Normal 类型（01），不支持块传输/列表")
    class_id = int.from_bytes(apdu[3:5], "big")
    obis = decode_obis(apdu[5:11])
    attribute = apdu[11]
    value = None
    if apdu[0] in (APDU_GET_REQUEST, APDU_SET_REQUEST):
        if apdu[12] != 0x00:
            raise ValueError("不支持访问选择（selective access）")
        if apdu[0] == APDU_SET_REQUEST:
            tag, val, _ = decode_axdr(apdu, 13)
            value = (tag, val)
    elif apdu[12] == 0x01:  # ACTION 带参数
        tag, val, _ = decode_axdr(apdu, 13)
        value = (tag, val)
    return ServiceRequest(apdu[0], apdu[2] & 0x0F, class_id, obis,
                          attribute, value)


def parse_get_response(apdu: bytes):
    """解析 GET-Response-Normal，返回 (调用号, A-XDR 标签, 值)。
    失败结果抛 RuntimeError 并带结果码。"""
    if len(apdu) < 5 or apdu[0] != APDU_GET_RESPONSE or apdu[1] != 0x01:
        raise ValueError("不是 GET-Response-Normal")
    invoke_id = apdu[2] & 0x0F
    if apdu[3] == 0x01:
        raise RuntimeError(f"GET 失败，Data-Access-Result={apdu[4]}")
    if apdu[3] != 0x00:
        raise ValueError("GET 应答选择字节应为 00（数据）或 01（结果）")
    tag, value, _ = decode_axdr(apdu, 4)
    return invoke_id, tag, value
