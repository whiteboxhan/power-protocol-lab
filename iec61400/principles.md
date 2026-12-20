# IEC 61400-25 原理深挖

## 为什么是“模型”而不是“帧”

645、Modbus 这类协议定义的是字节怎么排、寄存器几号是什么量，量表各厂家自定。61400-25 反过来：先把风机拆成标准部件（逻辑节点）和标准数据（数据对象），给每个量起全行业一致的名字和类型，传输再映射到 MMS/Web 服务。SCADA 对接新厂家风机时读的是同一套对象名，不用重写点表——代价是实现重：要跑 MMS 栈、维护模型与 SCL 配置文件。

## 信息模型五层

```
IED  WT01                     一台风机（或测风塔、场级控制器）
 └ LD  WT01CTRL               逻辑设备：一个功能分组
    ├ LN  WROT1               逻辑节点：转子（类 WROT + 实例号 1）
    │   ├ DO RotSpd (MV)      数据对象：转速，类型 MV
    │   │   ├ DA mag.f        数据属性：幅值（浮点）
    │   │   ├ DA quality      质量
    │   │   └ DA t            时标
    │   └ DO PtchAng (MV)     桨距角
    ├ LN  WMET1               气象：WindSpd / WindDir
    └ LN  LLN0                公共节点：数据集、报告控制块挂这里
```

- LN 类名 4 字母：首字母是组别（W=风电，M=测量，L=系统），后三字母是功能。实例号区分同类多个（如四台变流器 `WCNV1..4`）；`LLN0` 是特例，类名自带 0。
- DO 名是标准缩写（`RotSpd`、`PtchAng`、`YawErr`），厂家扩展数据要加命名空间前缀，不能和标准名撞。
- 功能约束 FC 标明 DO 的侧面：`MX` 测量、`ST` 状态、`CO` 控制、`SP` 设定值、`CF` 配置、`DC` 描述、`RP/BR` 报告。完整引用常写成 `WT01CTRL/WROT1.RotSpd[MX]` 形式区分。

## 数据类 CDC

CDC 是 DO 的类型模板，规定它有哪些 DA，全部复用 61850-7-3：

| CDC | 含义 | 关键 DA | 风电例子 |
|---|---|---|---|
| MV | 模拟量测量 | mag.f、quality、t | RotSpd、WindSpd、TotW |
| CMV | 复数测量 | cVal 幅值/相角 | 并网点相量（少用） |
| WYE / DEL | 三相测量 | phsA/B/C、phsAB/BC/CA | MMXU 的电流/线电压 |
| SPS / DPS | 单/双点状态 | stVal、quality、t | 刹车状态、开关位置 |
| INS / ENS | 整数/枚举状态 | stVal、quality、t | TurSt 运行状态、YawSt |
| ASG / ING / SPG | 设定值 | setMag/setVal | WMax 限功率上限 |
| APC / SPC | 可控量 | ctlVal + oper 结构 | WSet 有功给定、启停机 |

质量 quality 的 validity 两位：`good=00`、`invalid=01`、`reserved=10`、`questionable=11`，外加细节位（溢出、超范围、旧数据、传感器故障等）。风速超切出、传感器结冰时值还在但质量降级，SCADA 应看质量再决定是否采信——这是它比裸寄存器表强的地方。

## 信息交换模型（-25-3）

服务模型与 61850-7-2 基本同源：

- **报告**：数据集（DO 清单）+ 报告控制块（触发条件、缓存与否）。触发原因：data-change 变位、quality-change 质量变、integrity 周期完整性、general-interrogation 总召唤。缓存报告（BRCB）断线重连可补送，非缓存（URCB）丢了就丢。
- **日志**：事件按时序存档（故障、报警、启停），可按时间段查询。
- **控制**：设定值/可控 DO 带操作结构（ctlVal、originator、ctlNum、T），支持直控与选择后执行（SBO），限功率、启停机走这条。
- **文件/定值组**：录波、日志文件传输与参数组切换，沿用 61850 做法。

## 映射到通信剖面（-25-4）

- **MMS**（61850-8-1）：主流。对象引用映射为 MMS 命名变量（`WT01CTRL/WROT1$MX$RotSpd$mag$f` 式），报告映射为 InformationReport，TCP 102 端口，ASN.1/BER 编码。
- **Web 服务**：-25-4 给出的另一剖面，面向场级/集控层集成，XML 编码、易穿防火墙，但实时性与开销不如 MMS，机组层少见。
- 本仓库 `frames.py` 用 dict+JSON 做等价简化：结构、引用、质量、时标都保留，只把线上编码换掉，方便看清模型本身。

## 与 IEC 61850 的异同

| | IEC 61850 | IEC 61400-25 |
|---|---|---|
| 对象 | 变电站：间隔、开关、保护 | 风电场：风机部件、气象、场控 |
| LN 组别 | P 保护、X 开关、C 控制、M 测量… | 新增 W 组，复用 M/L 等 |
| 数据类/服务 | 7-3 CDC、7-2 ACSI | 基本复用，不另起炉灶 |
| 映射 | MMS、GOOSE、SV 采样值 | 以 MMS/Web 服务为主，机组层一般不用 GOOSE/SV |
| 节奏 | 保护毫秒级 | 监控秒级，气象/状态为主 |

一句话：61400-25 = 61850 的建模与服务 + 风电专用 LN 目录。懂 61850，学它只需补 W 组节点表。
