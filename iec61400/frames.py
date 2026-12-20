"""IEC 61400-25 信息模型与报告的构造/序列化（简化版）。

61400-25 不是一套字节帧格式，而是把 IEC 61850 的建模方法搬到风电：
一台风机是一个 IED，里面分逻辑设备（LD），LD 里是逻辑节点（LN），
LN 里是数据对象（DO），DO 里是数据属性（DA）。对象用引用定位：

    WT01CTRL/WROT1.RotSpd.mag.f
    └ IED+LD ┘ └LN┘ └DO┘ └DA┘

真实工程里这套模型映射到 MMS（61850-8-1）或 Web 服务传输，
线上是 ASN.1/BER 或 XML。这里用结构化 dict + JSON 做等价的
简化表示，把模型本身讲清楚，不实现 MMS 协议栈。

质量（quality）沿用 61850：validity 两位 good=00、invalid=01、
reserved=10、questionable=11，每个测量值都应带质量和时标。
"""
import json
from dataclasses import dataclass, field

# 功能约束 FC：同一个 DO 的不同侧面。MX 测量、ST 状态、CO 控制、
# SP 设定值、CF 配置、DC 描述、SG 定值组、RP 报告、LG 日志。
FUNCTIONAL_CONSTRAINTS = {
    "MX": "测量值", "ST": "状态信息", "CO": "控制", "SP": "设定值",
    "CF": "配置", "DC": "描述", "SG": "定值组", "RP": "报告",
    "BR": "缓存报告", "LG": "日志", "GO": "GOOSE", "EX": "扩展",
}

# 通用数据类 CDC（61850-7-3，61400-25-2 复用）：DO 的“类型模板”，
# 规定它有哪些 DA。MV 带 mag/quality/t，SPS 带 stVal/quality/t……
DATA_CLASSES = {
    "MV": "模拟量测量（mag.f + quality + t）",
    "CMV": "复数测量（cVal 的幅值/相角 + quality + t）",
    "WYE": "三相星形测量（phsA/phsB/phsC/neut）",
    "DEL": "三相三角形测量（phsAB/phsBC/phsCA）",
    "SPS": "单点状态（stVal 布尔 + quality + t）",
    "DPS": "双点状态（stVal: 中间/分/合/坏）",
    "INS": "整数状态（stVal 整数 + quality + t）",
    "ENS": "枚举状态（stVal 枚举 + quality + t）",
    "ACT": "保护动作（general + phsA/B/C）",
    "ASG": "模拟量设定值（setMag.f）",
    "ING": "整数设定值（setVal）",
    "SPG": "布尔设定值（setVal）",
    "APC": "模拟量可控（ctlVal + oper 结构）",
    "SPC": "单点可控（ctlVal 布尔 + oper 结构）",
}

# 风电逻辑节点（61400-25-2，W 打头）：
# 代码 -> (中文名, 说明, {DO 名: (CDC, 单位, 说明)})
LOGICAL_NODES = {
    "WTUR": ("风机整机", "整机状态与总览", {
        "TurSt": ("ENS", "", "风机运行状态（停机/待机/发电/故障）"),
        "TotW": ("MV", "kW", "整机有功功率"),
        "TotVAr": ("MV", "kvar", "整机无功功率"),
        "TotWh": ("MV", "kWh", "累计发电量"),
    }),
    "WROT": ("转子", "风轮与桨距系统", {
        "RotSpd": ("MV", "rpm", "转子转速"),
        "PtchAng": ("MV", "deg", "桨距角"),
        "RotTorq": ("MV", "kN·m", "转子转矩"),
    }),
    "WTRM": ("传动链", "主轴、齿轮箱、刹车", {
        "GearOilTmp": ("MV", "°C", "齿轮箱油温"),
        "BrkSt": ("SPS", "", "刹车状态"),
        "ShftSpd": ("MV", "rpm", "高速轴转速"),
    }),
    "WGEN": ("发电机", "发电机本体", {
        "GenSpd": ("MV", "rpm", "发电机转速"),
        "GenTmp": ("MV", "°C", "发电机绕组温度"),
        "GenW": ("MV", "kW", "发电机有功功率"),
    }),
    "WCNV": ("变流器", "全功率/双馈变流器", {
        "CnvW": ("MV", "kW", "变流器输出有功"),
        "DcV": ("MV", "V", "直流母线电压"),
        "CnvTmp": ("MV", "°C", "变流器温度"),
    }),
    "WTRF": ("箱变", "机组升压变压器", {
        "TrfTmp": ("MV", "°C", "变压器温度"),
        "TrfW": ("MV", "kW", "变压器有功"),
    }),
    "WNAC": ("机舱", "机舱环境与姿态", {
        "NacTmp": ("MV", "°C", "机舱温度"),
        "NacDir": ("MV", "deg", "机舱朝向（偏航位置）"),
        "VibAmp": ("MV", "mm/s", "机舱振动幅值"),
    }),
    "WYAW": ("偏航", "偏航系统", {
        "YawErr": ("MV", "deg", "偏航误差（风向-机舱朝向）"),
        "YawSt": ("ENS", "", "偏航状态（停止/左转/右转）"),
        "CableTwst": ("MV", "deg", "电缆扭缆角度"),
    }),
    "WTOW": ("塔筒", "塔筒结构", {
        "TowVib": ("MV", "mm/s", "塔筒振动"),
    }),
    "WMET": ("气象", "测风与环境", {
        "WindSpd": ("MV", "m/s", "风速"),
        "WindDir": ("MV", "deg", "风向"),
        "EnvTmp": ("MV", "°C", "环境温度"),
        "AirPres": ("MV", "hPa", "气压"),
    }),
    "WAPC": ("有功控制", "限功率/调频设定", {
        "WMax": ("ASG", "kW", "有功功率上限设定"),
        "WSet": ("APC", "kW", "有功功率给定"),
    }),
    # 以下为直接复用的 61850 通用 LN，风机里同样常见
    "MMXU": ("电气测量", "并网点电压电流功率（61850 复用）", {
        "TotW": ("MV", "kW", "三相总有功"),
        "Hz": ("MV", "Hz", "电网频率"),
        "PPV": ("DEL", "V", "线电压"),
        "A": ("WYE", "A", "三相电流"),
    }),
    "LLN0": ("逻辑设备零", "LD 的公共 LN，挂数据集/报告控制块", {}),
    "LPHD": ("物理设备", "IED 本体信息（61850 复用）", {
        "PhyHealth": ("ENS", "", "设备健康状态"),
    }),
}

# 质量 validity 两位编码（61850-7-3）
QUALITY_CODES = {"good": 0, "invalid": 1, "reserved": 2, "questionable": 3}


def quality_code(quality: str) -> int:
    if quality not in QUALITY_CODES:
        raise ValueError(f"未知质量 {quality!r}，应为 {sorted(QUALITY_CODES)}")
    return QUALITY_CODES[quality]


@dataclass
class DataValue:
    """一个 DO 的当前值：值 + 质量 + 时标（秒，UTC epoch）。"""
    value: object
    quality: str = "good"
    timestamp: float = 0.0

    def to_dict(self) -> dict:
        return {"value": self.value, "quality": self.quality,
                "t": self.timestamp}


@dataclass
class LogicalNode:
    """LN 实例，如 WROT1：类 WROT + 实例号 1。"""
    ln_class: str
    inst: int = 1
    values: dict = field(default_factory=dict)  # DO 名 -> DataValue

    def __post_init__(self):
        if self.ln_class not in LOGICAL_NODES:
            raise ValueError(f"未知逻辑节点类 {self.ln_class!r}")
        if self.ln_class == "LLN0":
            self.inst = 0

    @property
    def name(self) -> str:
        if self.ln_class == "LLN0":
            return "LLN0"
        return f"{self.ln_class}{self.inst}"

    def set(self, do_name: str, value, quality="good", timestamp=0.0):
        dos = LOGICAL_NODES[self.ln_class][2]
        if do_name not in dos:
            raise ValueError(f"{self.ln_class} 没有数据对象 {do_name!r}，"
                             f"可选 {sorted(dos)}")
        quality_code(quality)  # 校验
        self.values[do_name] = DataValue(value, quality, timestamp)

    def get(self, do_name: str) -> DataValue:
        if do_name not in self.values:
            raise KeyError(f"{self.name}.{do_name} 尚未赋值")
        return self.values[do_name]


def parse_reference(ref: str):
    """解析对象引用 'WT01CTRL/WROT1.RotSpd' -> (LD, LN类, 实例号, DO)。
    DO 可省略（引用到 LN 本身），返回 DO=None。"""
    if "/" not in ref:
        raise ValueError("引用应含 '/'，如 WT01CTRL/WROT1.RotSpd")
    ld, rest = ref.split("/", 1)
    parts = rest.split(".")
    ln_name = parts[0]
    do_name = parts[1] if len(parts) > 1 else None
    if ln_name == "LLN0":  # 特例：类名自带 0，无实例号
        return ld, "LLN0", 0, do_name
    # LN 名 = 4 字母类名 + 实例号，如 WROT1、MMXU2
    ln_class, inst_str = ln_name[:4], ln_name[4:]
    if ln_class not in LOGICAL_NODES or not inst_str.isdigit():
        raise ValueError(f"无法解析逻辑节点名 {ln_name!r}")
    return ld, ln_class, int(inst_str), do_name


class WindTurbineIED:
    """一台风机 = 一个 IED，含若干 LD，每个 LD 含若干 LN 实例。"""

    def __init__(self, name: str):
        self.name = name
        self.logical_devices = {}  # LD 名 -> {LN 名: LogicalNode}

    def add_ld(self, ld_name: str):
        self.logical_devices.setdefault(ld_name, {})
        return self

    def add_ln(self, ld_name: str, ln_class: str, inst: int = 1) -> LogicalNode:
        self.add_ld(ld_name)
        ln = LogicalNode(ln_class, inst)
        self.logical_devices[ld_name][ln.name] = ln
        return ln

    def _ln(self, ld: str, ln_class: str, inst: int) -> LogicalNode:
        name = "LLN0" if ln_class == "LLN0" else f"{ln_class}{inst}"
        try:
            return self.logical_devices[ld][name]
        except KeyError:
            raise KeyError(f"IED {self.name} 里没有 {ld}/{name}")

    def set_value(self, ref: str, value, quality="good", timestamp=0.0):
        ld, ln_class, inst, do_name = parse_reference(ref)
        if do_name is None:
            raise ValueError("set_value 的引用须指到 DO，如 .../WROT1.RotSpd")
        self._ln(ld, ln_class, inst).set(do_name, value, quality, timestamp)

    def get_value(self, ref: str) -> DataValue:
        ld, ln_class, inst, do_name = parse_reference(ref)
        return self._ln(ld, ln_class, inst).get(do_name)

    def references(self):
        """列出所有已赋值的 DO 引用（排序，确定性输出）。"""
        refs = []
        for ld in sorted(self.logical_devices):
            for ln_name in sorted(self.logical_devices[ld]):
                ln = self.logical_devices[ld][ln_name]
                for do_name in sorted(ln.values):
                    refs.append(f"{ld}/{ln_name}.{do_name}")
        return refs

    def to_dict(self) -> dict:
        """整个 IED 模型序列化为 dict（只含已赋值的 DO）。"""
        out = {"ied": self.name, "logicalDevices": {}}
        for ld in sorted(self.logical_devices):
            lns = {}
            for ln_name in sorted(self.logical_devices[ld]):
                ln = self.logical_devices[ld][ln_name]
                lns[ln_name] = {do: ln.values[do].to_dict()
                                for do in sorted(ln.values)}
            out["logicalDevices"][ld] = lns
        return out

    def to_json(self) -> bytes:
        return json.dumps(self.to_dict(), ensure_ascii=False,
                          sort_keys=True, separators=(",", ":")).encode()


def build_report(ied: WindTurbineIED, dataset_refs, rpt_id: str,
                 seq_num: int, reason: str = "integrity") -> dict:
    """生成一份报告（对应 61850 的 Report / 报告控制块触发）。

    reason 触发原因：data-change（变位）、quality-change（质量变）、
    integrity（周期完整性上报）、general-interrogation（总召唤）。
    数据集 dataset_refs 决定报告里带哪些 DO，顺序即报告顺序。
    """
    entries = []
    for ref in dataset_refs:
        ld, ln_class, inst, do_name = parse_reference(ref)
        dv = ied.get_value(ref)
        _cdc, unit, _desc = LOGICAL_NODES[ln_class][2][do_name]
        entries.append({"ref": ref, "value": dv.value, "unit": unit,
                        "quality": dv.quality, "t": dv.timestamp})
    return {"rptId": rpt_id, "ied": ied.name, "seqNum": seq_num,
            "reason": reason, "entries": entries}


def serialize_report(report: dict) -> bytes:
    """报告 -> 确定性 JSON 字节（键排序、无空格），便于黄金帧断言。
    真实映射里这一步是 MMS 的 InformationReport（ASN.1/BER）。"""
    return json.dumps(report, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode()


def parse_report(raw: bytes) -> dict:
    report = json.loads(raw.decode())
    for key in ("rptId", "ied", "seqNum", "reason", "entries"):
        if key not in report:
            raise ValueError(f"报告缺少字段 {key}")
    return report
