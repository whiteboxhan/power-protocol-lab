# DLMS/COSEM 学习笔记（IEC 62056）

> 📊 [图解版](diagrams.md)（HDLC 帧/建链时序/GET 流程） · 🔬 [原理深挖](principles.md)（HDLC/OBIS/A-XDR/LN 关联四层） · 🚀 [进阶扩展](advanced.md)（Profile/事件/安全/常见坑）

## 用在哪

国际电表的通用语言：欧洲智能电表、国内出口表、部分工商业表与关口表的
国际规约模式。采集系统（HES/MDM）通过 HDLC 串口、光口或 TCP（Wrapper，
端口 4059）抄表。和 DL/T 645 的关系：645 是国内事实标准、DI 编码；
DLMS/COSEM 是国际标准、对象模型——同一块表常双规约，理解 DLMS 就理解了
"电表 = 一组带属性和方法的对象"这套建模。

## 核心概念

- **COSEM 对象**：表内一切量都是对象，由类号（Class，如 Register=3、
  Clock=8、ProfileGeneric=7）+ OBIS 码（6 字节，如 `1.0.1.8.0.255`
  正向有功总电能）定位；读属性 2 得值，Register 属性 3 是
  scaler_unit（倍率+单位），物理量 = 值 × 10^scaler。
- **OBIS 码**：A.B.C.D.E.F 六段，A 介质（1=电）、C 物理量、D 处理方式、
  F 费率/存储号（255=当前值）。
- **A-XDR 编码**：带类型标签的值编码，如 `06 00 01 E2 40` =
  double-long-unsigned(6) 123456。大端，长度 <128 一字节。
- **服务**：LN 关联下 GET（0xC0）读属性、SET（0xC1）写属性、
  ACTION（0xC3）调方法（如拉合闸）；应答 0xC4/0xC5/0xC7。
- **HDLC 链路**：0x7E 定界，SNRM/UA 建链，I 帧带序号传 APDU，
  HCS 护帧头、FCS 护全帧，CRC-16/X25。
- **关联（Association）**：建链后还要 AARQ/AARE 建应用关联，协商
  应用上下文（LN/SN）、认证等级与安全套件，才能发服务。

## 帧结构

`7E | 帧格式(2) | 目的地址 | 源地址 | 控制 | HCS | LLC头(E6 E6 00) | APDU | FCS | 7E`

## 本目录代码

- `frames.py` — HDLC 组帧/解析、地址编码、OBIS、A-XDR 常用类型、
  GET/SET/ACTION 请求与应答
- `simulator.py` — 模拟一块 DLMS 电表对象字典，应答 SNRM 与 GET/SET/ACTION

## 待扩展

- [ ] AARQ/AARE 的 BER 编码与低/高等级认证（HLS）挑战应答
- [ ] 块传输（GET-Response with DataBlock）与 ProfileGeneric 负荷曲线
- [ ] Wrapper（TCP 4059）封装与 IEC 62056-21 光口模式切换
- [ ] 安全套件 AES-GCM 加密/签名 APDU（glo_/ded_ 前缀）
