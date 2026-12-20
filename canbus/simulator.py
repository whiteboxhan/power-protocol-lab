"""模拟一个储能 BMS 的 CANopen 节点（节点 ID=5）。

对象字典放 SOC/总电压/电流，TPDO1 周期上报，SDO 可读，
NMT 切换状态，心跳报告状态。本地函数演示，不接硬件。
"""
from __future__ import annotations

from .frames import (build_frame, heartbeat, nmt_command, parse_sdo,
                     sdo_upload_response)

# 对象字典：(索引, 子索引) -> (值, 字节数, 说明)
OBJECT_DICTIONARY = {
    (0x2000, 0): (856, 2, "SOC 0.1%（85.6%）"),
    (0x2001, 0): (7680, 2, "电池组总电压 0.1V（768.0V）"),
    (0x2002, 0): (-1250 & 0xFFFF, 2, "电流 0.1A（-125.0A 放电）"),
    (0x1000, 0): (0x0004019A, 4, "设备类型"),
    (0x1017, 0): (1000, 2, "心跳周期 ms"),
}


class BmsNode:
    def __init__(self, node_id: int = 5):
        self.node_id = node_id
        self.state = 0x7F  # 上电进入 Pre-operational
        self.od = dict(OBJECT_DICTIONARY)

    def tpdo1(self) -> tuple[int, bytes]:
        """TPDO1（0x180+ID）：SOC(2B) + 总电压(2B) + 电流(2B)，小端。"""
        soc = self.od[(0x2000, 0)][0]
        volt = self.od[(0x2001, 0)][0]
        curr = self.od[(0x2002, 0)][0]
        data = soc.to_bytes(2, "little") + volt.to_bytes(2, "little") \
            + curr.to_bytes(2, "little")
        return 0x180 + self.node_id, data

    def handle_sdo(self, data: bytes) -> tuple[int, bytes] | None:
        req = parse_sdo(data)
        if req["type"] != "上传请求":
            return None
        entry = self.od.get((req["index"], req["subindex"]))
        if entry is None:  # 中止：对象不存在 0x06020000
            return 0x580 + self.node_id, bytes(
                [0x80, req["index"] & 0xFF, req["index"] >> 8, req["subindex"]]
            ) + (0x06020000).to_bytes(4, "little")
        value, size, _ = entry
        return sdo_upload_response(self.node_id, req["index"], req["subindex"],
                                   value, size)

    def handle_nmt(self, data: bytes) -> None:
        command, node = data[0], data[1]
        if node not in (0, self.node_id):
            return
        self.state = {0x01: 0x05, 0x02: 0x04, 0x80: 0x7F}.get(command, self.state)

    def heartbeat_frame(self) -> tuple[int, bytes]:
        return heartbeat(self.node_id, self.state)


def _show(label: str, cob_id: int, data: bytes) -> None:
    frame = build_frame(cob_id, data)
    print(f"{label}: ID={cob_id:#05x} 数据={data.hex(' ').upper()} "
          f"CRC15={frame['crc']:#06x} 总线位长={len(frame['bits'])}")


if __name__ == "__main__":
    from .frames import sdo_upload_request
    bms = BmsNode()
    _show("心跳(Pre-op)", *bms.heartbeat_frame())
    cob, data = nmt_command(0x01, 5)
    _show("NMT 启动节点5", cob, data)
    bms.handle_nmt(data)
    _show("心跳(Operational)", *bms.heartbeat_frame())
    _show("TPDO1 上报", *bms.tpdo1())
    cob, data = sdo_upload_request(5, 0x2000, 0)
    _show("SDO 读 SOC 请求", cob, data)
    _show("SDO 读 SOC 应答", *bms.handle_sdo(data))
