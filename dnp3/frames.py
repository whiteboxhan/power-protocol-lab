"""DNP3（IEEE 1815）帧的构造与解析：数据链路层 + 传输层 + 应用层。

三层结构（EPA 模型，源于 IEC 60870-5 的 FT3 帧格式）：
- 数据链路层：05 64 起始，长度/控制/目的/源地址，头部 CRC；
  用户数据每 16 字节一块、每块跟 2 字节 CRC。地址与 CRC 均小端。
- 传输层：1 字节头（FIR/FIN/6 位序号），把长应用报文切成链路段。
- 应用层：应用控制字节 + 功能码 + 对象（组/变体/限定符/范围/数据），
  应答多 2 字节内部指示 IIN。主站（Master）轮询子站（Outstation，
  RTU/IED），子站也可发非请求应答（Unsolicited）上报事件。

CRC 是 CRC-16/DNP：多项式 0x3D65（反射实现 0xA6BC）、初值 0、
结果取反，校验值：crc(b"123456789") == 0xEA82。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

START = b"\x05\x64"
MAX_USER_DATA = 250            # 长度字段上限 255 = 5 + 250
BROADCAST_ADDRESS = 0xFFFF

# 链路层功能码（控制字节低 4 位，含义分主/从站）
LINK_PRIMARY_FUNCTIONS = {
    0: "RESET_LINK_STATES", 2: "TEST_LINK_STATES",
    3: "CONFIRMED_USER_DATA", 4: "UNCONFIRMED_USER_DATA",
    9: "REQUEST_LINK_STATUS",
}
LINK_SECONDARY_FUNCTIONS = {
    0: "ACK", 1: "NACK", 11: "LINK_STATUS", 15: "NOT_SUPPORTED",
}

# 应用层功能码
FC_CONFIRM = 0x00
FC_READ = 0x01
FC_WRITE = 0x02
FC_SELECT = 0x03
FC_OPERATE = 0x04
FC_DIRECT_OPERATE = 0x05
FC_DIRECT_OPERATE_NR = 0x06    # 直接操作、不要求应答
FC_COLD_RESTART = 0x0D
FC_WARM_RESTART = 0x0E
FC_ENABLE_UNSOLICITED = 0x14
FC_DISABLE_UNSOLICITED = 0x15
FC_ASSIGN_CLASS = 0x16
FC_RESPONSE = 0x81
FC_UNSOLICITED_RESPONSE = 0x82

FUNCTION_NAMES = {
    0x00: "CONFIRM", 0x01: "READ", 0x02: "WRITE", 0x03: "SELECT",
    0x04: "OPERATE", 0x05: "DIRECT_OPERATE", 0x06: "DIRECT_OPERATE_NR",
    0x0D: "COLD_RESTART", 0x0E: "WARM_RESTART",
    0x14: "ENABLE_UNSOLICITED", 0x15: "DISABLE_UNSOLICITED",
    0x16: "ASSIGN_CLASS", 0x81: "RESPONSE", 0x82: "UNSOLICITED_RESPONSE",
}

# 常用对象组/变体
OBJECT_NAMES = {
    (1, 1): "数字输入·打包位", (1, 2): "数字输入·带标志",
    (2, 1): "数字输入事件·无时标", (2, 2): "数字输入事件·绝对时标",
    (10, 1): "数字输出·打包位", (10, 2): "数字输出·带标志",
    (12, 1): "数字输出命令 CROB",
    (20, 1): "计数器·32位带标志", (30, 1): "模拟输入·32位整数带标志",
    (30, 2): "模拟输入·16位整数带标志", (30, 5): "模拟输入·浮点带标志",
    (32, 1): "模拟输入事件·32位", (40, 1): "模拟输出状态·32位带标志",
    (41, 1): "模拟输出命令·32位", (50, 1): "时间与日期",
    (60, 1): "Class 0 静态数据", (60, 2): "Class 1 事件",
    (60, 3): "Class 2 事件", (60, 4): "Class 3 事件",
    (80, 1): "内部指示 IIN",
}

# 点标志字节（g1v2/g10v2 等）：bit7 是状态，低位是质量标志
FLAG_ONLINE = 0x01
FLAG_RESTART = 0x02
FLAG_COMM_LOST = 0x04
FLAG_REMOTE_FORCED = 0x08
FLAG_LOCAL_FORCED = 0x10
FLAG_STATE = 0x80

# CROB 控制码：高 2 位 TCC（01=跳闸 trip，10=合闸 close），
# 低 4 位操作类型（1 脉冲开 2 脉冲关 3 锁存开 4 锁存关）
CROB_PULSE_ON = 0x01
CROB_PULSE_OFF = 0x02
CROB_LATCH_ON = 0x03
CROB_LATCH_OFF = 0x04
CROB_TRIP = 0x41               # TCC=01 + 脉冲开
CROB_CLOSE = 0x81              # TCC=10 + 脉冲开

# CROB 应答状态码（节选）
CROB_STATUS = {0: "SUCCESS", 1: "TIMEOUT", 2: "NO_SELECT",
               3: "FORMAT_ERROR", 4: "NOT_SUPPORTED", 7: "LOCAL"}

# IIN（内部指示）位定义：应答固定带 2 字节
IIN1_CLASS1_EVENTS = 0x02
IIN1_CLASS2_EVENTS = 0x04
IIN1_CLASS3_EVENTS = 0x08
IIN1_NEED_TIME = 0x10
IIN1_DEVICE_TROUBLE = 0x40
IIN1_DEVICE_RESTART = 0x80
IIN2_NO_FUNC_SUPPORT = 0x01
IIN2_OBJECT_UNKNOWN = 0x02
IIN2_PARAMETER_ERROR = 0x04


def dnp3_crc(data: bytes) -> int:
    """CRC-16/DNP：反射多项式 0xA6BC，初值 0，结果取反。"""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA6BC if crc & 1 else crc >> 1
    return (~crc) & 0xFFFF


# ---------- 数据链路层 ----------

def make_control(from_master: bool, primary: bool, function: int,
                 fcb: bool = False, fcv: bool = False,
                 dfc: bool = False) -> int:
    """拼控制字节：DIR|PRM|FCB/保留|FCV/DFC|功能码(4位)。

    主站发用户数据常用 0xC4（DIR=1,PRM=1,功能4 非确认用户数据），
    子站应答常用 0x44（DIR=0,PRM=1,功能4）。从站帧（PRM=0）里
    bit5 保留为 0、bit4 是 DFC（数据流控制，缓冲满置 1）。
    """
    if not 0 <= function <= 15:
        raise ValueError("链路功能码是 4 位")
    control = function
    if from_master:
        control |= 0x80
    if primary:
        control |= 0x40
        if fcb:
            control |= 0x20
        if fcv:
            control |= 0x10
    elif dfc:
        control |= 0x10
    return control


@dataclass
class LinkFrame:
    dest: int
    src: int
    control: int
    user_data: bytes = b""

    @property
    def from_master(self) -> bool:
        return bool(self.control & 0x80)

    @property
    def primary(self) -> bool:
        return bool(self.control & 0x40)

    @property
    def function(self) -> int:
        return self.control & 0x0F

    @property
    def function_name(self) -> str:
        table = LINK_PRIMARY_FUNCTIONS if self.primary \
            else LINK_SECONDARY_FUNCTIONS
        return table.get(self.function, f"FUNC_{self.function}")


def build_link_frame(dest: int, src: int, user_data: bytes = b"",
                     control: int | None = None) -> bytes:
    """组链路帧：05 64 长度 控制 目的(小端) 源(小端) 头CRC
    [用户数据≤16B + CRC]...。长度 = 5 + 用户数据长（不含 CRC）。"""
    if len(user_data) > MAX_USER_DATA:
        raise ValueError("单帧用户数据最多 250 字节，长报文走传输层分段")
    if control is None:        # 默认主站非确认用户数据
        control = make_control(True, True, 4)
    header = (START + bytes([5 + len(user_data), control])
              + struct.pack("<HH", dest, src))
    frame = bytearray(header)
    frame += struct.pack("<H", dnp3_crc(header))
    for i in range(0, len(user_data), 16):
        block = user_data[i:i + 16]
        frame += block
        frame += struct.pack("<H", dnp3_crc(block))
    return bytes(frame)


def parse_link_frame(frame: bytes) -> LinkFrame:
    """解析链路帧，逐块校验 CRC。错误抛 ValueError。"""
    if len(frame) < 10:
        raise ValueError("帧太短（头部至少 10 字节）")
    if frame[:2] != START:
        raise ValueError("起始符应为 05 64")
    length = frame[2]
    if length < 5:
        raise ValueError("长度字段最小为 5")
    user_len = length - 5
    blocks = (user_len + 15) // 16
    if len(frame) != 10 + user_len + 2 * blocks:
        raise ValueError("长度字段与实际帧长不符")
    if dnp3_crc(frame[:8]) != struct.unpack("<H", frame[8:10])[0]:
        raise ValueError("头部 CRC 错误")
    user = bytearray()
    offset = 10
    remaining = user_len
    while remaining:
        take = min(16, remaining)
        block = frame[offset:offset + take]
        crc = struct.unpack("<H", frame[offset + take:offset + take + 2])[0]
        if dnp3_crc(block) != crc:
            raise ValueError("数据块 CRC 错误")
        user += block
        offset += take + 2
        remaining -= take
    dest, src = struct.unpack("<HH", frame[4:8])
    return LinkFrame(dest, src, frame[3], bytes(user))


# ---------- 传输层：1 字节头 FIR|FIN|序号(6位) ----------

def transport_header(seq: int, first: bool = True, final: bool = True) -> int:
    if not 0 <= seq <= 63:
        raise ValueError("传输层序号是 6 位")
    return (0x80 if first else 0) | (0x40 if final else 0) | seq


def segment_application(app: bytes, start_seq: int = 0,
                        max_segment: int = MAX_USER_DATA - 1) -> list[bytes]:
    """把应用报文切成传输段（每段 = 传输头 + 数据），
    每段可直接塞进一帧链路用户数据。单段时头为 0xC0|seq。"""
    chunks = [app[i:i + max_segment]
              for i in range(0, len(app), max_segment)] or [b""]
    segments = []
    for i, chunk in enumerate(chunks):
        header = transport_header((start_seq + i) & 0x3F,
                                  first=i == 0,
                                  final=i == len(chunks) - 1)
        segments.append(bytes([header]) + chunk)
    return segments


# ---------- 应用层 ----------

@dataclass
class AppMessage:
    function: int
    seq: int                       # 应用序号 4 位，请求/应答配对
    objects: bytes = b""           # 对象区原始字节
    confirm: bool = False          # CON：要求对方确认
    unsolicited: bool = False      # UNS：非请求应答
    iin: tuple[int, int] | None = None   # 应答才有 (IIN1, IIN2)

    @property
    def function_name(self) -> str:
        return FUNCTION_NAMES.get(self.function, f"FC_{self.function:#04x}")


def _app_control(seq: int, confirm: bool, unsolicited: bool) -> int:
    if not 0 <= seq <= 15:
        raise ValueError("应用序号是 4 位")
    # 单分片应用报文 FIR=FIN=1
    return 0xC0 | (0x20 if confirm else 0) \
        | (0x10 if unsolicited else 0) | seq


def build_app_request(function: int, objects: bytes = b"",
                      seq: int = 0, confirm: bool = False) -> bytes:
    """应用请求：应用控制 + 功能码 + 对象区。"""
    return bytes([_app_control(seq, confirm, False), function]) + objects


def build_app_response(objects: bytes = b"", seq: int = 0,
                       iin: tuple[int, int] = (0, 0),
                       unsolicited: bool = False,
                       confirm: bool = False) -> bytes:
    """应用应答：应用控制 + 功能码(0x81/0x82) + IIN 两字节 + 对象区。"""
    function = FC_UNSOLICITED_RESPONSE if unsolicited else FC_RESPONSE
    return (bytes([_app_control(seq, confirm, unsolicited), function])
            + bytes(iin) + objects)


def parse_app_message(app: bytes) -> AppMessage:
    if len(app) < 2:
        raise ValueError("应用报文太短")
    control, function = app[0], app[1]
    msg = AppMessage(function=function, seq=control & 0x0F,
                     confirm=bool(control & 0x20),
                     unsolicited=bool(control & 0x10))
    if function in (FC_RESPONSE, FC_UNSOLICITED_RESPONSE):
        if len(app) < 4:
            raise ValueError("应答缺少 IIN 两字节")
        msg.iin = (app[2], app[3])
        msg.objects = app[4:]
    else:
        msg.objects = app[2:]
    return msg


# ---------- 对象头与常用请求 ----------

def object_header_all(group: int, variation: int) -> bytes:
    """组/变体 + 限定符 0x06（无范围字段 = 全部对象）。类轮询用它。"""
    return bytes([group, variation, 0x06])


def object_header_range(group: int, variation: int,
                        start: int, stop: int) -> bytes:
    """组/变体 + 限定符 0x00 + 起止索引（各 1 字节，闭区间）。"""
    if not (0 <= start <= stop <= 255):
        raise ValueError("1 字节索引范围需 0<=start<=stop<=255")
    return bytes([group, variation, 0x00, start, stop])


def class_poll(classes=(0, 1, 2, 3), seq: int = 0) -> bytes:
    """类数据轮询请求（应用层字节）：READ + g60v1..v4。
    (0,1,2,3) 全读叫完整性轮询（integrity poll），上线先来一轮。"""
    objects = b"".join(object_header_all(60, c + 1) for c in classes)
    return build_app_request(FC_READ, objects, seq=seq)


def read_points(group: int, variation: int, start: int, stop: int,
                seq: int = 0) -> bytes:
    """按索引范围读点，如 read_points(30, 1, 0, 3) 读 4 个模拟输入。"""
    return build_app_request(
        FC_READ, object_header_range(group, variation, start, stop), seq=seq)


@dataclass
class Crob:
    """g12v1 数字输出命令（11 字节）：控制码/次数/开时长/关时长/状态。"""
    control_code: int
    count: int = 1
    on_time_ms: int = 0
    off_time_ms: int = 0
    status: int = 0

    def encode(self) -> bytes:
        return struct.pack("<BBIIB", self.control_code, self.count,
                           self.on_time_ms, self.off_time_ms, self.status)

    @classmethod
    def decode(cls, raw: bytes) -> "Crob":
        if len(raw) != 11:
            raise ValueError("CROB 固定 11 字节")
        return cls(*struct.unpack("<BBIIB", raw))


def crob_object(index: int, crob: Crob) -> bytes:
    """g12v1 对象：限定符 0x17（1 字节索引前缀 + 1 字节个数）。"""
    if not 0 <= index <= 255:
        raise ValueError("索引超出 1 字节")
    return bytes([12, 1, 0x17, 1, index]) + crob.encode()


def build_crob_request(function: int, index: int, control_code: int,
                       seq: int = 0, count: int = 1,
                       on_time_ms: int = 0, off_time_ms: int = 0) -> bytes:
    """遥控请求：function 取 SELECT/OPERATE/DIRECT_OPERATE。
    选控（SBO）先 SELECT 再 OPERATE，两帧 CROB 必须完全一致。"""
    if function not in (FC_SELECT, FC_OPERATE, FC_DIRECT_OPERATE,
                        FC_DIRECT_OPERATE_NR):
        raise ValueError("遥控功能码应为 SELECT/OPERATE/DIRECT_OPERATE")
    return build_app_request(
        function,
        crob_object(index, Crob(control_code, count, on_time_ms,
                                off_time_ms)),
        seq=seq)


# ---------- 点数据编解码 ----------

def encode_binary_flag(state: bool, flags: int = FLAG_ONLINE) -> int:
    """g1v2/g10v2 单点 1 字节：bit7 状态 + 低位质量标志。"""
    return (FLAG_STATE if state else 0) | flags


def decode_binary_flag(byte: int) -> tuple[bool, int]:
    return bool(byte & FLAG_STATE), byte & 0x7F


def encode_analog_g30v1(value: int, flags: int = FLAG_ONLINE) -> bytes:
    """g30v1 单点 5 字节：标志 + 32 位有符号整数（小端）。"""
    return bytes([flags]) + struct.pack("<i", value)


def decode_analog_g30v1(raw: bytes) -> tuple[int, int]:
    """返回 (值, 标志)。"""
    if len(raw) != 5:
        raise ValueError("g30v1 单点固定 5 字节")
    return struct.unpack("<i", raw[1:])[0], raw[0]


# 每点数据字节数（无索引前缀时），供对象区切分
_POINT_SIZES = {(1, 2): 1, (10, 2): 1, (30, 1): 5, (30, 2): 3,
                (40, 1): 5, (12, 1): 11, (80, 1): 1}


@dataclass
class ObjectBlock:
    group: int
    variation: int
    qualifier: int
    start: int | None = None       # 范围限定符时有效
    stop: int | None = None
    points: list = field(default_factory=list)  # [(索引, 数据字节), ...]

    @property
    def name(self) -> str:
        return OBJECT_NAMES.get((self.group, self.variation),
                                f"g{self.group}v{self.variation}")


def parse_objects(data: bytes, with_data: bool) -> list[ObjectBlock]:
    """切分对象区。支持限定符 0x06（全部，无数据）、0x00（1 字节
    起止范围）、0x17（1 字节索引前缀 + 1 字节个数）。

    with_data=False 用于请求（只有对象头，如 READ）；
    True 用于应答/遥控（对象头后跟点数据，点长查 _POINT_SIZES，
    g2v1 事件每点为索引+标志字节）。"""
    blocks = []
    offset = 0
    while offset < len(data):
        if offset + 3 > len(data):
            raise ValueError("对象头不完整")
        group, variation, qualifier = data[offset:offset + 3]
        offset += 3
        block = ObjectBlock(group, variation, qualifier)
        if qualifier == 0x06:
            pass                                   # 全部对象，无范围
        elif qualifier == 0x00:
            block.start, block.stop = data[offset], data[offset + 1]
            offset += 2
            if with_data:
                size = _POINT_SIZES.get((group, variation))
                if size is None:
                    raise ValueError(f"未知点长 g{group}v{variation}")
                for index in range(block.start, block.stop + 1):
                    block.points.append(
                        (index, data[offset:offset + size]))
                    offset += size
        elif qualifier == 0x17:
            count = data[offset]
            offset += 1
            size = _POINT_SIZES.get((group, variation))
            if size is None and (group, variation) != (2, 1):
                raise ValueError(f"未知点长 g{group}v{variation}")
            for _ in range(count):
                index = data[offset]
                offset += 1
                if with_data:
                    point_len = 1 if (group, variation) == (2, 1) else size
                    block.points.append(
                        (index, data[offset:offset + point_len]))
                    offset += point_len
                else:
                    block.points.append((index, b""))
        else:
            raise ValueError(f"不支持的限定符 0x{qualifier:02X}")
        blocks.append(block)
    if offset != len(data):
        raise ValueError("对象区长度对不齐")
    return blocks


def wrap_frame(dest: int, src: int, app: bytes,
               from_master: bool = True, transport_seq: int = 0) -> bytes:
    """应用报文 -> 传输段 -> 链路帧（单段版，长报文先 segment）。"""
    segments = segment_application(app, transport_seq)
    if len(segments) != 1:
        raise ValueError("应用报文超长，需多帧发送")
    control = make_control(from_master, True, 4)
    return build_link_frame(dest, src, segments[0], control)


def unwrap_frame(frame: bytes) -> tuple[LinkFrame, AppMessage]:
    """链路帧 -> (链路帧, 应用报文)，剥掉 1 字节传输头。"""
    link = parse_link_frame(frame)
    if not link.user_data:
        raise ValueError("无用户数据（纯链路帧）")
    return link, parse_app_message(link.user_data[1:])
