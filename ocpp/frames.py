"""OCPP-J（JSON over WebSocket）消息的构造、解析与校验。

核心概念：
- 充电桩（Charge Point）与中心系统（Central System）之间建一条
  WebSocket 长连接，子协议 ocpp1.6（或 ocpp2.0.1），URL 里带桩编号，
  如 ws://host:9000/ocpp/CP-001。双方都能主动发起请求。
- 每条消息是一个 JSON 数组，三种类型：
    CALL       [2, uniqueId, action, payload]        请求
    CALLRESULT [3, uniqueId, payload]                正常应答
    CALLERROR  [4, uniqueId, errorCode, errorDescription, errorDetails]
- uniqueId 由请求方生成（最长 36 字符），应答原样带回，靠它配对
  请求/应答——一条连接上可以同时有多个未应答的请求。
- 本模块以 OCPP 1.6 的动作为主（存量桩的主流），2.0.1 的动作名
  一并列出供校验；两版的帧骨架（2/3/4）完全相同，差别在 payload。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

CALL, CALLRESULT, CALLERROR = 2, 3, 4
TYPE_NAMES = {2: "CALL", 3: "CALLRESULT", 4: "CALLERROR"}

# OCPP 1.6 动作：桩 -> 中心系统
ACTIONS_FROM_CHARGE_POINT = {
    "Authorize", "BootNotification", "DataTransfer",
    "DiagnosticsStatusNotification", "FirmwareStatusNotification",
    "Heartbeat", "MeterValues", "StartTransaction",
    "StatusNotification", "StopTransaction",
}
# OCPP 1.6 动作：中心系统 -> 桩
ACTIONS_FROM_CENTRAL_SYSTEM = {
    "CancelReservation", "ChangeAvailability", "ChangeConfiguration",
    "ClearCache", "ClearChargingProfile", "DataTransfer",
    "GetCompositeSchedule", "GetConfiguration", "GetDiagnostics",
    "GetLocalListVersion", "RemoteStartTransaction",
    "RemoteStopTransaction", "ReserveNow", "Reset", "SendLocalList",
    "SetChargingProfile", "TriggerMessage", "UnlockConnector",
    "UpdateFirmware",
}
# OCPP 2.0.1 新增/改名的动作（节选）：Start/Stop/MeterValues 合并为
# TransactionEvent，RemoteStart 改名 RequestStartTransaction。
ACTIONS_201_EXTRA = {
    "BootNotification", "Heartbeat", "StatusNotification", "Authorize",
    "TransactionEvent", "RequestStartTransaction",
    "RequestStopTransaction", "GetVariables", "SetVariables",
    "GetBaseReport", "NotifyEvent", "SetChargingProfile",
    "ClearChargingProfile", "GetChargingProfiles", "Reset",
    "UnlockConnector", "TriggerMessage", "DataTransfer",
    "CertificateSigned", "SignCertificate", "InstallCertificate",
    "DeleteCertificate", "GetInstalledCertificateIds",
    "GetLog", "LogStatusNotification", "FirmwareStatusNotification",
    "UpdateFirmware", "PublishFirmware", "ReserveNow",
    "CancelReservation", "SendLocalList", "GetLocalListVersion",
    "ClearCache", "ChangeAvailability", "GetTransactionStatus",
    "CostUpdated", "NotifyCustomerInformation", "NotifyDisplayMessages",
    "SetDisplayMessage", "ClearDisplayMessage", "GetDisplayMessages",
    "NotifyChargingLimit", "NotifyEVChargingNeeds",
    "NotifyEVChargingSchedule", "ClearedChargingLimit",
    "GetCompositeSchedule", "SecurityEventNotification",
    "SetNetworkProfile", "CustomerInformation",
    "GetCertificateStatus", "Get15118EVCertificate",
}
ALL_ACTIONS = (ACTIONS_FROM_CHARGE_POINT | ACTIONS_FROM_CENTRAL_SYSTEM
               | ACTIONS_201_EXTRA)

# CALLERROR 错误码（OCPP-J 规范定义）
ERROR_CODES = {
    "NotImplemented", "NotSupported", "InternalError", "ProtocolError",
    "SecurityError", "FormationViolation", "PropertyConstraintViolation",
    "OccurrenceConstraintViolation", "TypeConstraintViolation",
    "GenericError",
}

# 1.6 常用动作请求 payload 的必填字段（轻量校验，不替代完整 JSON Schema）
REQUIRED_FIELDS = {
    "BootNotification": ("chargePointVendor", "chargePointModel"),
    "Authorize": ("idTag",),
    "StartTransaction": ("connectorId", "idTag", "meterStart", "timestamp"),
    "StopTransaction": ("meterStop", "timestamp", "transactionId"),
    "MeterValues": ("connectorId", "meterValue"),
    "StatusNotification": ("connectorId", "errorCode", "status"),
    "Heartbeat": (),
    "RemoteStartTransaction": ("idTag",),
    "RemoteStopTransaction": ("transactionId",),
    "Reset": ("type",),
    "UnlockConnector": ("connectorId",),
}

CONNECTOR_STATUSES = {
    "Available", "Preparing", "Charging", "SuspendedEVSE", "SuspendedEV",
    "Finishing", "Reserved", "Unavailable", "Faulted",
}
ID_TAG_STATUSES = {"Accepted", "Blocked", "Expired", "Invalid",
                   "ConcurrentTx"}


@dataclass
class Message:
    """一条解析后的 OCPP-J 消息。"""
    type_id: int                    # 2 / 3 / 4
    unique_id: str
    action: str | None = None       # 只有 CALL 有
    payload: dict = field(default_factory=dict)
    error_code: str | None = None   # 只有 CALLERROR 有
    error_description: str = ""
    error_details: dict = field(default_factory=dict)

    @property
    def type_name(self) -> str:
        return TYPE_NAMES[self.type_id]


def _check_unique_id(unique_id: str) -> None:
    if not isinstance(unique_id, str) or not 1 <= len(unique_id) <= 36:
        raise ValueError("uniqueId 必须是 1~36 字符的字符串")


def _dumps(array: list) -> str:
    """紧凑序列化：无空格，保证黄金帧可逐字比对。"""
    return json.dumps(array, ensure_ascii=False, separators=(",", ":"))


def build_call(unique_id: str, action: str, payload: dict | None = None) -> str:
    """构造 CALL：[2, uniqueId, action, payload]。"""
    _check_unique_id(unique_id)
    if action not in ALL_ACTIONS:
        raise ValueError(f"未知动作 {action!r}")
    payload = payload or {}
    validate_payload(action, payload)
    return _dumps([CALL, unique_id, action, payload])


def build_call_result(unique_id: str, payload: dict | None = None) -> str:
    """构造 CALLRESULT：[3, uniqueId, payload]。"""
    _check_unique_id(unique_id)
    return _dumps([CALLRESULT, unique_id, payload or {}])


def build_call_error(unique_id: str, error_code: str,
                     error_description: str = "",
                     error_details: dict | None = None) -> str:
    """构造 CALLERROR：[4, uniqueId, errorCode, 描述, 详情]。"""
    _check_unique_id(unique_id)
    if error_code not in ERROR_CODES:
        raise ValueError(f"未知错误码 {error_code!r}")
    return _dumps([CALLERROR, unique_id, error_code, error_description,
                   error_details or {}])


def validate_payload(action: str, payload: dict) -> None:
    """轻量校验：必填字段齐全 + 几个枚举/类型约束。缺失抛 ValueError。"""
    if not isinstance(payload, dict):
        raise ValueError("payload 必须是 JSON 对象")
    for name in REQUIRED_FIELDS.get(action, ()):
        if name not in payload:
            raise ValueError(f"{action} 缺少必填字段 {name}")
    if action == "StatusNotification" \
            and payload["status"] not in CONNECTOR_STATUSES:
        raise ValueError(f"非法枪状态 {payload['status']!r}")
    if action in ("StartTransaction", "StopTransaction"):
        meter = payload.get("meterStart", payload.get("meterStop"))
        if not isinstance(meter, int) or isinstance(meter, bool):
            raise ValueError("meterStart/meterStop 必须是整数（Wh）")
    if action == "MeterValues":
        for entry in payload["meterValue"]:
            if "timestamp" not in entry or "sampledValue" not in entry:
                raise ValueError("meterValue 每项需含 timestamp 与 sampledValue")
            for sample in entry["sampledValue"]:
                # 1.6 规定采样值 value 是字符串，不是数字！
                if not isinstance(sample.get("value"), str):
                    raise ValueError("sampledValue.value 必须是字符串")


def parse_message(raw: str) -> Message:
    """解析一条 OCPP-J 消息（WebSocket 文本帧内容）。非法抛 ValueError。"""
    try:
        array = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f"不是合法 JSON: {exc}") from exc
    if not isinstance(array, list) or len(array) < 3:
        raise ValueError("OCPP-J 消息必须是至少 3 元的 JSON 数组")
    type_id = array[0]
    if type_id not in TYPE_NAMES:
        raise ValueError(f"未知消息类型 {type_id!r}（应为 2/3/4）")
    _check_unique_id(array[1])
    if type_id == CALL:
        if len(array) != 4:
            raise ValueError("CALL 必须是 4 元数组 [2,id,action,payload]")
        _t, unique_id, action, payload = array
        if action not in ALL_ACTIONS:
            raise ValueError(f"未知动作 {action!r}")
        validate_payload(action, payload)
        return Message(type_id, unique_id, action, payload)
    if type_id == CALLRESULT:
        if len(array) != 3 or not isinstance(array[2], dict):
            raise ValueError("CALLRESULT 必须是 [3,id,payload对象]")
        return Message(type_id, array[1], payload=array[2])
    # CALLERROR
    if len(array) != 5:
        raise ValueError("CALLERROR 必须是 5 元数组")
    _t, unique_id, code, description, details = array
    if code not in ERROR_CODES:
        raise ValueError(f"未知错误码 {code!r}")
    return Message(type_id, unique_id, error_code=code,
                   error_description=description, error_details=details)


# ---------- 常用动作的便捷构造（OCPP 1.6） ----------

def boot_notification(unique_id: str, vendor: str, model: str,
                      **extra) -> str:
    """桩上电注册。应答含 status(Accepted/Pending/Rejected)、
    currentTime、interval（心跳间隔秒）。"""
    payload = {"chargePointVendor": vendor, "chargePointModel": model}
    payload.update(extra)
    return build_call(unique_id, "BootNotification", payload)


def boot_notification_response(unique_id: str, current_time: str,
                               interval: int = 300,
                               status: str = "Accepted") -> str:
    return build_call_result(unique_id, {"currentTime": current_time,
                                         "interval": interval,
                                         "status": status})


def heartbeat(unique_id: str) -> str:
    """心跳：空 payload，应答带中心系统时间，桩顺便校时。"""
    return build_call(unique_id, "Heartbeat", {})


def authorize(unique_id: str, id_tag: str) -> str:
    """刷卡/扫码鉴权：idTag 最长 20 字符。"""
    if len(id_tag) > 20:
        raise ValueError("idTag 最长 20 字符")
    return build_call(unique_id, "Authorize", {"idTag": id_tag})


def id_tag_info_response(unique_id: str, status: str = "Accepted",
                         expiry_date: str | None = None,
                         parent_id_tag: str | None = None) -> str:
    """Authorize / StartTransaction 等共用的 idTagInfo 应答片段。"""
    if status not in ID_TAG_STATUSES:
        raise ValueError(f"非法 idTag 状态 {status!r}")
    info = {"status": status}
    if expiry_date:
        info["expiryDate"] = expiry_date
    if parent_id_tag:
        info["parentIdTag"] = parent_id_tag
    return build_call_result(unique_id, {"idTagInfo": info})


def start_transaction(unique_id: str, connector_id: int, id_tag: str,
                      meter_start_wh: int, timestamp: str) -> str:
    """开始充电：meterStart 是电表累计读数（Wh 整数）。"""
    return build_call(unique_id, "StartTransaction", {
        "connectorId": connector_id, "idTag": id_tag,
        "meterStart": meter_start_wh, "timestamp": timestamp})


def start_transaction_response(unique_id: str, transaction_id: int,
                               status: str = "Accepted") -> str:
    """中心系统分配 transactionId，之后 MeterValues/Stop 都带它。"""
    return build_call_result(unique_id, {
        "idTagInfo": {"status": status}, "transactionId": transaction_id})


def meter_values(unique_id: str, connector_id: int, timestamp: str,
                 samples: list[dict],
                 transaction_id: int | None = None) -> str:
    """上报采样：samples 如 [{"value":"12345","measurand":
    "Energy.Active.Import.Register","unit":"Wh"}]，value 必须是字符串。"""
    payload = {"connectorId": connector_id,
               "meterValue": [{"timestamp": timestamp,
                               "sampledValue": samples}]}
    if transaction_id is not None:
        payload["transactionId"] = transaction_id
    return build_call(unique_id, "MeterValues", payload)


def stop_transaction(unique_id: str, meter_stop_wh: int, timestamp: str,
                     transaction_id: int, id_tag: str | None = None,
                     reason: str | None = None) -> str:
    """结束充电：电量 = meterStop - meterStart。reason 如 Local/Remote/EVDisconnected。"""
    payload = {"meterStop": meter_stop_wh, "timestamp": timestamp,
               "transactionId": transaction_id}
    if id_tag:
        payload["idTag"] = id_tag
    if reason:
        payload["reason"] = reason
    return build_call(unique_id, "StopTransaction", payload)


def status_notification(unique_id: str, connector_id: int, status: str,
                        error_code: str = "NoError",
                        timestamp: str | None = None) -> str:
    """枪状态变化上报。connectorId=0 表示整桩。"""
    payload = {"connectorId": connector_id, "errorCode": error_code,
               "status": status}
    if timestamp:
        payload["timestamp"] = timestamp
    return build_call(unique_id, "StatusNotification", payload)


def remote_start_transaction(unique_id: str, id_tag: str,
                             connector_id: int | None = None) -> str:
    """中心系统远程启动（App 扫码启动走这条）。应答 status Accepted/Rejected。"""
    payload = {"idTag": id_tag}
    if connector_id is not None:
        payload["connectorId"] = connector_id
    return build_call(unique_id, "RemoteStartTransaction", payload)


def remote_stop_transaction(unique_id: str, transaction_id: int) -> str:
    return build_call(unique_id, "RemoteStopTransaction",
                      {"transactionId": transaction_id})


def accepted_response(unique_id: str, accepted: bool = True) -> str:
    """RemoteStart/RemoteStop/Reset 等的通用应答。"""
    return build_call_result(
        unique_id, {"status": "Accepted" if accepted else "Rejected"})
