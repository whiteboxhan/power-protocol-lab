# CIM 学习笔记

> 📊 [图解版](diagrams.md)（类层次/端子连接/拓扑遍历） · 🔬 [原理深挖](principles.md)（模型分包/RDF-XML/拓扑处理） · 🚀 [进阶扩展](advanced.md)（模型交换/增量更新/常见坑）

## 用在哪

CIM（Common Information Model，公共信息模型，IEC 61970 / 61968）不是线缆规约，而是一套电网信息模型标准：用统一的类和关系描述发电机、线路、断路器、负荷、变电站，让 EMS、配电自动化、GIS、资产管理等系统能交换电网模型而不必两两定制接口。调度主站导入厂站模型、省地模型拼接、仿真软件读电网断面，背后多是 CIM XML 文件。

## 核心概念

- **类层次**：一切对象继承 `IdentifiedObject`（mRID + name）；`PowerSystemResource → Equipment → ConductingEquipment` 是设备主干，`Breaker`、`ACLineSegment`、`EnergyConsumer`、`BusbarSection`、`SynchronousMachine` 都在导电设备之下；`GeneratingUnit` 是设备但无端子，经同步机并网。
- **mRID**：全局唯一标识，模型交换时靠它对齐同一设备，改名不变、终身不变。
- **拓扑连接**：设备不直接互引，靠 `Terminal`（端子）挂 `ConnectivityNode`（连接节点）：同节点的端子电气相连。线路两端各一个端子，断路器两个端子，负荷/同步机一个端子。
- **容器与电压等级**：`Substation`、`VoltageLevel`、`BaseVoltage` 给设备归属和电压等级，`ConductingEquipment.BaseVoltage` 引用基准电压。
- **CIM XML（RDF/XML）**：模型序列化为 RDF/XML：对象是 `cim:类名` 元素带 `rdf:ID="_mRID"`，标量属性是子元素，引用属性用 `rdf:resource="#_mRID"`。

## 本目录代码

- `frames.py` — CIM 对象模型（类层次 dataclass）、RDF/XML 生成与解析（标准库 xml）、引用校验、拓扑遍历（邻居/可达/路径/电气岛）
- `simulator.py` — 构造小型电网（发电机—母线—线路—负荷），导出 CIM XML 并解析回读验证

## 待扩展

- [ ] TopologicalNode 拓扑归并（连接节点按开关状态合并）
- [ ] 模型分包：EQ/SSH/TP/SV 文件拆分与边界模型
- [ ] 增量模型（差异文件）导入
- [ ] 量测模型 Analog/Discrete 与 104 点表映射
