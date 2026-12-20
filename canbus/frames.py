"""CAN 数据帧位级构造/解析 + CANopen COB-ID/SDO/NMT/心跳。

CAN 不是字节流协议而是位流协议：帧里有位填充、仲裁、CRC15，
所以这里用 list[int]（每元素 0/1，0=显性，1=隐性）表示总线位串。
纯标准库，看得清每一位。
"""
from __future__ import annotations

CRC_POLY = 0x4599  # x^15+x^14+x^10+x^8+x^7+x^4+x^3+1


def _bits(value: int, width: int) -> list[int]:
    return [(value >> i) & 1 for i in range(width - 1, -1, -1)]


def _int(bits: list[int]) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | b
    return v


def crc15(bits: list[int]) -> int:
    """CAN CRC15，对 SOF 到数据场末尾（填充前）的位串计算。"""
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= CRC_POLY
    return crc


def stuff_bits(bits: list[int]) -> list[int]:
    """位填充：连续 5 个相同位后插入 1 个反位（SOF 到 CRC 序列）。"""
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out.append(1 - b)
            run, last = 0, None
    return out


def destuff_bits(bits: list[int], count: int) -> tuple[list[int], int]:
    """从填充后位串中取出 count 个原始位，返回 (原始位, 消耗的填充后位数)。"""
    out, run, last, i = [], 0, None, 0
    while len(out) < count:
        if i >= len(bits):
            raise ValueError("位串太短")
        b = bits[i]
        i += 1
        if run == 5:  # 这一位必须是填充位
            if b == last:
                raise ValueError("位填充错误：连续 6 个相同位")
            run, last = 0, None
            continue
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
    return out, i


def build_frame(identifier: int, data: bytes = b"", extended: bool = False,
                rtr: bool = False) -> dict:
    """构造 CAN 数据帧（或远程帧），返回字段与总线位串。

    bits 为填充后的完整位串：SOF..CRC序列(已填充) + CRC界定符 + ACK槽
    + ACK界定符 + EOF(7位隐性)。ACK 槽发送方发隐性，由接收方拉显性。
    """
    if len(data) > 8:
        raise ValueError("经典 CAN 数据场最多 8 字节")
    if extended:
        if identifier > 0x1FFFFFFF:
            raise ValueError("扩展帧 ID 超过 29 位")
        arb = _bits(identifier >> 18, 11) + [1, 1] + _bits(identifier & 0x3FFFF, 18)
        # SRR=1, IDE=1（扩展帧），其后 RTR 在控制场首位
        ctrl = [1 if rtr else 0, 0, 0] + _bits(len(data), 4)
    else:
        if identifier > 0x7FF:
            raise ValueError("标准帧 ID 超过 11 位")
        arb = _bits(identifier, 11) + [1 if rtr else 0, 0]  # RTR, IDE=0
        ctrl = [0] + _bits(len(data), 4)  # r0 + DLC
    body = [0] + arb + ctrl + ([] if rtr else [b for byte in data for b in _bits(byte, 8)])
    crc = crc15(body)
    stuffed = stuff_bits(body + _bits(crc, 15))
    bits = stuffed + [1, 1, 1] + [1] * 7  # CRC界定符, ACK槽, ACK界定符, EOF
    return {"id": identifier, "extended": extended, "rtr": rtr,
            "dlc": len(data), "data": bytes(data), "crc": crc, "bits": bits}


def parse_frame(bits: list[int]) -> dict:
    """解析总线位串（填充后），验证 CRC，返回字段。"""
    head, used = destuff_bits(bits, 19)  # SOF+11位ID+RTR/SRR+IDE+... 先取够判型
    extended = head[13] == 1  # IDE 位
    if extended:
        header_len = 1 + 11 + 2 + 18 + 1 + 2 + 4
    else:
        header_len = 1 + 11 + 2 + 1 + 4
    header, _ = destuff_bits(bits, header_len)
    if extended:
        identifier = (_int(header[1:12]) << 18) | _int(header[14:32])
        rtr = header[32] == 1
        dlc = _int(header[35:39])
    else:
        identifier = _int(header[1:12])
        rtr = header[12] == 1
        dlc = _int(header[15:19])
    total = header_len + (0 if rtr else dlc * 8) + 15
    raw, used = destuff_bits(bits, total)
    data_bits = raw[header_len:header_len + (0 if rtr else dlc * 8)]
    data = bytes(_int(data_bits[i:i + 8]) for i in range(0, len(data_bits), 8))
    crc_recv = _int(raw[-15:])
    crc_calc = crc15(raw[:-15])
    if crc_recv != crc_calc:
        raise ValueError(f"CRC 错误：收到 {crc_recv:#06x}，算得 {crc_calc:#06x}")
    return {"id": identifier, "extended": extended, "rtr": rtr,
            "dlc": dlc, "data": data, "crc": crc_recv}


def arbitration_winner(identifiers: list[int]) -> int:
    """多个标准帧同时发送，ID 最小者（显性 0 多）赢得仲裁。"""
    return min(identifiers)


# ---------- CANopen ----------
# COB-ID = 4 位功能码 + 7 位节点 ID（标准帧 11 位）
FUNCTION_CODES = {
    0x0: "NMT", 0x1: "SYNC/EMCY", 0x3: "TPDO1", 0x4: "RPDO1",
    0x5: "TPDO2", 0x6: "RPDO2", 0x7: "TPDO3", 0x8: "RPDO3",
    0x9: "TPDO4", 0xA: "RPDO4", 0xB: "SDO应答", 0xC: "SDO请求",
    0xE: "心跳/节点守护",
}


def parse_cob_id(cob_id: int) -> dict:
    func, node = cob_id >> 7, cob_id & 0x7F
    return {"function": FUNCTION_CODES.get(func, f"保留({func:#x})"),
            "function_code": func, "node_id": node}


def sdo_upload_request(node_id: int, index: int, subindex: int) -> tuple[int, bytes]:
    """SDO 快速上传请求（读对象字典）：命令字 0x40。"""
    return 0x600 + node_id, bytes([0x40, index & 0xFF, index >> 8, subindex, 0, 0, 0, 0])


def sdo_upload_response(node_id: int, index: int, subindex: int,
                        value: int, size: int) -> tuple[int, bytes]:
    """SDO 快速上传应答：命令字 0x43|(4-size)<<2，数据小端。"""
    cmd = 0x43 | ((4 - size) << 2)
    return 0x580 + node_id, bytes([cmd, index & 0xFF, index >> 8, subindex]) \
        + value.to_bytes(4, "little")


def sdo_download_request(node_id: int, index: int, subindex: int,
                         value: int, size: int) -> tuple[int, bytes]:
    """SDO 快速下载请求（写对象字典）：命令字 0x23|(4-size)<<2。"""
    cmd = 0x23 | ((4 - size) << 2)
    return 0x600 + node_id, bytes([cmd, index & 0xFF, index >> 8, subindex]) \
        + value.to_bytes(4, "little")


def parse_sdo(data: bytes) -> dict:
    if len(data) != 8:
        raise ValueError("SDO 帧数据场必须 8 字节")
    cmd = data[0]
    result = {"index": data[1] | (data[2] << 8), "subindex": data[3],
              "value": int.from_bytes(data[4:8], "little")}
    if cmd == 0x40:
        result["type"] = "上传请求"
    elif cmd & 0xE0 == 0x40:
        result.update(type="上传应答", size=4 - ((cmd >> 2) & 0x3))
    elif cmd & 0xE0 == 0x20:
        result.update(type="下载请求", size=4 - ((cmd >> 2) & 0x3))
    elif cmd == 0x60:
        result["type"] = "下载应答"
    elif cmd == 0x80:
        result.update(type="中止", abort_code=result["value"])
    else:
        result["type"] = f"未知命令字 {cmd:#04x}"
    return result


NMT_COMMANDS = {0x01: "启动(进入Operational)", 0x02: "停止",
                0x80: "进入Pre-operational", 0x81: "复位节点", 0x82: "复位通信"}


def nmt_command(command: int, node_id: int = 0) -> tuple[int, bytes]:
    """NMT 命令帧：COB-ID=0x000，数据 [命令, 节点ID]，节点 0=广播全部。"""
    return 0x000, bytes([command, node_id])


HEARTBEAT_STATES = {0x00: "Boot-up", 0x04: "Stopped",
                    0x05: "Operational", 0x7F: "Pre-operational"}


def heartbeat(node_id: int, state: int) -> tuple[int, bytes]:
    return 0x700 + node_id, bytes([state])


def parse_heartbeat(cob_id: int, data: bytes) -> dict:
    return {"node_id": cob_id & 0x7F,
            "state": HEARTBEAT_STATES.get(data[0], f"未知({data[0]:#04x})")}
