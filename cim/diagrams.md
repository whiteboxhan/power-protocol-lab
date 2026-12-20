# CIM 图解

## 图 1：类层次（节选）

```
IdentifiedObject ── mRID / name
└─ PowerSystemResource
   └─ Equipment ── equipmentContainer（变电站/电压等级）
      ├─ GeneratingUnit ──────── maxOperatingP / minOperatingP
      └─ ConductingEquipment ─── BaseVoltage 引用
         ├─ Breaker ──────────── normalOpen / open
         ├─ BusbarSection
         ├─ ACLineSegment ────── r / x / bch / length
         ├─ EnergyConsumer ───── p / q
         └─ SynchronousMachine ─ ratedS，引用 GeneratingUnit

Terminal ──引用──▶ ConductingEquipment
    └─────引用──▶ ConnectivityNode
BaseVoltage / Substation / VoltageLevel 为支撑类
```

## 图 2：小型电网的端子—节点连接（simulator 模型）

```
GEN1(机组)◀─引用─ SM1 ──T─[CN1]─T── BRK1 ──T─[CN2]─T── BUS1
                                                        │
                                              BUS1 ──T─[CN3]─T── LINE1
LINE1 ──T─[CN4]─T── BUS2 ──T─[CN5]─T── LOAD1

读法：设备—端子(T)—连接节点(CN)—端子—设备，同节点即相连。
电气路径: SM1 → BRK1 → BUS1 → LINE1 → BUS2 → LOAD1
BRK1 分闸后: {SM1} {BRK1} {BUS1,LINE1,BUS2,LOAD1} 三个分量
```

## 图 3：CIM XML 片段与对象对应

```
对象 Breaker(mrid="BRK1", normal_open=False, base_voltage_id="BV220")
        │  to_xml()
        ▼
<cim:Breaker rdf:ID="_BRK1">
  <cim:IdentifiedObject.name>出口断路器</cim:IdentifiedObject.name>
  <cim:ConductingEquipment.BaseVoltage rdf:resource="#_BV220"/>
  <cim:Breaker.normalOpen>false</cim:Breaker.normalOpen>
  <cim:Breaker.open>false</cim:Breaker.open>
</cim:Breaker>
        │  from_xml() 按类名建对象、属性名填字段、resource 记引用
        ▼
回读对象与原对象字段一致，二次导出逐字相同
```

## 图 4：拓扑遍历（邻居两跳）

```
neighbors(BUS1):
  BUS1 的端子 T_BUS1_1 挂 CN2 ─▶ CN2 上其他端子: T_BRK1_2 ─▶ BRK1
  BUS1 的端子 T_BUS1_2 挂 CN3 ─▶ CN3 上其他端子: T_LINE1_1 ─▶ LINE1
  结果 [BRK1, LINE1]；BRK1 分闸时按开关状态过滤，结果只剩 [LINE1]
```
