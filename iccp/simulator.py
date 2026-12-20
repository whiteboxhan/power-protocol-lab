"""模拟两个调度中心通过 ICCP 交换数据。

场景：华北调度（中心 B）有一台机组出力 GEN.P、一条联络线功率
TIE.P、一个断路器状态 BRK.ST 及其控制点 BRK.CTL；华东调度
（中心 A）按双边表读这些量、订阅数据集、并遥控断路器。
另有一个未授权点 SECRET.P，演示双边表拒绝。

不开网络，直接函数喂报文、收应答。运行：python3 -m iccp.simulator
"""
from .frames import (ERR_ACCESS_DENIED, ERR_UNKNOWN_DATASET,
                     ERR_UNKNOWN_POINT, ERR_WRONG_KIND, KIND_CONTROL,
                     SVC_DEFINE_DATASET, SVC_ERROR, SVC_READ_REQUEST,
                     SVC_READ_RESPONSE, SVC_REPORT, SVC_WRITE_REQUEST,
                     SVC_WRITE_RESPONSE, BilateralTable, DataSet, DataValue,
                     Entry, Message, StatusState, build_define_dataset,
                     build_message,
                     build_read_request, build_write_request, parse_message)


class ControlCenter:
    """一个调度中心：数据点表 + 双边表（对端授权）+ 数据集。"""

    def __init__(self, name: str):
        self.name = name
        self.points = {}        # 点名 -> DataValue
        self.bilateral = None   # BilateralTable：授权对端访问的合同
        self.datasets = {}      # 数据集名 -> DataSet
        self.control_links = {}  # 控制点 -> 被控状态点（遥控联动）
        self._last_reported = {}  # 数据集名 -> {点名: 上次上送值}

    def _error(self, invoke_id: int, code: int, name: str) -> bytes:
        return build_message(SVC_ERROR, invoke_id, [Entry(name)],
                             error_code=code)

    def handle(self, raw: bytes):
        """处理对端一帧报文，返回应答帧；上送类报文无应答返回 None。"""
        msg = parse_message(raw)
        if msg.service == SVC_READ_REQUEST:
            return self._handle_read(msg)
        if msg.service == SVC_WRITE_REQUEST:
            return self._handle_write(msg)
        if msg.service == SVC_DEFINE_DATASET:
            return self._handle_define_dataset(msg)
        return None  # 报告/应答类报文不需要再应答

    def _handle_read(self, msg: Message) -> bytes:
        entries = []
        for entry in msg.entries:
            if entry.name not in self.points:
                return self._error(msg.invoke_id, ERR_UNKNOWN_POINT,
                                   entry.name)
            if not self.bilateral.check(entry.name, "read"):
                return self._error(msg.invoke_id, ERR_ACCESS_DENIED,
                                   entry.name)
            entries.append(Entry(entry.name, self.points[entry.name]))
        return build_message(SVC_READ_RESPONSE, msg.invoke_id, entries)

    def _handle_write(self, msg: Message) -> bytes:
        for entry in msg.entries:
            if entry.name not in self.points:
                return self._error(msg.invoke_id, ERR_UNKNOWN_POINT,
                                   entry.name)
            action = "control" if entry.value.kind == KIND_CONTROL else "write"
            if not self.bilateral.check(entry.name, action):
                return self._error(msg.invoke_id, ERR_ACCESS_DENIED,
                                   entry.name)
            if self.points[entry.name].kind != entry.value.kind:
                return self._error(msg.invoke_id, ERR_WRONG_KIND, entry.name)
        # 全部校验通过再落值，避免半成功
        for entry in msg.entries:
            self.points[entry.name] = entry.value
            linked = self.control_links.get(entry.name)
            if linked:  # 遥控联动：控制点 1/0 -> 状态点 ON/OFF
                state = StatusState.ON if entry.value.value else StatusState.OFF
                old = self.points[linked]
                self.points[linked] = DataValue.status(
                    state, old.quality, entry.value.timestamp)
        return build_message(SVC_WRITE_RESPONSE, msg.invoke_id, msg.entries)

    def _handle_define_dataset(self, msg: Message) -> bytes:
        name = msg.entries[0].name
        members = [e.name for e in msg.entries[1:]]
        for member in members:
            if member not in self.points:
                return self._error(msg.invoke_id, ERR_UNKNOWN_POINT, member)
            if not self.bilateral.check(member, "read"):
                return self._error(msg.invoke_id, ERR_ACCESS_DENIED, member)
        self.datasets[name] = DataSet(name, members)
        return build_message(SVC_WRITE_RESPONSE, msg.invoke_id,
                             [Entry(name)])

    def build_report(self, dataset_name: str, invoke_id: int = 0,
                     only_changed: bool = False):
        """按数据集组一帧上送报告（周期/完整性上送，或只报变位点）。

        only_changed=True 时只含越死区/变位的点，无变化返回 None。
        """
        dataset = self.datasets.get(dataset_name)
        if dataset is None:
            return self._error(invoke_id, ERR_UNKNOWN_DATASET, dataset_name)
        last = self._last_reported.setdefault(dataset_name, {})
        entries = []
        for member in dataset.members:
            current = self.points[member]
            if only_changed and not dataset.should_report(
                    last.get(member), current):
                continue
            entries.append(Entry(member, current))
            last[member] = current
        if only_changed and not entries:
            return None
        return build_message(SVC_REPORT, invoke_id, entries)


def make_north_center() -> ControlCenter:
    """华北调度：数据提供方，双边表授权华东读 3 点、控 1 点。"""
    center = ControlCenter("华北调度")
    ts = 1_700_000_000
    center.points = {
        "GEN.P": DataValue.analog(350.5, timestamp=ts),       # 机组出力 MW
        "TIE.P": DataValue.analog(-120.25, timestamp=ts),     # 联络线功率 MW
        "BRK.ST": DataValue.status(StatusState.ON, timestamp=ts),
        "BRK.CTL": DataValue.control(1, timestamp=ts),
        "GEN.PSET": DataValue.setpoint(350.0, timestamp=ts),  # 出力设定 MW
        "SECRET.P": DataValue.analog(999.0, timestamp=ts),    # 未授权点
    }
    table = BilateralTable("华北调度", "华东调度", version=3,
                           supported_blocks=frozenset({1, 2, 5}))
    table.grant("GEN.P", read=True)
    table.grant("TIE.P", read=True)
    table.grant("BRK.ST", read=True)
    table.grant("BRK.CTL", read=True, control=True)
    table.grant("GEN.PSET", read=True, write=True)
    center.bilateral = table
    center.control_links = {"BRK.CTL": "BRK.ST"}
    return center


def _show(label: str, raw: bytes) -> Message:
    msg = parse_message(raw)
    print(f"{label}: {raw.hex(' ').upper()}")
    for entry in msg.entries:
        if entry.value is None:
            print(f"    {entry.name}")
        else:
            v = entry.value
            print(f"    {entry.name} = {v.value} "
                  f"(质量 0x{v.quality.encode():02X}, 时标 {v.timestamp})")
    if msg.service == SVC_ERROR:
        print(f"    错误码 0x{msg.error_code:02X}")
    return msg


def demo():
    north = make_north_center()
    east_table = BilateralTable("华东调度", "华北调度", version=3,
                                supported_blocks=frozenset({1, 2}))
    print(f"双边表 v{north.bilateral.version} 协商支持块: "
          f"{sorted(north.bilateral.negotiate_blocks(east_table))}\n")

    print("1) 华东读机组出力与联络线功率（块 1 读）")
    req = build_read_request(1, ["GEN.P", "TIE.P"])
    _show("请求", req)
    _show("应答", north.handle(req))

    print("\n2) 华东读未授权点 SECRET.P（双边表拒绝）")
    _show("应答", north.handle(build_read_request(2, ["SECRET.P"])))

    print("\n3) 华东定义数据集 DS_TIE 并接收上送")
    dataset = DataSet("DS_TIE", ["GEN.P", "TIE.P", "BRK.ST"],
                      interval=4, deadband=1.0)
    north.handle(build_define_dataset(3, dataset))
    north.datasets["DS_TIE"].deadband = dataset.deadband
    _show("上送", north.build_report("DS_TIE", invoke_id=100))
    # 出力小幅波动 0.5MW 未越 1.0 死区，变位上送应为空
    north.points["GEN.P"] = DataValue.analog(351.0, timestamp=1_700_000_004)
    print("   出力 350.5->351.0（未越死区）变位上送:",
          north.build_report("DS_TIE", only_changed=True))
    north.points["GEN.P"] = DataValue.analog(355.0, timestamp=1_700_000_008)
    _show("变位上送", north.build_report("DS_TIE", invoke_id=101,
                                          only_changed=True))

    print("\n4) 华东遥控断路器分闸（块 1 写控制点，状态联动）")
    _show("应答", north.handle(build_write_request(
        4, {"BRK.CTL": DataValue.control(0, timestamp=1_700_000_010)})))
    _show("复读状态", north.handle(build_read_request(5, ["BRK.ST"])))


if __name__ == "__main__":
    demo()
