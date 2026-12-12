# IEC 61850 / DL/T 860 学习笔记

> 📊 [图解版（配 GOOSE 具体帧）](diagrams.md) · 🔬 [原理深挖：逻辑节点模型](principles.md)

## 用在哪

智能变电站、光伏/储能升压站内部。标准化数据模型 + MMS 站控层 + GOOSE/SV 过程层 + SCL 配置，解决不同厂家互操作。

## 本目录代码

- `goose.py` — GOOSE 以太网帧构造/解析（组播 MAC、VLAN、APPID、ASN.1 PDU）
- `simulator.py` — 保护跳闸发布/订阅模拟：stNum/sqNum、心跳重发、订阅者判新事件

```bash
python3 -m iec61850.simulator
```

注：学习简化版，PDU 数据类型只支持布尔；真实抓包需原始套接字权限和真实交换机组播环境。

## 待扩展

- [ ] SV 采样值帧解析
- [ ] MMS 报告控制块概念模拟
- [ ] SCL 文件（ICD/SCD）结构解析
- [ ] 数据集多类型值（整数、浮点、双点）
