"""IEC 104 APDU 构造与解析。

帧结构：68 | 长度 | 控制域(4) | ASDU
- I 帧：带数据，控制域含发送序号 N(S)、接收序号 N(R)，各 15 位
- S 帧：只确认，控制域含 N(R)
- U 帧：连接管理（STARTDT/STOPDT/TESTFR）
ASDU：类型标识 | 可变结构 | 传送原因(2) | 公共地址(2) | 信息对象...
"""
import struct

START = 0x68

# U 帧功能
U_STARTDT_ACT = 0x07
U_STARTDT_CON = 0x0B
U_STOPDT_ACT = 0x13
U_STOPDT_CON = 0x23
U_TESTFR_ACT = 0x43
U_TESTFR_CON = 0x83

# 类型标识
TYPE_SINGLE_POINT = 1      # 单点遥信
TYPE_MEASURED_FLOAT = 13   # 短浮点遥测
TYPE_SINGLE_COMMAND = 45   # 单点遥控
TYPE_INTERROGATION = 100   # 总召唤
TYPE_CLOCK_SYNC = 103      # 时钟同步

# 传送原因
COT_SPONTANEOUS = 3        # 突发（变化上送）
COT_ACTIVATION = 6         # 激活
COT_ACTIVATION_CON = 7     # 激活确认
COT_ACTIVATION_TERM = 10   # 激活终止
COT_INTERROGATED = 20      # 响应总召唤


def build_u_frame(function: int) -> bytes:
    return bytes([START, 4, function, 0, 0, 0])


def build_s_frame(n_r: int) -> bytes:
    ctrl = bytes([0x01, 0x00]) + struct.pack("<H", (n_r & 0x7FFF) << 1)
    return bytes([START, 4]) + ctrl


def build_i_frame(n_s: int, n_r: int, asdu: bytes) -> bytes:
    ctrl = struct.pack("<H", (n_s & 0x7FFF) << 1) + struct.pack("<H", (n_r & 0x7FFF) << 1)
    body = ctrl + asdu
    return bytes([START, len(body)]) + body


def parse_apdu(frame: bytes) -> dict:
    """解析一帧 APDU。返回 dict，含 kind: I/S/U 及序号/ASDU。"""
    if len(frame) < 6 or frame[0] != START:
        raise ValueError("不是 104 帧：起始符应为 0x68")
    length = frame[1]
    if len(frame) != length + 2:
        raise ValueError("长度字段与实际不符")
    ctrl = frame[2:6]
    if ctrl[0] & 0x01 == 0:  # I 帧：最低位 0
        return {
            "kind": "I",
            "n_s": struct.unpack("<H", ctrl[0:2])[0] >> 1,
            "n_r": struct.unpack("<H", ctrl[2:4])[0] >> 1,
            "asdu": frame[6:],
        }
    if ctrl[0] & 0x03 == 0x01:  # S 帧
        return {"kind": "S", "n_r": struct.unpack("<H", ctrl[2:4])[0] >> 1}
    return {"kind": "U", "function": ctrl[0]}  # U 帧


def build_asdu(type_id: int, cot: int, common_addr: int, objects: bytes, vsq: int = 1) -> bytes:
    """ASDU 头 + 信息对象。objects 为已编码的信息对象字节。"""
    return bytes([type_id, vsq]) + struct.pack("<H", cot) + struct.pack("<H", common_addr) + objects


def parse_asdu(asdu: bytes) -> dict:
    return {
        "type": asdu[0],
        "vsq": asdu[1],
        "cot": struct.unpack("<H", asdu[2:4])[0] & 0x3F,
        "common_addr": struct.unpack("<H", asdu[4:6])[0],
        "objects": asdu[6:],
    }


def obj_single_point(ioa: int, value: int) -> bytes:
    """单点遥信信息对象：3 字节地址 + 1 字节值（最低位=状态）。"""
    return ioa.to_bytes(3, "little") + bytes([value & 0x01])


def obj_measured_float(ioa: int, value: float) -> bytes:
    """短浮点遥测信息对象：3 字节地址 + IEEE754 小端 + 品质字节。"""
    return ioa.to_bytes(3, "little") + struct.pack("<f", value) + bytes([0])


def obj_single_command(ioa: int, on: bool, select: bool) -> bytes:
    """单点遥控：命令字节最高位=选择/执行，最低位=合/分。"""
    sco = (0x80 if select else 0x00) | (0x01 if on else 0x00)
    return ioa.to_bytes(3, "little") + bytes([sco])


def obj_interrogation() -> bytes:
    """总召唤信息对象：地址 0 + 限定词 20（全站召唤）。"""
    return (0).to_bytes(3, "little") + bytes([20])
