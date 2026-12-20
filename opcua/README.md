# OPC UA 学习笔记

> 📊 [图解版](diagrams.md)（消息结构/建连时序/Read 流程） · 🔬 [原理深挖](principles.md)（UA-TCP/SecureChannel/Session/节点模型） · 🚀 [进阶扩展](advanced.md)（订阅/方法/安全/常见坑）

## 用在哪

工业自动化的通用语言：PLC、SCADA、MES、储能 EMS、光伏逆变器网关
之间交换数据。OPC UA（IEC 62541）取代老 OPC Classic（基于 Windows
DCOM），跨平台、自带信息模型与安全机制。新能源场站里，站控/EMS
读逆变器、储能 PCS、BMS 的点表，越来越多走 OPC UA；
和 Modbus 的关系：Modbus 是寄存器清单，OPC UA 是带语义的节点树。

## 核心概念

- **节点模型**：一切皆节点——对象、变量、方法、类型。节点用
  NodeId 定位：命名空间索引 + 标识，如 `ns=2;s=Boiler.Temperature`
  或标准节点 `ns=0;i=2253`（Server 对象）。
- **属性**：每个节点有属性集，属性号 13=Value、3=BrowseName、
  4=DisplayName、14=DataType。Read 读的是"节点+属性"。
- **Variant**：值的自描述编码，1 字节掩码（类型号+数组位）+ 值，
  如 `0B` + 8 字节 double。类型号 1=Boolean、6=Int32、11=Double、
  12=String。
- **服务**：Read（631）/Write（673）/Browse（527）/订阅/方法调用，
  每条请求带 RequestHeader，应答逐项回 StatusCode（0=Good）。
- **三层连接**：UA-TCP Hello/ACK 协商缓冲区 → OpenSecureChannel
  建安全通道（策略/证书/令牌）→ Create/ActivateSession 建会话
  （用户认证），之后才发服务。

## 消息结构

`MSG F | 总长(4,小端) | 通道号 | 令牌号 | 序列号 | 请求号 | 服务NodeId | RequestHeader | 参数`

## 本目录代码

- `frames.py` — UA-TCP Hello/ACK、消息头、NodeId/Variant 编解码、
  OpenSecureChannel、Read/Write 请求与应答构造解析
- `simulator.py` — 模拟一台 OPC UA 服务器节点树，应答 Hello/OPN/Read/Write

## 待扩展

- [ ] CreateSession/ActivateSession 字节与用户令牌（匿名/用户名/X509）
- [ ] Browse 浏览节点树与引用（Organizes/HasComponent）
- [ ] Subscription + MonitoredItem 订阅变化通知（Publish）
- [ ] 安全策略 Basic256Sha256 签名加密与证书校验
