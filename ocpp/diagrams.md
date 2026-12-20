# OCPP 图解

## 图 1：消息骨架

```
CALL        [ 2 , "CP-001-6" , "StartTransaction" , {payload} ]
              │        │                │                 │
            类型     uniqueId          动作名           JSON 对象
                    (应答原样带回)

CALLRESULT  [ 3 , "CP-001-6" , {"idTagInfo":{...},"transactionId":1001} ]
CALLERROR   [ 4 , "CP-001-6" , "FormationViolation" , "描述" , {} ]
```

## 图 2：一轮充电时序（App 扫码远程启动）

```
充电桩 CP-001                          中心系统
    │  WebSocket 连接 (子协议 ocpp1.6)     │
    │ ───────────────────────────────────▶│
    │  BootNotification                   │
    │ ───────────────────────────────────▶│  注册，返回心跳间隔 300s
    │  StatusNotification Available       │
    │ ───────────────────────────────────▶│
    │  Heartbeat ────────────────────────▶│  周期保活+校时
    │                                     │  用户 App 点「开始充电」
    │  RemoteStartTransaction             │
    │ ◀───────────────────────────────────│
    │  CALLRESULT {status:Accepted}       │
    │ ───────────────────────────────────▶│
    │  StatusNotification Preparing       │  已插枪待充
    │ ───────────────────────────────────▶│
    │  Authorize {idTag}                  │
    │ ───────────────────────────────────▶│  鉴权通过
    │  StartTransaction {meterStart}      │
    │ ───────────────────────────────────▶│  分配 transactionId=1001
    │  StatusNotification Charging        │
    │ ───────────────────────────────────▶│
    │  MeterValues (电量/功率, 周期)       │
    │ ───────────────────────────────────▶│
    │  StopTransaction {meterStop}        │
    │ ───────────────────────────────────▶│  电量=meterStop-meterStart
    │  StatusNotification Available       │
    │ ───────────────────────────────────▶│  拔枪，回到空闲
```

## 图 3：枪状态机（1.6）

```
            插枪/远程启动        开始充电
 Available ─────────────▶ Preparing ──────▶ Charging
    ▲                                            │  │
    │ 拔枪                     充满/停充          │  │ 车或桩暂停
    │                                            ▼  ▼
    └────────────── Finishing ◀────────── SuspendedEV / SuspendedEVSE
                      (停充未拔枪)

 旁支: Reserved(被预约)  Unavailable(平台禁用)  Faulted(故障, errorCode 说明)
 connectorId=0 的 StatusNotification 表示整桩状态，不是某一把枪。
```

## 图 4：协议分工全景

```
        OCPI(漫游)        OpenADR/61850(电网调控)
           │                     │
   ┌───────▼─────────────────────▼───────┐
   │            运营平台/中心系统          │
   └──────────────────┬──────────────────┘
                      │ OCPP (WebSocket+JSON)  ← 本模块
   ┌──────────────────▼──────────────────┐
   │                充电桩                │◀─ 645/Modbus ─ 桩内电表
   └──────────────────┬──────────────────┘
                      │ GB/T 27930(CAN) / ISO 15118(PLC)
   ┌──────────────────▼──────────────────┐
   │            电动汽车 + BMS            │
   └─────────────────────────────────────┘
```
