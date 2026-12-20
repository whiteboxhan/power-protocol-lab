# OCPP 学习笔记

> 📊 [图解版](diagrams.md)（消息格式/充电时序/状态机） · 🔬 [原理深挖](principles.md)（WebSocket 连接/动作清单/1.6 vs 2.0.1） · 🚀 [进阶扩展](advanced.md)（智能充电/安全/GB/T 27930 与 ISO 15118 车桩通信）

## 用在哪

充电桩与运营平台（中心系统 Central System）之间的事实标准，由开放充电联盟 OCA 维护。桩开机连上平台、刷卡鉴权、开始/结束充电、电量上报、远程启停、固件升级、负荷调控，全走 OCPP。国内运营商平台对接第三方桩、桩企出海（欧洲强制要求支持 OCPP 的场景越来越多），基本都要过这一关。注意分工：OCPP 管「桩 ↔ 平台」，车与桩之间是另一套（直流 GB/T 27930、国际 ISO 15118），见 advanced。

## 核心概念

- **长连接**：桩主动向中心系统建 WebSocket 连接（OCPP-J，JSON 报文），子协议 `ocpp1.6` 或 `ocpp2.0.1`，URL 路径里带桩编号，如 `ws://host:9000/ocpp/CP-001`。连接建好后双方都能主动发请求——这是和 645/Modbus 主从轮询最大的不同：平台能随时下发 RemoteStartTransaction。
- **三种消息**：CALL `[2, uniqueId, action, payload]`、CALLRESULT `[3, uniqueId, payload]`、CALLERROR `[4, uniqueId, errorCode, 描述, 详情]`。uniqueId 由请求方生成、应答原样带回，靠它配对，一条连接可并行多个请求。
- **动作（action）**：桩→平台有 BootNotification、Heartbeat、Authorize、StartTransaction、MeterValues、StopTransaction、StatusNotification 等；平台→桩有 RemoteStartTransaction、RemoteStopTransaction、Reset、SetChargingProfile、UpdateFirmware 等。
- **交易（transaction）**：一次充电是一个 transaction，中心系统在 StartTransaction 应答里分配 transactionId，之后的 MeterValues、StopTransaction 都带它；电量 = meterStop − meterStart（Wh 整数）。
- **枪状态机**：Available → Preparing → Charging → Finishing → Available，另有 SuspendedEV/SuspendedEVSE、Reserved、Unavailable、Faulted，变化时发 StatusNotification。
- **心跳**：BootNotification 应答给出 interval（秒），桩按此周期发 Heartbeat，应答带平台时间顺便校时。

## 消息示例

```json
[2,"CP-001-1","BootNotification",{"chargePointVendor":"LabVendor","chargePointModel":"AC-7kW"}]
[3,"CP-001-1",{"currentTime":"2026-12-20T06:00:00.000Z","interval":300,"status":"Accepted"}]
[2,"CP-001-6","StartTransaction",{"connectorId":1,"idTag":"CARD-001","meterStart":12345000,"timestamp":"2026-12-20T06:00:00.000Z"}]
[3,"CP-001-6",{"idTagInfo":{"status":"Accepted"},"transactionId":1001}]
```

## 本目录代码

- `frames.py` — OCPP-J 消息构造/解析/校验，常用动作便捷构造（1.6 为主）
- `simulator.py` — 模拟一台桩 + 中心系统，本地函数跑一轮完整充电

## 待扩展

- [ ] 真实 WebSocket 客户端/服务端（标准库无 WS 服务端，需第三方库或手写握手）
- [ ] OCPP 2.0.1 的 TransactionEvent 与设备模型（Get/SetVariables）
- [ ] 智能充电曲线 SetChargingProfile 的校验与下发模拟
- [ ] 离线交易缓存与断线重连补报
