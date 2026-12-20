"""CIM 黄金 XML 与拓扑测试。

黄金 XML 按 CIM XML 规则手工写死：对象元素 cim:类名 + rdf:ID="_mRID"，
属性元素「定义类.属性名」，引用用 rdf:resource="#_mRID"，
布尔写 true/false，浮点 220.0 原样。
小型电网：SM1 -> BRK1 -> BUS1 -> LINE1 -> BUS2 -> LOAD1，
线路 50km、r=2.5Ω、x=20.0Ω，负荷 180MW，机组最大出力 300MW。
"""
import unittest

from cim.frames import (ACLineSegment, BaseVoltage, Breaker, CimModel,
                        ConductingEquipment, EnergyConsumer, GeneratingUnit,
                        IdentifiedObject, PowerSystemResource)
from cim.simulator import build_small_grid

GOLDEN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:cim="http://iec.ch/TC57/2013/CIM-schema-cim16#" xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <cim:BaseVoltage rdf:ID="_BV220">
    <cim:IdentifiedObject.name>220kV</cim:IdentifiedObject.name>
    <cim:BaseVoltage.nominalVoltage>220.0</cim:BaseVoltage.nominalVoltage>
  </cim:BaseVoltage>
  <cim:Breaker rdf:ID="_BRK1">
    <cim:IdentifiedObject.name>BRK1</cim:IdentifiedObject.name>
    <cim:ConductingEquipment.BaseVoltage rdf:resource="#_BV220" />
    <cim:Breaker.normalOpen>false</cim:Breaker.normalOpen>
    <cim:Breaker.open>true</cim:Breaker.open>
  </cim:Breaker>
</rdf:RDF>
"""


def small_model() -> CimModel:
    model = CimModel()
    model.add(BaseVoltage("BV220", name="220kV", nominal_voltage=220.0))
    model.add(Breaker("BRK1", name="BRK1", normal_open=False, open=True,
                      base_voltage_id="BV220"))
    return model


class TestGoldenXml(unittest.TestCase):
    def test_to_xml_golden(self):
        self.assertEqual(small_model().to_xml(), GOLDEN_XML)

    def test_from_xml_golden(self):
        model = CimModel.from_xml(GOLDEN_XML)
        breaker = model.get("BRK1")
        self.assertIsInstance(breaker, Breaker)
        self.assertEqual(breaker.name, "BRK1")
        self.assertEqual(breaker.base_voltage_id, "BV220")
        self.assertFalse(breaker.normal_open)
        self.assertTrue(breaker.open)
        self.assertEqual(model.get("BV220").nominal_voltage, 220.0)
        # 二次导出与黄金 XML 逐字一致
        self.assertEqual(model.to_xml(), GOLDEN_XML)

    def test_from_xml_unknown_class_rejected(self):
        bad = GOLDEN_XML.replace("cim:Breaker", "cim:NoSuchClass")
        with self.assertRaises(ValueError):
            CimModel.from_xml(bad)


class TestClassHierarchy(unittest.TestCase):
    def test_hierarchy(self):
        model = build_small_grid()
        self.assertIsInstance(model.get("BRK1"), ConductingEquipment)
        self.assertIsInstance(model.get("LINE1"), ACLineSegment)
        self.assertIsInstance(model.get("LOAD1"), EnergyConsumer)
        # GeneratingUnit 是设备但不是导电设备（无端子）
        gen = model.get("GEN1")
        self.assertIsInstance(gen, GeneratingUnit)
        self.assertIsInstance(gen, PowerSystemResource)
        self.assertNotIsInstance(gen, ConductingEquipment)
        self.assertIsInstance(gen, IdentifiedObject)
        self.assertEqual(model.terminals_of("GEN1"), [])
        self.assertEqual(len(model.terminals_of("LINE1")), 2)

    def test_duplicate_mrid_rejected(self):
        model = small_model()
        with self.assertRaises(ValueError):
            model.add(Breaker("BRK1", name="重复"))


class TestSmallGrid(unittest.TestCase):
    def setUp(self):
        self.model = build_small_grid()

    def test_validate_clean_and_counts(self):
        self.assertEqual(self.model.validate(), [])
        self.assertEqual(len(self.model.objects), 25)

    def test_path_generator_to_load(self):
        self.assertEqual(self.model.find_path("SM1", "LOAD1"),
                         ["SM1", "BRK1", "BUS1", "LINE1", "BUS2", "LOAD1"])
        self.assertEqual(sorted(self.model.neighbors("BUS1")),
                         ["BRK1", "LINE1"])

    def test_breaker_open_splits_grid(self):
        self.assertEqual(len(self.model.connected_components()), 1)
        self.model.get("BRK1").open = True
        self.assertIsNone(self.model.find_path("SM1", "LOAD1"))
        components = self.model.connected_components()
        self.assertEqual(len(components), 3)
        self.assertIn({"SM1"}, components)
        self.assertIn({"BUS1", "LINE1", "BUS2", "LOAD1"}, components)
        # 忽略开关状态时仍连通（连接模型本身没变）
        self.assertIsNotNone(self.model.find_path(
            "SM1", "LOAD1", respect_switch_state=False))

    def test_xml_roundtrip_full_grid(self):
        xml = self.model.to_xml()
        restored = CimModel.from_xml(xml)
        self.assertEqual(len(restored.objects), 25)
        self.assertEqual(restored.validate(), [])
        self.assertEqual(restored.to_xml(), xml)
        line = restored.get("LINE1")
        self.assertEqual((line.r, line.x, line.length), (2.5, 20.0, 50.0))
        self.assertEqual(restored.find_path("SM1", "LOAD1"),
                         ["SM1", "BRK1", "BUS1", "LINE1", "BUS2", "LOAD1"])
        # 负荷不超机组最大出力
        self.assertLessEqual(restored.get("LOAD1").p,
                             restored.get("GEN1").max_operating_p)

    def test_validate_catches_dangling_reference(self):
        model = small_model()
        model.get("BRK1").base_voltage_id = "BV_MISSING"
        problems = model.validate()
        self.assertEqual(len(problems), 1)
        self.assertIn("BV_MISSING", problems[0])


if __name__ == "__main__":
    unittest.main()
