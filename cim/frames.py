"""CIM (IEC 61970/61968) 对象模型、CIM XML (RDF/XML) 序列化与拓扑遍历。

CIM 不是线缆规约，而是一套电网信息模型：用统一的类层次描述
发电机、线路、断路器、负荷及其连接关系，系统间靠 CIM XML 文件
（RDF/XML 语法）交换模型。核心类层次（节选）：

    IdentifiedObject            一切对象有 mRID + name
    └ PowerSystemResource
      └ Equipment
        ├ GeneratingUnit        发电机组（无端子，经同步机并网）
        └ ConductingEquipment   导电设备（有端子 Terminal）
          ├ Breaker / BusbarSection / EnergyConsumer
          ├ ACLineSegment
          └ SynchronousMachine  同步机（关联 GeneratingUnit）

连接关系不靠设备互相引用，而靠 Terminal + ConnectivityNode：
设备端子挂到连接节点上，挂同一节点的端子即电气相连。
拓扑遍历就是在「设备—端子—节点—端子—设备」图上走。

CIM XML 形如：
    <cim:Breaker rdf:ID="_BRK1">
      <cim:IdentifiedObject.name>BRK1</cim:IdentifiedObject.name>
      <cim:Breaker.normalOpen>false</cim:Breaker.normalOpen>
    </cim:Breaker>
    <cim:Terminal rdf:ID="_T1">
      <cim:Terminal.ConductingEquipment rdf:resource="#_BRK1"/>
      <cim:Terminal.ConnectivityNode rdf:resource="#_CN1"/>
    </cim:Terminal>
引用用 rdf:resource="#_mRID"，标量是子元素文本。
"""
import xml.etree.ElementTree as ET
from dataclasses import dataclass, fields

CIM_NS = "http://iec.ch/TC57/2013/CIM-schema-cim16#"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
ET.register_namespace("cim", CIM_NS)
ET.register_namespace("rdf", RDF_NS)


@dataclass
class IdentifiedObject:
    mrid: str
    name: str = ""
    description: str = ""


@dataclass
class PowerSystemResource(IdentifiedObject):
    pass


@dataclass
class Equipment(PowerSystemResource):
    equipment_container_id: str = None  # 所属变电站/电压等级（引用）


@dataclass
class GeneratingUnit(Equipment):
    max_operating_p: float = None  # 最大出力 MW
    min_operating_p: float = None


@dataclass
class ConductingEquipment(Equipment):
    base_voltage_id: str = None  # 引用 BaseVoltage


@dataclass
class Breaker(ConductingEquipment):
    normal_open: bool = False  # 正常运行方式下是否断开
    open: bool = False         # 当前状态：True=分闸


@dataclass
class BusbarSection(ConductingEquipment):
    pass  # 母线段


@dataclass
class ACLineSegment(ConductingEquipment):
    r: float = None      # 正序电阻 Ω
    x: float = None      # 正序电抗 Ω
    bch: float = None    # 正序电纳 S
    length: float = None  # km


@dataclass
class EnergyConsumer(ConductingEquipment):
    p: float = None  # 有功负荷 MW（负荷为正）
    q: float = None  # 无功 Mvar


@dataclass
class SynchronousMachine(ConductingEquipment):
    rated_s: float = None          # 额定容量 MVA
    generating_unit_id: str = None  # 引用 GeneratingUnit


@dataclass
class BaseVoltage(IdentifiedObject):
    nominal_voltage: float = None  # kV


@dataclass
class Substation(Equipment):
    pass


@dataclass
class VoltageLevel(Equipment):
    base_voltage_id: str = None


@dataclass
class ConnectivityNode(IdentifiedObject):
    pass  # 连接节点：端子挂靠点，同一节点即同一电气点


@dataclass
class Terminal(IdentifiedObject):
    conducting_equipment_id: str = None  # 引用 ConductingEquipment
    connectivity_node_id: str = None     # 引用 ConnectivityNode
    sequence_number: int = 1             # 端子序号（线路两端 1/2）


CLASSES = {cls.__name__: cls for cls in (
    IdentifiedObject, PowerSystemResource, Equipment, GeneratingUnit,
    ConductingEquipment, Breaker, BusbarSection, ACLineSegment,
    EnergyConsumer, SynchronousMachine, BaseVoltage, Substation,
    VoltageLevel, ConnectivityNode, Terminal)}

# 引用字段：字段名以 _id 结尾，CIM 属性名为去掉 _id 后首字母大写的驼峰
def _cim_prop_name(cls, field_name: str) -> str:
    """字段 -> CIM 属性全名，如 (Breaker, normal_open) -> Breaker.normalOpen；
    属性归属类取定义该字段的最上层类，如 name -> IdentifiedObject.name。"""
    owner = cls
    for klass in reversed(cls.__mro__):
        if field_name in getattr(klass, "__dataclass_fields__", {}):
            owner = klass
            break
    if field_name.endswith("_id"):
        base = field_name[:-3]
        prop = "".join(part.capitalize() for part in base.split("_"))
    else:
        parts = field_name.split("_")
        prop = parts[0] + "".join(p.capitalize() for p in parts[1:])
    return f"{owner.__name__}.{prop}"


def _format_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, float) else str(value)


def _parse_scalar(text: str, type_name: str):
    if type_name == "bool":
        return text.strip().lower() == "true"
    if type_name == "int":
        return int(text)
    if type_name == "float":
        return float(text)
    return text


class CimModel:
    """一个 CIM 模型：一组按 mRID 索引的对象 + 校验/拓扑/序列化。"""

    def __init__(self):
        self.objects = {}  # mrid -> IdentifiedObject

    def add(self, obj: IdentifiedObject) -> IdentifiedObject:
        if obj.mrid in self.objects:
            raise ValueError(f"mRID 重复: {obj.mrid}")
        self.objects[obj.mrid] = obj
        return obj

    def get(self, mrid: str):
        return self.objects.get(mrid)

    def by_class(self, cls) -> list:
        return [o for o in self.objects.values() if isinstance(o, cls)]

    def terminals_of(self, equipment_id: str) -> list:
        """某导电设备的全部端子，按序号排序（反向关联现算，不存）。"""
        terms = [t for t in self.by_class(Terminal)
                 if t.conducting_equipment_id == equipment_id]
        return sorted(terms, key=lambda t: t.sequence_number)

    def validate(self) -> list:
        """引用完整性检查，返回问题清单（空=通过）。"""
        problems = []
        for obj in self.objects.values():
            for f in fields(obj):
                if not f.name.endswith("_id"):
                    continue
                ref = getattr(obj, f.name)
                if ref is not None and ref not in self.objects:
                    problems.append(
                        f"{obj.mrid}.{f.name} 引用不存在的对象 {ref}")
            if isinstance(obj, Terminal):
                if not obj.conducting_equipment_id:
                    problems.append(f"端子 {obj.mrid} 未关联导电设备")
                if not obj.connectivity_node_id:
                    problems.append(f"端子 {obj.mrid} 未关联连接节点")
            if isinstance(obj, ACLineSegment) and \
                    len(self.terminals_of(obj.mrid)) != 2:
                problems.append(f"线路 {obj.mrid} 应有 2 个端子，"
                                f"实际 {len(self.terminals_of(obj.mrid))}")
        return problems

    # ---------- 拓扑遍历 ----------
    def neighbors(self, equipment_id: str,
                  respect_switch_state: bool = True) -> list:
        """经连接节点相邻的导电设备 mRID 列表。

        respect_switch_state=True 时，分闸的断路器不导通：
        遍历不会穿过它（它本身也不会作为邻居出现）。
        """
        self_obj = self.objects.get(equipment_id)
        if respect_switch_state and isinstance(self_obj, Breaker) \
                and self_obj.open:
            return []  # 分闸断路器自身也不导通
        result = []
        for term in self.terminals_of(equipment_id):
            for other in self.by_class(Terminal):
                if other.connectivity_node_id != term.connectivity_node_id:
                    continue
                other_id = other.conducting_equipment_id
                if other_id in (None, equipment_id) or other_id in result:
                    continue
                other_obj = self.objects.get(other_id)
                if respect_switch_state and isinstance(other_obj, Breaker) \
                        and other_obj.open:
                    continue
                result.append(other_id)
        return result

    def reachable(self, start_id: str,
                  respect_switch_state: bool = True) -> set:
        """从某设备出发电气可达的全部设备（含自身），BFS。"""
        seen = {start_id}
        queue = [start_id]
        while queue:
            current = queue.pop(0)
            for nxt in self.neighbors(current, respect_switch_state):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return seen

    def find_path(self, start_id: str, goal_id: str,
                  respect_switch_state: bool = True):
        """两设备间的电气路径（mRID 列表），不通返回 None。"""
        parent = {start_id: None}
        queue = [start_id]
        while queue:
            current = queue.pop(0)
            if current == goal_id:
                path = []
                while current is not None:
                    path.append(current)
                    current = parent[current]
                return list(reversed(path))
            for nxt in self.neighbors(current, respect_switch_state):
                if nxt not in parent:
                    parent[nxt] = current
                    queue.append(nxt)
        return None

    def connected_components(self, respect_switch_state: bool = True) -> list:
        """导电设备的连通分量（每个分量是一个电气岛）。"""
        remaining = {o.mrid for o in self.by_class(ConductingEquipment)}
        components = []
        while remaining:
            start = next(iter(remaining))
            island = self.reachable(start, respect_switch_state) & remaining
            components.append(island)
            remaining -= island
        return components

    # ---------- CIM XML 序列化 ----------
    def to_xml(self) -> str:
        root = ET.Element(f"{{{RDF_NS}}}RDF")
        for obj in self.objects.values():
            elem = ET.SubElement(root, f"{{{CIM_NS}}}{type(obj).__name__}")
            elem.set(f"{{{RDF_NS}}}ID", f"_{obj.mrid}")
            for f in fields(obj):
                if f.name == "mrid":
                    continue  # mRID 只出现在 rdf:ID 里
                value = getattr(obj, f.name)
                if value is None or value == "":
                    continue
                prop = _cim_prop_name(type(obj), f.name)
                child = ET.SubElement(elem, f"{{{CIM_NS}}}{prop}")
                if f.name.endswith("_id"):
                    child.set(f"{{{RDF_NS}}}resource", f"#_{value}")
                else:
                    child.text = _format_scalar(value)
        ET.indent(root, space="  ")
        return ('<?xml version="1.0" encoding="UTF-8"?>\n'
                + ET.tostring(root, encoding="unicode") + "\n")

    @classmethod
    def from_xml(cls, text: str) -> "CimModel":
        """解析 CIM XML 回模型。未知类/未知属性抛 ValueError（严格模式）。"""
        root = ET.fromstring(text)
        model = cls()
        for elem in root:
            class_name = elem.tag.removeprefix(f"{{{CIM_NS}}}")
            obj_cls = CLASSES.get(class_name)
            if obj_cls is None:
                raise ValueError(f"未知 CIM 类: {class_name}")
            mrid = elem.get(f"{{{RDF_NS}}}ID", "").lstrip("_")
            # 属性全名 -> 字段，预先建映射
            prop_to_field = {_cim_prop_name(obj_cls, f.name): f
                             for f in fields(obj_cls) if f.name != "mrid"}
            kwargs = {"mrid": mrid}
            for child in elem:
                prop = child.tag.removeprefix(f"{{{CIM_NS}}}")
                f = prop_to_field.get(prop)
                if f is None:
                    raise ValueError(f"{class_name} 无属性 {prop}")
                resource = child.get(f"{{{RDF_NS}}}resource")
                if resource is not None:
                    kwargs[f.name] = resource.lstrip("#_")
                else:
                    kwargs[f.name] = _parse_scalar(child.text or "",
                                                   f.type if isinstance(
                                                       f.type, str) else
                                                   f.type.__name__)
            model.add(obj_cls(**kwargs))
        return model
