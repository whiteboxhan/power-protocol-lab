"""构造一个小型电网 CIM 模型，导出 CIM XML 并解析回读验证。

电网：发电机组 GEN1 经同步机 SM1、断路器 BRK1 接到母线 BUS1，
经 220kV 线路 LINE1 送到母线 BUS2，带负荷 LOAD1。

    GEN1—SM1 ── BRK1 ── BUS1 ── LINE1 ── BUS2 ── LOAD1
              (CN1)     (CN2)    (CN3)     (CN4)    (CN5)
    括号内为连接节点 ConnectivityNode，设备靠端子挂节点相连。

运行：python3 -m cim.simulator
"""
from .frames import (ACLineSegment, BaseVoltage, Breaker, BusbarSection,
                     CimModel, ConnectivityNode, EnergyConsumer,
                     GeneratingUnit, Substation, SynchronousMachine,
                     Terminal)


def _connect(model: CimModel, term_id: str, equipment_id: str,
             node_id: str, sequence: int = 1) -> None:
    model.add(Terminal(term_id, name=term_id,
                       conducting_equipment_id=equipment_id,
                       connectivity_node_id=node_id,
                       sequence_number=sequence))


def build_small_grid() -> CimModel:
    model = CimModel()
    model.add(BaseVoltage("BV220", name="220kV", nominal_voltage=220.0))
    model.add(Substation("SUB1", name="甲变电站"))
    model.add(Substation("SUB2", name="乙变电站"))

    # 发电侧：机组（无端子）+ 同步机（有端子，关联机组）
    model.add(GeneratingUnit("GEN1", name="1号机组", max_operating_p=300.0,
                             min_operating_p=120.0))
    model.add(SynchronousMachine("SM1", name="1号同步机", rated_s=353.0,
                                 generating_unit_id="GEN1",
                                 base_voltage_id="BV220"))
    model.add(Breaker("BRK1", name="出口断路器", normal_open=False,
                      open=False, base_voltage_id="BV220",
                      equipment_container_id="SUB1"))
    model.add(BusbarSection("BUS1", name="甲站220kV母线",
                            base_voltage_id="BV220",
                            equipment_container_id="SUB1"))
    # 线路：长 50km，r=0.05Ω/km、x=0.4Ω/km -> 总 r=2.5Ω、x=20Ω
    model.add(ACLineSegment("LINE1", name="甲乙线", r=2.5, x=20.0,
                            bch=0.0002, length=50.0,
                            base_voltage_id="BV220"))
    model.add(BusbarSection("BUS2", name="乙站220kV母线",
                            base_voltage_id="BV220",
                            equipment_container_id="SUB2"))
    model.add(EnergyConsumer("LOAD1", name="乙站负荷", p=180.0, q=60.0,
                             base_voltage_id="BV220",
                             equipment_container_id="SUB2"))

    for node in ("CN1", "CN2", "CN3", "CN4", "CN5"):
        model.add(ConnectivityNode(node, name=node))

    _connect(model, "T_SM1", "SM1", "CN1")
    _connect(model, "T_BRK1_1", "BRK1", "CN1", sequence=1)
    _connect(model, "T_BRK1_2", "BRK1", "CN2", sequence=2)
    _connect(model, "T_BUS1_1", "BUS1", "CN2", sequence=1)
    _connect(model, "T_BUS1_2", "BUS1", "CN3", sequence=2)
    _connect(model, "T_LINE1_1", "LINE1", "CN3", sequence=1)
    _connect(model, "T_LINE1_2", "LINE1", "CN4", sequence=2)
    _connect(model, "T_BUS2_1", "BUS2", "CN4", sequence=1)
    _connect(model, "T_BUS2_2", "BUS2", "CN5", sequence=2)
    _connect(model, "T_LOAD1", "LOAD1", "CN5")
    return model


def demo():
    model = build_small_grid()
    print(f"模型对象数: {len(model.objects)}，校验问题: {model.validate()}")

    path = model.find_path("SM1", "LOAD1")
    print("同步机到负荷的电气路径:", " -> ".join(path))
    print("连通分量（电气岛）数:", len(model.connected_components()))

    # 断路器分闸后解列：同步机、断路器本身、负荷侧共 3 个分量
    model.get("BRK1").open = True
    print("BRK1 分闸后路径:", model.find_path("SM1", "LOAD1"))
    print("BRK1 分闸后电气岛数:", len(model.connected_components()))
    model.get("BRK1").open = False

    xml = model.to_xml()
    print("\n--- CIM XML（节选前 24 行）---")
    print("\n".join(xml.splitlines()[:24]))

    restored = CimModel.from_xml(xml)
    print("\n--- 回读验证 ---")
    print(f"回读对象数: {len(restored.objects)}，"
          f"校验问题: {restored.validate()}")
    print("回读路径:", " -> ".join(restored.find_path("SM1", "LOAD1")))
    line = restored.get("LINE1")
    print(f"回读线路参数: r={line.r}Ω x={line.x}Ω length={line.length}km")
    load = restored.get("LOAD1")
    gen = restored.get("GEN1")
    print(f"负荷 {load.p}MW <= 机组最大出力 {gen.max_operating_p}MW: "
          f"{load.p <= gen.max_operating_p}")
    print("二次导出与首次导出一致:", restored.to_xml() == xml)


if __name__ == "__main__":
    demo()
