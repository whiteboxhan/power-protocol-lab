# OCPP 原理深挖

## 连接模型：为什么是 WebSocket 长连接

充电桩多在 NAT/4G 网络后面，平台无法主动连进来；但平台又要随时远程启动、调功率。解法是桩主动建一条 WebSocket 长连接并保活（心跳），平台的下行请求复用这条连接。连接参数三件套：

- URL：`ws(s)://host:port/<路径>/<chargePointId>`，桩编号在路径里，平台靠它认桩（早期 SOAP 版 OCPP-S 靠 WS-Addressing 头，现在基本只用 JSON 版 OCPP-J）。
- 子协议：握手时 `Sec-WebSocket-Protocol: ocpp1.6`（或 `ocpp2.0.1`），双方协商版本，不匹配直接断开——联调第一坑就是子协议没带或写错。
- 鉴权：1.6 常用 HTTP Basic Auth（桩编号+密码）在握手时带上；2.0.1 引入安全等级（见 advanced）。

断线重连是桩端必修课：指数退避、重连后重新 BootNotification、把离线期间的交易（Start/Stop/MeterValues）按时间顺序补报，uniqueId 重新生成但 transactionId 不变。

## 消息骨架：2 / 3 / 4

```
CALL       [2, uniqueId, action, payload]
CALLRESULT [3, uniqueId, payload]
CALLERROR  [4, uniqueId, errorCode, errorDescription, errorDetails]
```

- uniqueId：请求方生成，字符串最长 36 字符，常用 UUID 或自增序号。应答必须原样带回；收到未知 uniqueId 的应答直接丢弃。
- payload 永远是 JSON 对象（哪怕 Heartbeat 也是 `{}`），字段名驼峰，时间 ISO 8601 UTC（`2026-12-20T06:00:00.000Z`）。
- CALLERROR 错误码是枚举：NotImplemented、NotSupported、InternalError、ProtocolError、SecurityError、FormationViolation、PropertyConstraintViolation、OccurrenceConstraintViolation、TypeConstraintViolation、GenericError。格式错回 FormationViolation，不认识的动作回 NotImplemented——别断连接。
- 请求超时：规范建议等应答超时后可重发，但要注意 StartTransaction 重发会不会生成两笔交易，平台侧应做幂等（同桩同枪同时刻只认一笔）。

## 1.6 动作清单（按方向）

桩 → 中心系统：

| 动作 | 用途 |
|---|---|
| BootNotification | 上电注册，报厂商/型号/固件，应答给心跳间隔与平台时间 |
| Heartbeat | 保活+校时 |
| Authorize | 刷卡/扫码鉴权 idTag，应答 idTagInfo.status |
| StartTransaction | 开始充电，报 meterStart，应答分配 transactionId |
| MeterValues | 充电中周期上报电量/功率/电压电流采样 |
| StopTransaction | 结束充电，报 meterStop 与 reason |
| StatusNotification | 枪状态变化（connectorId=0 表示整桩） |
| DataTransfer | 厂商私有扩展通道 |
| Diagnostics/FirmwareStatusNotification | 诊断日志/固件升级进度 |

中心系统 → 桩：RemoteStartTransaction、RemoteStopTransaction、Reset（Hard/Soft）、UnlockConnector、ChangeAvailability、Change/GetConfiguration、ClearCache、GetLocalListVersion/SendLocalList（本地鉴权名单）、ReserveNow/CancelReservation（预约）、SetChargingProfile/ClearChargingProfile/GetCompositeSchedule（智能充电）、GetDiagnostics、UpdateFirmware、TriggerMessage（让桩立刻报某个状态）、DataTransfer。

几个易错字段：

- MeterValues 的 sampledValue.value 是**字符串**不是数字（`"12350250"`），measurand 指明量（Energy.Active.Import.Register 电量、Power.Active.Import 功率、Voltage、Current.Import、SoC 等），unit 指明 Wh/kWh/W 等；不写 measurand 默认就是电量寄存器值。
- meterStart/meterStop 是 Wh **整数**累计读数，不是本次电量；算费时两者相减。
- idTag 最长 20 字符；idTagInfo.status 有 Accepted/Blocked/Expired/Invalid/ConcurrentTx（同一张卡已在别处充电）。
- BootNotification 应答 status=Pending/Rejected 时桩要等 interval 后重试，不能直接开始营业。

## 1.6 vs 2.0.1

帧骨架（2/3/4）不变，payload 大改，所以两版不互通、靠子协议区分：

- 概念改名：Charge Point → Charging Station，枪 connector 之上加了 EVSE（一台桩可多个 EVSE、每个 EVSE 多个 connector）。
- 交易合并：StartTransaction/MeterValues/StopTransaction 合并为 TransactionEvent，用 eventType=Started/Updated/Ended + triggerReason 区分，交易 ID 改为桩生成的字符串（不再等平台分配）。
- 鉴权升级：idTag → idToken（带 type：ISO14443、eMAID、Central 等），支持 ISO 15118 的 Plug&Charge 证书鉴权。
- 设备模型：配置项从扁平的 Get/ChangeConfiguration 升级为组件/变量模型（GetVariables/SetVariables、GetBaseReport），可上报的变量数以百计。
- 安全：三级安全配置（Basic Auth → TLS+Basic Auth → TLS+客户端证书），固件签名、证书管理（InstallCertificate 等）。
- 智能充电、显示屏消息、成本显示（CostUpdated）等新功能。

现实：存量与国内项目仍以 1.6 为主，2.0.1 在欧洲新桩上推进；做平台最好双栈，桩端先保证 1.6 过 OCA 认证测试。

## 与其它协议的分工

- 桩 ↔ 平台：OCPP（本模块）。
- 车 ↔ 桩：直流充电国内 GB/T 27930（CAN），国际 ISO 15118（电力线通信）；交流充电靠 CP 信号线 PWM + 简单状态，智能化部分也归 15118。
- 平台 ↔ 平台（漫游互联互通）：OCPI；平台 ↔ 电网/聚合商：OpenADR、IEC 61850 等。
- 桩内电表 ↔ 桩主控：常是 DL/T 645 或 Modbus 抄表，OCPP 上报的电量就来自这里。
