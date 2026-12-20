"""模拟一台充电桩 + 中心系统，本地函数演示一轮完整充电流程。

真实场景里两者之间是 WebSocket 长连接（子协议 ocpp1.6，URL 带桩编号）。
这里不开端口，直接用函数互喂 JSON 字符串，看清每条消息。
运行：python3 -m ocpp.simulator
"""
from .frames import (accepted_response, authorize, boot_notification,
                     boot_notification_response, build_call_error,
                     build_call_result, heartbeat, id_tag_info_response,
                     meter_values, parse_message, remote_start_transaction,
                     start_transaction, start_transaction_response,
                     status_notification, stop_transaction)

# 固定时钟让演示/测试可复现；真实桩用系统时间，格式 ISO 8601 UTC
NOW = "2026-12-20T06:00:00.000Z"


class CentralSystem:
    """中心系统（运营平台后端）：管注册、心跳、鉴权、交易与计费电量。"""

    def __init__(self, valid_id_tags=("CARD-001",), heartbeat_interval=300):
        self.valid_id_tags = set(valid_id_tags)
        self.heartbeat_interval = heartbeat_interval
        self.registered = {}       # 桩编号 -> BootNotification payload
        self.transactions = {}     # transactionId -> 交易记录 dict
        self.meter_log = []        # 收到的 MeterValues 采样
        self.connector_status = {}  # (桩, 枪) -> 状态
        self._next_transaction_id = 1001

    def handle(self, charge_point_id: str, raw: str) -> str:
        """处理桩发来的一条 CALL，返回 CALLRESULT / CALLERROR 字符串。"""
        try:
            msg = parse_message(raw)
        except ValueError as exc:
            return build_call_error("0", "FormationViolation", str(exc))
        if msg.type_id != 2:
            return build_call_error(msg.unique_id, "ProtocolError",
                                    "中心系统只处理 CALL")
        handler = getattr(self, "_on_" + msg.action, None)
        if handler is None:
            return build_call_error(msg.unique_id, "NotImplemented",
                                    f"{msg.action} 未实现")
        return handler(charge_point_id, msg)

    # --- 各动作处理 ---
    def _on_BootNotification(self, cp_id, msg):
        self.registered[cp_id] = msg.payload
        return boot_notification_response(msg.unique_id, NOW,
                                          self.heartbeat_interval)

    def _on_Heartbeat(self, cp_id, msg):
        return build_call_result(msg.unique_id, {"currentTime": NOW})

    def _on_Authorize(self, cp_id, msg):
        status = "Accepted" if msg.payload["idTag"] in self.valid_id_tags \
            else "Invalid"
        return id_tag_info_response(msg.unique_id, status)

    def _on_StatusNotification(self, cp_id, msg):
        self.connector_status[(cp_id, msg.payload["connectorId"])] = \
            msg.payload["status"]
        return build_call_result(msg.unique_id, {})

    def _on_StartTransaction(self, cp_id, msg):
        if msg.payload["idTag"] not in self.valid_id_tags:
            return start_transaction_response(msg.unique_id, 0, "Invalid")
        tx_id = self._next_transaction_id
        self._next_transaction_id += 1
        self.transactions[tx_id] = {
            "chargePointId": cp_id,
            "connectorId": msg.payload["connectorId"],
            "idTag": msg.payload["idTag"],
            "meterStart": msg.payload["meterStart"],
            "startTime": msg.payload["timestamp"],
            "meterStop": None, "energyWh": None}
        return start_transaction_response(msg.unique_id, tx_id)

    def _on_MeterValues(self, cp_id, msg):
        for entry in msg.payload["meterValue"]:
            for sample in entry["sampledValue"]:
                self.meter_log.append(
                    (msg.payload.get("transactionId"),
                     entry["timestamp"], sample))
        return build_call_result(msg.unique_id, {})

    def _on_StopTransaction(self, cp_id, msg):
        tx = self.transactions.get(msg.payload["transactionId"])
        if tx is None:
            return build_call_error(msg.unique_id, "GenericError",
                                    "未知 transactionId")
        tx["meterStop"] = msg.payload["meterStop"]
        tx["energyWh"] = tx["meterStop"] - tx["meterStart"]
        tx["stopTime"] = msg.payload["timestamp"]
        return id_tag_info_response(msg.unique_id, "Accepted")


class ChargePoint:
    """一台单枪充电桩：维护枪状态与电表累计读数，能响应远程启动。"""

    def __init__(self, cp_id="CP-001", vendor="LabVendor",
                 model="AC-7kW", meter_wh=12345000):
        self.cp_id = cp_id
        self.vendor = vendor
        self.model = model
        self.meter_wh = meter_wh        # 电表累计读数 Wh
        self.status = "Available"
        self.transaction_id = None
        self._seq = 0

    def next_id(self) -> str:
        self._seq += 1
        return f"{self.cp_id}-{self._seq}"

    def handle(self, raw: str) -> str:
        """处理中心系统发来的 CALL（RemoteStart/RemoteStop）。"""
        msg = parse_message(raw)
        if msg.action == "RemoteStartTransaction":
            if self.status != "Available":
                return accepted_response(msg.unique_id, accepted=False)
            self.status = "Preparing"
            return accepted_response(msg.unique_id, accepted=True)
        if msg.action == "RemoteStopTransaction":
            ok = msg.payload["transactionId"] == self.transaction_id
            return accepted_response(msg.unique_id, accepted=ok)
        return build_call_error(msg.unique_id, "NotImplemented",
                                f"{msg.action} 未实现")


def run_charging_session(energy_wh=10500):
    """跑一轮完整充电，返回 (transcript, central, charge_point)。

    transcript 是 [(方向, JSON字符串), ...]，方向 "CP->CS" 或 "CS->CP"。
    流程：Boot -> 状态 Available -> 心跳 -> 远程启动 -> 鉴权 ->
    StartTransaction -> Charging -> 两次 MeterValues ->
    StopTransaction -> 状态 Available。
    """
    central = CentralSystem()
    cp = ChargePoint()
    transcript = []

    def cp_call(raw):
        transcript.append(("CP->CS", raw))
        reply = central.handle(cp.cp_id, raw)
        transcript.append(("CS->CP", reply))
        return parse_message(reply)

    def cs_call(raw):
        transcript.append(("CS->CP", raw))
        reply = cp.handle(raw)
        transcript.append(("CP->CS", reply))
        return parse_message(reply)

    # 1. 上电注册 + 枪状态 + 心跳
    cp_call(boot_notification(cp.next_id(), cp.vendor, cp.model,
                              firmwareVersion="1.0.0"))
    cp_call(status_notification(cp.next_id(), 1, "Available",
                                timestamp=NOW))
    cp_call(heartbeat(cp.next_id()))

    # 2. 用户在 App 点启动：中心系统远程启动，桩应答 Accepted
    reply = cs_call(remote_start_transaction("CS-1", "CARD-001",
                                             connector_id=1))
    assert reply.payload["status"] == "Accepted"
    cp_call(status_notification(cp.next_id(), 1, "Preparing",
                                timestamp=NOW))

    # 3. 鉴权 + 开始交易，拿到 transactionId
    reply = cp_call(authorize(cp.next_id(), "CARD-001"))
    assert reply.payload["idTagInfo"]["status"] == "Accepted"
    meter_start = cp.meter_wh
    reply = cp_call(start_transaction(cp.next_id(), 1, "CARD-001",
                                      meter_start, NOW))
    cp.transaction_id = reply.payload["transactionId"]
    cp.status = "Charging"
    cp_call(status_notification(cp.next_id(), 1, "Charging",
                                timestamp=NOW))

    # 4. 充电中周期上报电量/功率（value 必须是字符串）
    half = meter_start + energy_wh // 2
    for reading, power in ((half, "7000"), (meter_start + energy_wh, "6800")):
        cp_call(meter_values(cp.next_id(), 1, NOW, [
            {"value": str(reading),
             "measurand": "Energy.Active.Import.Register", "unit": "Wh"},
            {"value": power, "measurand": "Power.Active.Import",
             "unit": "W"},
        ], transaction_id=cp.transaction_id))

    # 5. 结束：上报 meterStop，中心系统算出本单电量
    cp.meter_wh = meter_start + energy_wh
    cp_call(stop_transaction(cp.next_id(), cp.meter_wh, NOW,
                             cp.transaction_id, id_tag="CARD-001",
                             reason="Local"))
    cp.status = "Available"
    cp.transaction_id = None
    cp_call(status_notification(cp.next_id(), 1, "Available",
                                timestamp=NOW))
    return transcript, central, cp


def demo():
    transcript, central, _cp = run_charging_session()
    print("模拟一轮 OCPP 1.6 充电（桩 CP-001 <-> 中心系统）：\n")
    for direction, raw in transcript:
        print(f"{direction}  {raw}")
    tx = next(iter(central.transactions.values()))
    print(f"\n交易 {list(central.transactions)[0]}："
          f"{tx['meterStart']} -> {tx['meterStop']} Wh，"
          f"本单电量 {tx['energyWh']} Wh = {tx['energyWh'] / 1000} kWh")


if __name__ == "__main__":
    demo()
