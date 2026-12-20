# OCPP 进阶扩展

## 智能充电（Smart Charging）

平台用 SetChargingProfile 给桩下发功率/电流上限曲线：profile 分三层用途——ChargePointMaxProfile（整桩上限）、TxDefaultProfile（默认交易曲线）、TxProfile（针对某一笔交易）；曲线是时间段序列（startPeriod + limit），stackLevel 决定叠加优先级，GetCompositeSchedule 可查询某时刻的合成上限。这是充电负荷参与需求响应、错峰、电网调控的抓手；桩端必须本地执行曲线，断网时按最后一条曲线继续，不能失控满功率。

## 本地名单、预约与离线

- SendLocalList 把一批 idTag 预置到桩里，断网时也能刷卡启动（LocalAuthorizeOffline 等配置项控制），联网后交易补报。
- ReserveNow 预约某把枪给某个 idTag，枪状态变 Reserved，超时或 CancelReservation 释放。
- 离线交易：Start/Stop 在本地缓存，恢复连接后按序上报；平台要能接受「迟到」的交易并正确计费，transactionId 的分配时机是双方最容易吵架的点（1.6 由平台分配，离线启动的交易只能先本地记、补报时再拿号）。

## 安全（2.0.1 三级配置）

Profile 1：无 TLS + Basic Auth（只适合内网）；Profile 2：TLS + Basic Auth；Profile 3：TLS + 客户端证书双向认证。配套能力：固件签名校验、证书安装/吊销（InstallCertificate、CertificateSigned）、安全事件上报（SecurityEventNotification）。1.6 时代大量桩是明文 ws + 弱口令，出海项目这是合规红线。

## 车桩通信一：GB/T 27930（国内直流充电）

OCPP 只管桩到平台；直流充电时车（BMS）与桩之间在国内走 GB/T 27930，基于 CAN 总线（250 kbit/s，扩展帧，报文编码借鉴 SAE J1939 的 PGN 思路），交流充电则主要靠 CP 信号线。27930 的充电过程分五阶段：

1. **物理连接**：插枪，CC 信号确认连接，桩给车辆低压辅助电源上电。
2. **充电握手**：桩周期发 CHM（充电机握手报文），车回 BHM（BMS 握手，含最高允许充电电压）；绝缘检测、泄放回路在此阶段完成。
3. **参数配置**：车发 BRM（辨识信息：电池类型/容量/厂商）、BCP（充电参数：单体最高电压、最高允许电流、总能量等）；桩发 CTS（时间同步）、CML（最大输出能力）；双方发 BRO/CRO 表示「准备就绪」，桩闭合输出接触器。
4. **充电阶段**：车周期发 BCL（需求电压/电流 + 充电模式），桩回 CCS（实际输出电压/电流、累计充电时间）；车发 BSM（电池状态：单体最高/最低电压温度、SOC 等），可选 BMV/BMT/BSP（单体电压/温度、预留）。桩按 BCL 需求调输出，任何一方异常发 BST/CST（中止原因）停充。
5. **充电结束**：双方发 BSD/CSD 统计报文（SOC、单体极值、充电电量、时间），断开接触器与辅助电源。

要点：报文多为周期发送、带超时判定（超时未收到即停充）；需求电流/电压的分辨率与偏移量编码要查表，别凭直觉；新一代大功率充电（ChaoJi 及 27930 的新版次）在此基础上扩展了功率等级、热管理与 V2G 双向等能力，做新桩要盯版本。桩把 27930 拿到的 SOC、需求功率等转译后，经 OCPP MeterValues 上报平台——两套协议在桩内汇合。

## 车桩通信二：ISO 15118（国际，Plug&Charge）

ISO 15118 是车与桩之间的高层通信，物理层用电力线通信（PLC，HomePlug Green PHY，信号耦合在 CP 线上），流程：SLAC 配对（车与桩在 PLC 网络里互相发现）→ SDP 发现桩的 IP → TCP/TLS 连接 → V2GTP 报文头 + EXI（二进制 XML）编码的请求/应答。能力：

- **Plug&Charge**：车内装合同证书，插枪即自动鉴权计费，不用刷卡扫码；证书链涉及车企（OEM provisioning）、运营商、根 CA，是整套 PKI 体系。OCPP 2.0.1 的 Authorize/Get15118EVCertificate 负责把证书请求转发到平台侧处理。
- **智能充电协商**：车上报电量需求与离场时间（15118-20 的双向功率传输 BPT 支持 V2G 放电），桩/平台回功率曲线——和 OCPP 的 SetChargingProfile 在桩内对接。
- 版本：15118-2（AC/DC 充电）已规模应用，15118-20 增加双向、无线充电、自动连接等。

对比记忆：27930 是 CAN 上「BMS 直接指挥桩输出」的工程协议，报文短、周期发；15118 是 IP 网络上「协商+证书」的 IT 协议，功能全但实现重。国内直流桩 27930 是必备，出口欧洲的桩则要 15118 + OCPP 2.0.1 的组合。

## 常见坑

- **子协议不带**：WebSocket 握手没声明 `ocpp1.6`，平台直接拒绝或连上后不回消息。
- **value 写成数字**：MeterValues 的 sampledValue.value 规范是字符串，写数字会被严格的平台回 FormationViolation。
- **uniqueId 复用**：并发请求共用一个 id，应答配对错乱；每条 CALL 必须新 id。
- **状态乱序**：没发 Preparing 直接 Charging、停充后不发 Finishing/Available，平台侧枪状态卡死，用户看到「桩被占用」。
- **时间格式**：必须 ISO 8601 UTC 带 Z，本地时间字符串会让计费时段全错；桩时钟靠 Boot/Heartbeat 应答校准。
- **Boot 被 Pending 还营业**：平台未批准（Pending/Rejected）时应重试注册，而不是直接接受充电。
- **心跳间隔自作主张**：按 Boot 应答的 interval 发，太密会被平台限流、太疏会被判离线。
