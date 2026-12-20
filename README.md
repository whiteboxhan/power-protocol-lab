# power-protocol-lab

新能源电力系统常用通信协议学习仓库：每个协议配学习笔记、可运行的模拟器/解析器和测试报文，慢慢扩展。

## 为什么学这些

光伏、风电、储能、充电桩、智能变电站的设备之间靠协议说话。逆变器和 EMS 之间是 Modbus，场站和调度之间是 IEC 104，变电站内部是 IEC 61850，电表是 DL/T 645，电池簇内部是 CAN。把这些协议搞懂，等于拿到新能源行业设备通信的通行证。

## 路线图

### 第一层：核心必学

| 协议 | 用在哪 | 状态 |
|---|---|---|
| Modbus RTU/TCP（含 SunSpec） | 逆变器、储能 PCS、BMS、电表、气象站 | ✅ 已完成（图解+深挖+模拟器+测试） |
| IEC 60870-5-104 / 101 | 场站与调度主站通信 | ✅ 已完成（图解+深挖+模拟器+测试） |
| IEC 61850（DL/T 860）MMS/GOOSE/SV | 智能变电站、升压站 | ✅ 已完成（图解+深挖+模拟器+测试） |
| DL/T 645 | 国内电能表 | ✅ 已完成（图解+深挖+模拟器+测试） |
| CAN / CANopen | 储能 BMS、充电模块 | ✅ 已完成（图解+深挖+模拟器+测试） |
| MQTT | 云平台、物联网网关 | ✅ 已完成（图解+深挖+模拟器+测试） |

### 第二层：重要扩展

| 协议 | 用在哪 | 状态 |
|---|---|---|
| DL/T 698.45 | 用电信息采集、电表新规约 | ⏳ |
| DLMS/COSEM（IEC 62056） | 国际电表 | ⏳ |
| OPC UA | 工业互联、EMS/SCADA 集成 | ⏳ |
| OCPP / GB/T 27930 / ISO 15118 | 充电桩与平台、车桩通信 | ⏳ |
| DNP3 | 北美电力 SCADA | ⏳ |
| IEC 61400-25 | 风电场通信 | ⏳ |
| IEEE C37.118 | PMU 同步相量 | ⏳ |
| ICCP / TASE.2（IEC 60870-6） | 调度中心间数据交换 | ⏳ |
| CIM（IEC 61970/61968） | 电网数据模型 | ⏳ |

### 第三层：了解即可

PTP（IEEE 1588）/ NTP / IRIG-B 对时、COMTRADE 故障录波、IEC 62351 通信安全、OpenADR / IEEE 2030.5 需求响应、EtherCAT / PROFINET / EtherNet/IP 工业总线、LoRaWAN / NB-IoT 无线抄表。

## 每个协议的学习方式

1. **笔记**：应用场景、报文结构、关键概念，写在各协议目录的 README 里
2. **代码**：纯 Python 标准库实现的帧解析 + 模拟器，不依赖第三方库，看得清每个字节
3. **测试**：用真实格式的报文样例做单元测试，可复现、可验证

## 快速开始

```bash
# 运行全部测试
python3 -m unittest discover -s tests -v

# 启动 Modbus TCP 从站模拟器（默认端口 1502）
python3 -m modbus.simulator

# 另开终端，用客户端读写寄存器
python3 -m modbus.client
```

## 目录

```
docs/       协议全景与学习顺序
modbus/     Modbus RTU/TCP 解析与模拟器
iec104/     IEC 60870-5-104 解析与子站模拟器
iec61850/   IEC 61850 GOOSE 解析与模拟
dlt645/     DL/T 645 电表帧解析与模拟电表
canbus/     CAN 位级帧解析与 CANopen BMS 模拟
mqtt/       MQTT 报文编解码与 Broker 模拟
tests/      单元测试
```
