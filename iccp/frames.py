"""ICCP/TASE.2 (IEC 60870-6) 块 1 报文的简化结构化构造与解析。

真实 ICCP 跑在 MMS (ISO 9506) 之上：数据点映射为 MMS 命名变量
(Named Variable)，数据集映射为命名变量表 (Named Variable List)，
周期/变位上送映射为 MMS 信息报告 (Information Report)，线上是
ASN.1 BER 编码。这里不实现 MMS/BER，只把语义骨架抽出来用一个
紧凑的二进制格式演示，方便看清每个字段：

    版本(1B=0x01) | 块号(1B) | 服务码(1B) | 调用号(2B,大端)
    | 条目数(2B,大端) | 条目...

条目 = 名称长度(1B) + 名称(UTF-8) + 值编码。值编码首字节是类型：
    0x00 无值（读请求里只报名字）
    0x01 模拟量 IndicationPoint(analog)：float32 大端 + 质量(1B) + 时标(4B)
    0x02 状态量 IndicationPoint(status)：状态(1B) + 质量(1B) + 时标(4B)
    0x03 离散控制 ControlPoint(discrete)：int16 大端 + 质量(1B) + 时标(4B)
    0x04 模拟设定 ControlPoint(setpoint)：float32 大端 + 质量(1B) + 时标(4B)

时标为 Unix 纪元秒（真实 ICCP 有扩展时标含毫秒与时标质量，
这里简化为 4 字节秒，0 表示无时标）。
"""
import struct
from dataclasses import dataclass, field
from enum import IntEnum

VERSION = 0x01

# 块 1 服务码（简化编号，非标准码值）
SVC_READ_REQUEST = 0x01     # 读一个或多个数据点
SVC_READ_RESPONSE = 0x02
SVC_WRITE_REQUEST = 0x03    # 写控制点/设定值
SVC_WRITE_RESPONSE = 0x04
SVC_REPORT = 0x05           # 数据集上送（对应 MMS 信息报告，无应答）
SVC_DEFINE_DATASET = 0x06   # 定义数据集：首条目为数据集名，其余为成员名
SVC_ERROR = 0xFF

# 错误码
ERR_UNKNOWN_POINT = 0x01    # 点名不存在
ERR_ACCESS_DENIED = 0x02    # 双边表未授权
ERR_WRONG_KIND = 0x03       # 类型不符（如对状态量写控制）
ERR_UNKNOWN_DATASET = 0x04

# 值类型
KIND_NONE = 0x00
KIND_ANALOG = 0x01
KIND_STATUS = 0x02
KIND_CONTROL = 0x03
KIND_SETPOINT = 0x04

KIND_NAMES = {KIND_ANALOG: "analog", KIND_STATUS: "status",
              KIND_CONTROL: "control", KIND_SETPOINT: "setpoint"}


class Validity(IntEnum):
    """质量：有效性（低 2 位）。"""
    VALID = 0       # 有效
    HELD = 1        # 保持（通信中断后冻结的旧值）
    SUSPECT = 2     # 可疑
    NOT_VALID = 3   # 无效


class CurrentSource(IntEnum):
    """质量：数据来源（次 2 位）。"""
    TELEMETERED = 0  # 遥测
    CALCULATED = 1   # 计算
    ENTERED = 2      # 人工置入
    ESTIMATED = 3    # 状态估计


class StatusState(IntEnum):
    """状态量取值（断路器/隔离开关双位置等）。"""
    OFF = 0
    ON = 1
    INTERMEDIATE = 2  # 中间态（分合闸过程中）
    INVALID = 3       # 双位置不一致


@dataclass(frozen=True)
class Quality:
    """ICCP 数据质量：有效性 + 来源 + 是否正常。

    编码为 1 字节：bit0-1 有效性，bit2-3 来源，bit4 异常标志
    （1=abnormal，如越限/变位告警），bit5 溢出，bit6 越范围。
    例：可疑 + 状态估计 + 异常 = 2 + (3<<2) + (1<<4) = 0x1E。
    """
    validity: Validity = Validity.VALID
    source: CurrentSource = CurrentSource.TELEMETERED
    abnormal: bool = False
    overflow: bool = False
    out_of_range: bool = False

    def encode(self) -> int:
        return (int(self.validity) | (int(self.source) << 2)
                | (int(self.abnormal) << 4) | (int(self.overflow) << 5)
                | (int(self.out_of_range) << 6))

    @classmethod
    def decode(cls, byte: int) -> "Quality":
        return cls(Validity(byte & 0x03), CurrentSource((byte >> 2) & 0x03),
                   bool(byte & 0x10), bool(byte & 0x20), bool(byte & 0x40))


@dataclass
class DataValue:
    """一个数据点的当前值：类型 + 数值 + 质量 + 时标。"""
    kind: int
    value: float | int
    quality: Quality = field(default_factory=Quality)
    timestamp: int = 0  # Unix 纪元秒，0=无时标

    @classmethod
    def analog(cls, value: float, quality: Quality = None,
               timestamp: int = 0) -> "DataValue":
        return cls(KIND_ANALOG, float(value), quality or Quality(), timestamp)

    @classmethod
    def status(cls, state: StatusState, quality: Quality = None,
               timestamp: int = 0) -> "DataValue":
        return cls(KIND_STATUS, int(state), quality or Quality(), timestamp)

    @classmethod
    def control(cls, value: int, timestamp: int = 0) -> "DataValue":
        return cls(KIND_CONTROL, int(value), Quality(), timestamp)

    @classmethod
    def setpoint(cls, value: float, timestamp: int = 0) -> "DataValue":
        return cls(KIND_SETPOINT, float(value), Quality(), timestamp)

    def encode(self) -> bytes:
        tail = bytes([self.quality.encode()]) + struct.pack(">I", self.timestamp)
        if self.kind in (KIND_ANALOG, KIND_SETPOINT):
            return bytes([self.kind]) + struct.pack(">f", self.value) + tail
        if self.kind == KIND_STATUS:
            return bytes([self.kind, self.value]) + tail
        if self.kind == KIND_CONTROL:
            return bytes([self.kind]) + struct.pack(">h", self.value) + tail
        raise ValueError(f"未知值类型 0x{self.kind:02X}")


def decode_value(raw: bytes, offset: int = 0):
    """从 raw[offset:] 解一个值，返回 (DataValue 或 None, 新偏移)。"""
    kind = raw[offset]
    offset += 1
    if kind == KIND_NONE:
        return None, offset
    if kind in (KIND_ANALOG, KIND_SETPOINT):
        value = struct.unpack(">f", raw[offset:offset + 4])[0]
        offset += 4
    elif kind == KIND_STATUS:
        value = raw[offset]
        offset += 1
    elif kind == KIND_CONTROL:
        value = struct.unpack(">h", raw[offset:offset + 2])[0]
        offset += 2
    else:
        raise ValueError(f"未知值类型 0x{kind:02X}")
    quality = Quality.decode(raw[offset])
    timestamp = struct.unpack(">I", raw[offset + 1:offset + 5])[0]
    return DataValue(kind, value, quality, timestamp), offset + 5


@dataclass
class Entry:
    name: str
    value: DataValue | None = None  # None 表示只报名字（读请求/数据集成员）


@dataclass
class Message:
    service: int
    invoke_id: int
    entries: list = field(default_factory=list)  # list[Entry]
    block: int = 1
    error_code: int = 0  # 仅 SVC_ERROR 时有意义，entries[0] 为出错点名


def build_message(service: int, invoke_id: int, entries: list,
                  block: int = 1, error_code: int = 0) -> bytes:
    """组一帧：头 7 字节 + 条目。错误帧在条目数后多 1 字节错误码。"""
    out = struct.pack(">BBBHH", VERSION, block, service, invoke_id,
                      len(entries))
    if service == SVC_ERROR:
        out += bytes([error_code])
    for entry in entries:
        name = entry.name.encode("utf-8")
        if len(name) > 255:
            raise ValueError("点名太长")
        out += bytes([len(name)]) + name
        out += entry.value.encode() if entry.value else bytes([KIND_NONE])
    return out


def parse_message(raw: bytes) -> Message:
    """解析一帧，格式不对抛 ValueError。"""
    if len(raw) < 7:
        raise ValueError("报文太短")
    version, block, service, invoke_id, count = struct.unpack(">BBBHH",
                                                              raw[:7])
    if version != VERSION:
        raise ValueError(f"版本应为 0x{VERSION:02X}，实际 0x{version:02X}")
    offset = 7
    error_code = 0
    if service == SVC_ERROR:
        error_code = raw[offset]
        offset += 1
    entries = []
    for _ in range(count):
        name_len = raw[offset]
        offset += 1
        name = raw[offset:offset + name_len].decode("utf-8")
        offset += name_len
        value, offset = decode_value(raw, offset)
        entries.append(Entry(name, value))
    if offset != len(raw):
        raise ValueError("报文有尾随多余字节")
    return Message(service, invoke_id, entries, block, error_code)


def build_read_request(invoke_id: int, names: list) -> bytes:
    """块 1 读请求：只列点名（对应 MMS Read 命名变量）。"""
    return build_message(SVC_READ_REQUEST, invoke_id,
                         [Entry(name) for name in names])


def build_write_request(invoke_id: int, values: dict) -> bytes:
    """块 1 写请求：{点名: DataValue}，多为控制点/设定值。"""
    return build_message(SVC_WRITE_REQUEST, invoke_id,
                         [Entry(name, value) for name, value in values.items()])


def build_define_dataset(invoke_id: int, dataset: "DataSet") -> bytes:
    """定义数据集：首条目数据集名，其余条目成员名（对应 MMS
    DefineNamedVariableList）。上送条件（周期/死区）属传输集属性，
    真实 ICCP 里单独写传输集对象，这里只演示成员定义。"""
    entries = [Entry(dataset.name)] + [Entry(m) for m in dataset.members]
    return build_message(SVC_DEFINE_DATASET, invoke_id, entries)


@dataclass
class DataSet:
    """数据集：一组数据点 + 上送条件（传输集 Transfer Set 的核心属性）。

    - interval：周期上送间隔秒，0 表示不周期上送；
    - report_by_exception：变位/越死区即上送（RBE）；
    - deadband：模拟量死区，变化量超过它才算变位；
    - integrity_interval：全数据周期校验上送间隔（防丢变位）。
    """
    name: str
    members: list
    interval: int = 0
    report_by_exception: bool = True
    deadband: float = 0.0
    integrity_interval: int = 0

    def should_report(self, old: DataValue, new: DataValue) -> bool:
        """RBE 判断：状态变化、质量变化、模拟量越死区都触发上送。"""
        if not self.report_by_exception:
            return False
        if old is None or old.kind != new.kind:
            return True
        if old.quality != new.quality:
            return True
        if new.kind in (KIND_ANALOG, KIND_SETPOINT):
            return abs(new.value - old.value) > self.deadband
        return new.value != old.value


@dataclass(frozen=True)
class Access:
    """双边表里一个点的授权：可读 / 可写（设定）/ 可控。"""
    read: bool = False
    write: bool = False
    control: bool = False


@dataclass
class BilateralTable:
    """双边表：两个调度中心事先谈好的数据交换合同。

    约定对端能看哪些点、能控哪些设备、支持哪些块、表版本号。
    不在表里的点一律拒绝——这是 ICCP 与站内规约最大的不同：
    先有合同，后有数据。双方各存一份，版本须一致才建链。
    """
    local_center: str
    remote_center: str
    version: int = 1
    entries: dict = field(default_factory=dict)  # 点名 -> Access
    supported_blocks: frozenset = frozenset({1})

    def grant(self, name: str, read: bool = True, write: bool = False,
              control: bool = False) -> None:
        self.entries[name] = Access(read, write, control)

    def check(self, name: str, action: str) -> bool:
        access = self.entries.get(name)
        return bool(access and getattr(access, action))

    def negotiate_blocks(self, other: "BilateralTable") -> set:
        """双方支持块的交集；双边表版本不一致直接抛错（建链失败）。"""
        if self.version != other.version:
            raise ValueError(
                f"双边表版本不一致：{self.version} vs {other.version}")
        return set(self.supported_blocks) & set(other.supported_blocks)
