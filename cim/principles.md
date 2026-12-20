# CIM 原理深挖

## 为什么需要公共信息模型

电网数据散在 EMS、配电自动化、GIS、生产管理等系统里，各说各话：同一条线路在三个系统里三个名字、三套参数。CIM 的做法是定一套公共语言——统一的类（线路、断路器、负荷……）、统一的属性、统一的关系——各系统把自己的数据映射到 CIM 再交换，接口从 N×N 变成 N。IEC 61970 管输电/EMS 侧，61968 管配电侧，61925 等管市场侧，核心类同源。

## 类层次：继承即分类

```
IdentifiedObject                 mRID、name、description
└ PowerSystemResource
  └ Equipment                    有容器归属（变电站/电压等级）
    ├ GeneratingUnit             机组：最大/最小出力（无端子）
    └ ConductingEquipment        导电设备：有端子、有基准电压
      ├ Breaker                  normalOpen、open
      ├ BusbarSection            母线段
      ├ ACLineSegment            r、x、bch、length
      ├ EnergyConsumer           p、q
      └ SynchronousMachine       ratedS，关联 GeneratingUnit
```

两个易错点：`GeneratingUnit` 不是导电设备，它没有端子，电气连接靠 `SynchronousMachine`（同步机）并引用机组；`name` 是给人看的，系统对齐靠 `mRID`，同名不同 mRID 就是两个设备。

## 拓扑连接：Terminal + ConnectivityNode

CIM 不用「设备 A 连设备 B」的直接引用，而用两级间接：每个导电设备有若干 `Terminal`（端子，带序号 sequenceNumber），端子挂到 `ConnectivityNode`（连接节点）。挂同一节点的端子即同一电气点。好处：母线、T 接、开关站复杂接线都能表达；改接线只改端子挂靠，不动设备本身。代价：查「谁连着谁」要走 设备→端子→节点→端子→设备 两跳，本目录 `neighbors()` 就是这个走法。

## RDF/XML 序列化（CIM XML）

模型文件是 RDF/XML 语法、cim 命名空间：

```xml
<cim:Breaker rdf:ID="_BRK1">
  <cim:IdentifiedObject.name>出口断路器</cim:IdentifiedObject.name>
  <cim:Breaker.normalOpen>false</cim:Breaker.normalOpen>
  <cim:ConductingEquipment.BaseVoltage rdf:resource="#_BV220"/>
</cim:Breaker>
```

规则：对象元素名是类名，`rdf:ID` 是下划线加 mRID；属性元素名是「定义该属性的类.属性名」（name 归 IdentifiedObject，所以写全称）；标量放文本，引用放 `rdf:resource="#_目标mRID"`。解析时按类名建对象、按属性名填字段、引用先记 mRID 后校验——本目录 `to_xml()/from_xml()` 即此规则的最小实现，导出再导入应逐字一致。

## 拓扑处理：从连接模型到计算模型

连接模型（ConnectivityNode 级）太细，潮流计算要的是母线级模型：按开关当前状态把被闭合开关连通的连接节点归并成 `TopologicalNode`，分闸开关两侧自然断开，电网分成若干电气岛。本目录的 `reachable()/connected_components()` 是这一步的雏形：分闸断路器不导通，遍历不穿过它，分量数即电气岛数。真实系统还会生成 TP（拓扑）、SV（状态变量/潮流结果）等分包文件。

## 模型分包与边界

大电网模型按用途拆文件：EQ（设备静态参数）、SSH（开关状态等稳态假设）、TP（拓扑归并结果）、SV（电压/功率计算结果）、GL（地理坐标）。跨调度辖区拼接靠边界模型（Boundary）：联络线两端各留半条，边界点 mRID 双方约定一致，拼起来不重不漏。这与 ICCP 双边表是同一思想：跨系统先约定标识与边界，再交换数据。
