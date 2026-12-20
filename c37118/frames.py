"""IEEE C37.118.2 PMU 同步相量帧的构造与解析。

帧骨架（所有帧型共用，大端序）：
    SYNC(2B) FRAMESIZE(2B) IDCODE(2B) SOC(4B) FRACSEC(4B) 数据 CHK(2B)
SYNC 第一字节恒 0xAA；第二字节高 3 位是帧型、低 4 位是版本号：
    数据 0x01 / 头 0x11 / CFG-1 0x21 / CFG-2 0x31 / 命令 0x41 / CFG-3 0x51
FRAMESIZE 是含 SYNC 与 CHK 的整帧字节数。SOC 是 UTC 秒（epoch），
FRACSEC 高字节是时间质量/闰秒标志、低 3 字节是秒内分数
（以配置帧 TIME_BASE 为分母，如 1000000 即微秒）。
CHK 是 CRC-CCITT（多项式 0x1021，初值 0xFFFF，即 CCITT-FALSE，
校验串 "123456789" 的结果为 0x29B1）。

数据帧里每台 PMU 一段：STAT(2B) + 相量 + FREQ + DFREQ(ROCOF)
+ 模拟量 + 数字量。相量/模拟量/频率用定点还是浮点、相量用
直角还是极坐标，由配置帧的 FORMAT 字决定，解析数据帧必须
先拿到配置——这是 C37.118 最核心的约定。
"""
import struct
from dataclasses import dataclass, field

SYNC_BYTE = 0xAA
FRAME_DATA, FRAME_HEADER = 0x0, 0x1
FRAME_CFG1, FRAME_CFG2, FRAME_CMD, FRAME_CFG3 = 0x2, 0x3, 0x4, 0x5
VERSION = 1  # SYNC 第二字节低 4 位，2005/2011 版常用 1

# 命令帧 CMD 码
CMD_TURN_OFF, CMD_TURN_ON = 1, 2
CMD_SEND_HEADER, CMD_SEND_CFG1, CMD_SEND_CFG2, CMD_SEND_CFG3 = 3, 4, 5, 6

# STAT 状态字常用位（数据帧每台 PMU 段首 2 字节）
STAT_DATA_ERROR_MASK = 0xC000   # bit15-14: 00 正常，01/10/11 异常等级
STAT_SYNC_ERROR = 0x2000        # bit13: PMU 未与 UTC 同步
STAT_SORTING = 0x1000           # bit12: 数据按到达序/时标序
STAT_TRIGGER = 0x0800           # bit11: 触发检测
STAT_CONFIG_CHANGE = 0x0400     # bit10: 配置已变更，应重取 CFG


def crc_ccitt(data: bytes) -> int:
    """CRC-CCITT（0x1021，初值 0xFFFF，不反射，无末异或）。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 \
                else (crc << 1) & 0xFFFF
    return crc


def sync_word(frame_type: int, version: int = VERSION) -> bytes:
    return bytes([SYNC_BYTE, (frame_type << 4) | version])


def pack_fracsec(fraction_seconds: float, time_base: int = 1_000_000,
                 time_quality: int = 0, leap_pending=False,
                 leap_occurred=False, leap_direction=False) -> bytes:
    """秒内分数 -> FRACSEC 4 字节：高字节标志+时间质量，低 3 字节计数。
    time_quality 0=锁定/最好，7=时钟故障（低 4 位，数值越大越差）。"""
    if not 0 <= fraction_seconds < 1:
        raise ValueError("秒内分数应在 [0, 1)")
    flags = ((0x80 if leap_direction else 0) | (0x40 if leap_occurred else 0)
             | (0x20 if leap_pending else 0) | (time_quality & 0x0F))
    count = round(fraction_seconds * time_base)
    return bytes([flags]) + count.to_bytes(3, "big")


def unpack_fracsec(raw: bytes, time_base: int = 1_000_000):
    """FRACSEC -> (秒内分数 float, 时间质量 int)。"""
    count = int.from_bytes(raw[1:4], "big")
    return count / time_base, raw[0] & 0x0F


@dataclass
class PhasorChannel:
    name: str
    unit_type: int = 0          # PHUNIT 高字节：0 电压，1 电流
    conversion_factor: int = 100000  # 定点换算：工程值 = 原始值*因子*1e-5
    # 因子 100000 时原始值即工程值，便于验算；真实 PMU 按量程填


@dataclass
class PmuConfig:
    """配置帧里一台 PMU 的段：站名/通道/格式/额定频率。"""
    station: str                # STN，16 字节 ASCII，空格填充
    idcode: int
    phasors: list = field(default_factory=list)    # PhasorChannel 列表
    analog_names: list = field(default_factory=list)
    digital_count: int = 0      # 数字量字数，每字 16 路
    phasor_float: bool = False  # FORMAT bit3
    analog_float: bool = False  # FORMAT bit2
    freq_float: bool = False    # FORMAT bit1
    phasor_polar: bool = False  # FORMAT bit0：0 直角，1 极坐标
    fnom_hz: int = 50           # FNOM bit0：1=50Hz，0=60Hz
    cfgcnt: int = 1             # 配置变更计数

    @property
    def format_word(self) -> int:
        return ((0x8 if self.phasor_float else 0)
                | (0x4 if self.analog_float else 0)
                | (0x2 if self.freq_float else 0)
                | (0x1 if self.phasor_polar else 0))

    def data_size(self) -> int:
        """该 PMU 在数据帧里占的字节数。"""
        phasor_b = 8 if self.phasor_float else 4
        analog_b = 4 if self.analog_float else 2
        freq_b = 4 if self.freq_float else 2
        return (2 + phasor_b * len(self.phasors) + 2 * freq_b
                + analog_b * len(self.analog_names)
                + 2 * self.digital_count)


@dataclass
class ConfigFrame:
    time_base: int = 1_000_000  # FRACSEC 分母，常用 1e6（微秒）
    pmus: list = field(default_factory=list)
    data_rate: int = 50         # 正=每秒帧数，负=每帧秒数（如 -10）
    idcode: int = 1             # 帧头 IDCODE（数据流标识）
    frame_type: int = FRAME_CFG2


def _frame(frame_type: int, idcode: int, soc: int, fracsec: bytes,
           body: bytes) -> bytes:
    size = 14 + len(body) + 2  # 头 14 + 数据 + CRC 2
    head = (sync_word(frame_type) + size.to_bytes(2, "big")
            + idcode.to_bytes(2, "big") + soc.to_bytes(4, "big") + fracsec)
    frame = head + body
    return frame + crc_ccitt(frame).to_bytes(2, "big")


def _check_frame(frame: bytes):
    """校验 SYNC/长度/CRC，返回 (帧型, IDCODE, SOC, FRACSEC 原始, 数据)。"""
    if len(frame) < 16:
        raise ValueError("帧太短")
    if frame[0] != SYNC_BYTE:
        raise ValueError("同步字第一字节应为 0xAA")
    size = int.from_bytes(frame[2:4], "big")
    if size != len(frame):
        raise ValueError("FRAMESIZE 与实际长度不符")
    if crc_ccitt(frame[:-2]) != int.from_bytes(frame[-2:], "big"):
        raise ValueError("CRC 校验错误")
    return ((frame[1] >> 4) & 0x7, int.from_bytes(frame[4:6], "big"),
            int.from_bytes(frame[6:10], "big"), frame[10:14],
            frame[14:-2])


def _name16(name: str) -> bytes:
    raw = name.encode("ascii")[:16]
    return raw + b" " * (16 - len(raw))


def build_config_frame(cfg: ConfigFrame, soc: int,
                       fraction: float = 0.0) -> bytes:
    """构造 CFG-1/CFG-2（两者结构相同，CFG-1 报能力、CFG-2 报当前配置）。
    CFG-3 结构不同（带 GUID 与逐通道浮点缩放），本模块只在笔记说明。"""
    if cfg.frame_type not in (FRAME_CFG1, FRAME_CFG2):
        raise ValueError("只构造 CFG-1/CFG-2")
    body = cfg.time_base.to_bytes(4, "big") + len(cfg.pmus).to_bytes(2, "big")
    for pmu in cfg.pmus:
        body += _name16(pmu.station) + pmu.idcode.to_bytes(2, "big")
        body += pmu.format_word.to_bytes(2, "big")
        body += len(pmu.phasors).to_bytes(2, "big")
        body += len(pmu.analog_names).to_bytes(2, "big")
        body += pmu.digital_count.to_bytes(2, "big")
        names = [c.name for c in pmu.phasors] + list(pmu.analog_names) \
            + [f"DIG{i + 1}" for i in range(pmu.digital_count * 16)]
        body += b"".join(_name16(n) for n in names)
        for ch in pmu.phasors:  # PHUNIT：类型字节 + 24 位换算因子
            body += bytes([ch.unit_type]) \
                + ch.conversion_factor.to_bytes(3, "big")
        for _ in pmu.analog_names:  # ANUNIT：类型字节 + 因子（简化填 1）
            body += b"\x00" + (1).to_bytes(3, "big")
        for _ in range(pmu.digital_count):  # DIGUNIT：两个掩码字
            body += (0xFFFF).to_bytes(2, "big") * 2
        body += (1 if pmu.fnom_hz == 50 else 0).to_bytes(2, "big")
        body += pmu.cfgcnt.to_bytes(2, "big")
    body += struct.pack(">h", cfg.data_rate)
    return _frame(cfg.frame_type, cfg.idcode, soc,
                  pack_fracsec(fraction, cfg.time_base), body)


def parse_config_frame(frame: bytes) -> ConfigFrame:
    frame_type, idcode, _soc, _frac, body = _check_frame(frame)
    if frame_type not in (FRAME_CFG1, FRAME_CFG2):
        raise ValueError(f"不是配置帧，帧型 {frame_type}")
    pos = 0

    def take(n):
        nonlocal pos
        chunk = body[pos:pos + n]
        if len(chunk) < n:
            raise ValueError("配置帧数据不足")
        pos += n
        return chunk

    def u16():
        return int.from_bytes(take(2), "big")

    time_base = int.from_bytes(take(4), "big")
    pmus = []
    for _ in range(u16()):
        station = take(16).decode("ascii").strip()
        pmu_id, fmt = u16(), u16()
        phnmr, annmr, dgnmr = u16(), u16(), u16()
        names = [take(16).decode("ascii").strip()
                 for _ in range(phnmr + annmr + dgnmr * 16)]
        phasors = []
        for i in range(phnmr):
            unit = take(4)
            phasors.append(PhasorChannel(
                names[i], unit[0], int.from_bytes(unit[1:4], "big")))
        take(4 * annmr)       # ANUNIT 跳过（本简化版不保留）
        take(4 * dgnmr)       # DIGUNIT 跳过
        fnom = 50 if u16() & 1 else 60
        cfgcnt = u16()
        pmus.append(PmuConfig(
            station, pmu_id, phasors, names[phnmr:phnmr + annmr], dgnmr,
            phasor_float=bool(fmt & 0x8), analog_float=bool(fmt & 0x4),
            freq_float=bool(fmt & 0x2), phasor_polar=bool(fmt & 0x1),
            fnom_hz=fnom, cfgcnt=cfgcnt))
    data_rate = struct.unpack(">h", take(2))[0]
    return ConfigFrame(time_base, pmus, data_rate, idcode, frame_type)


@dataclass
class PmuData:
    """一台 PMU 的一帧数据（工程值）。phasors 为复数列表。"""
    stat: int = 0
    phasors: list = field(default_factory=list)
    freq_hz: float = 50.0
    rocof_hz_per_s: float = 0.0     # DFREQ：频率变化率
    analogs: list = field(default_factory=list)
    digitals: list = field(default_factory=list)


def _pack_phasor(value: complex, pmu: PmuConfig, ch: PhasorChannel) -> bytes:
    if pmu.phasor_polar:
        import cmath
        mag, ang = abs(value), cmath.phase(value)
        if pmu.phasor_float:
            return struct.pack(">ff", mag, ang)
        scale = ch.conversion_factor / 100000
        return struct.pack(">hh", round(mag / scale), round(ang * 10000))
    if pmu.phasor_float:
        return struct.pack(">ff", value.real, value.imag)
    scale = ch.conversion_factor / 100000
    return struct.pack(">hh", round(value.real / scale),
                       round(value.imag / scale))


def _unpack_phasor(raw: bytes, pmu: PmuConfig, ch: PhasorChannel) -> complex:
    if pmu.phasor_float:
        a, b = struct.unpack(">ff", raw)
    else:
        a, b = struct.unpack(">hh", raw)
        a = a * ch.conversion_factor / 100000
        b = b / 10000 if pmu.phasor_polar else b * ch.conversion_factor / 100000
    if pmu.phasor_polar:
        import cmath
        return cmath.rect(a, b)
    return complex(a, b)


def build_data_frame(cfg: ConfigFrame, data: list, soc: int,
                     fraction: float = 0.0, time_quality: int = 0) -> bytes:
    """按配置把各 PMU 数据打包成数据帧。
    定点频率存偏差（mHz），浮点存绝对值（Hz）；
    定点 ROCOF 单位 0.01 Hz/s，浮点存 Hz/s。"""
    if len(data) != len(cfg.pmus):
        raise ValueError("数据段数与配置 PMU 数不一致")
    body = b""
    for pmu, d in zip(cfg.pmus, data):
        body += d.stat.to_bytes(2, "big")
        for ch, value in zip(pmu.phasors, d.phasors):
            body += _pack_phasor(value, pmu, ch)
        if pmu.freq_float:
            body += struct.pack(">ff", d.freq_hz, d.rocof_hz_per_s)
        else:
            body += struct.pack(">hh",
                                round((d.freq_hz - pmu.fnom_hz) * 1000),
                                round(d.rocof_hz_per_s * 100))
        for value in d.analogs:
            body += struct.pack(">f", value) if pmu.analog_float \
                else struct.pack(">h", round(value))
        for value in d.digitals:
            body += value.to_bytes(2, "big")
    return _frame(FRAME_DATA, cfg.idcode, soc,
                  pack_fracsec(fraction, cfg.time_base, time_quality), body)


def parse_data_frame(frame: bytes, cfg: ConfigFrame):
    """解析数据帧，返回 (SOC, 秒内分数, 时间质量, [PmuData])。"""
    frame_type, _id, soc, frac_raw, body = _check_frame(frame)
    if frame_type != FRAME_DATA:
        raise ValueError(f"不是数据帧，帧型 {frame_type}")
    fraction, time_quality = unpack_fracsec(frac_raw, cfg.time_base)
    pos, result = 0, []
    for pmu in cfg.pmus:
        def take(n):
            nonlocal pos
            chunk = body[pos:pos + n]
            if len(chunk) < n:
                raise ValueError("数据帧数据不足（配置对不上？）")
            pos += n
            return chunk

        stat = int.from_bytes(take(2), "big")
        phasor_b = 8 if pmu.phasor_float else 4
        phasors = [_unpack_phasor(take(phasor_b), pmu, ch)
                   for ch in pmu.phasors]
        if pmu.freq_float:
            freq, rocof = struct.unpack(">ff", take(8))
        else:
            df_mhz, drocof = struct.unpack(">hh", take(4))
            freq, rocof = pmu.fnom_hz + df_mhz / 1000, drocof / 100
        analogs = [struct.unpack(">f", take(4))[0] if pmu.analog_float
                   else struct.unpack(">h", take(2))[0]
                   for _ in pmu.analog_names]
        digitals = [int.from_bytes(take(2), "big")
                    for _ in range(pmu.digital_count)]
        result.append(PmuData(stat, phasors, freq, rocof, analogs, digitals))
    if pos != len(body):
        raise ValueError("数据帧有剩余字节（配置对不上？）")
    return soc, fraction, time_quality, result


def build_command_frame(idcode: int, cmd: int, soc: int,
                        fraction: float = 0.0,
                        time_base: int = 1_000_000) -> bytes:
    """命令帧：PDC -> PMU，如 CMD=2 开数据、5 要 CFG-2。"""
    return _frame(FRAME_CMD, idcode, soc,
                  pack_fracsec(fraction, time_base),
                  cmd.to_bytes(2, "big"))


def parse_command_frame(frame: bytes):
    frame_type, idcode, soc, _frac, body = _check_frame(frame)
    if frame_type != FRAME_CMD:
        raise ValueError(f"不是命令帧，帧型 {frame_type}")
    return idcode, soc, int.from_bytes(body[:2], "big")


def build_header_frame(idcode: int, text: str, soc: int) -> bytes:
    """头帧：ASCII 文本（站名、通道说明等人类可读信息）。"""
    return _frame(FRAME_HEADER, idcode, soc, pack_fracsec(0.0),
                  text.encode("ascii"))


def frame_type_of(frame: bytes) -> int:
    if len(frame) < 2 or frame[0] != SYNC_BYTE:
        raise ValueError("同步字第一字节应为 0xAA")
    return (frame[1] >> 4) & 0x7
