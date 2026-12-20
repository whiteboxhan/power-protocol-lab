"""IEC 61400-25 模型与报告黄金示例测试。

黄金报告手工核对：两条目按数据集顺序，键排序、无空格的确定性
JSON；风速 8.0 m/s、转速 8.0 rpm、时标 1700000000.0、质量 good。
功率曲线手算：6 m/s 时 (6^3-3^3)/(12^3-3^3)=189/1701=1/9，
出力 = 3000/9 = 333.33 kW。
"""
import unittest

from iec61400.frames import (DATA_CLASSES, LOGICAL_NODES, WindTurbineIED,
                             build_report, parse_reference, parse_report,
                             quality_code, serialize_report)
from iec61400.simulator import WindTurbineSimulator, power_curve_kw

GOLDEN_REPORT = (
    b'{"entries":['
    b'{"quality":"good","ref":"WT01CTRL/WMET1.WindSpd",'
    b'"t":1700000000.0,"unit":"m/s","value":8.0},'
    b'{"quality":"good","ref":"WT01CTRL/WROT1.RotSpd",'
    b'"t":1700000000.0,"unit":"rpm","value":8.0}],'
    b'"ied":"WT01","reason":"integrity","rptId":"WT01Rpt01","seqNum":1}')


def small_ied():
    ied = WindTurbineIED("WT01")
    ied.add_ln("WT01CTRL", "WMET")
    ied.add_ln("WT01CTRL", "WROT")
    ied.set_value("WT01CTRL/WMET1.WindSpd", 8.0, timestamp=1700000000.0)
    ied.set_value("WT01CTRL/WROT1.RotSpd", 8.0, timestamp=1700000000.0)
    return ied


class TestModel(unittest.TestCase):
    def test_required_logical_nodes(self):
        for code in ("WROT", "WGEN", "WTRM", "WYAW", "WNAC", "WMET"):
            self.assertIn(code, LOGICAL_NODES)
            self.assertTrue(LOGICAL_NODES[code][2])  # 有 DO 定义

    def test_data_classes_of_dos(self):
        # 每个 DO 的 CDC 都应在通用数据类表里
        for _code, (_name, _desc, dos) in LOGICAL_NODES.items():
            for _do, (cdc, _unit, _d) in dos.items():
                self.assertIn(cdc, DATA_CLASSES)

    def test_parse_reference(self):
        self.assertEqual(parse_reference("WT01CTRL/WROT1.RotSpd"),
                         ("WT01CTRL", "WROT", 1, "RotSpd"))
        self.assertEqual(parse_reference("WT01CTRL/LLN0"),
                         ("WT01CTRL", "LLN0", 0, None))
        with self.assertRaises(ValueError):
            parse_reference("WROT1.RotSpd")
        with self.assertRaises(ValueError):
            parse_reference("WT01CTRL/XXXX1.Foo")

    def test_set_get_and_errors(self):
        ied = small_ied()
        dv = ied.get_value("WT01CTRL/WMET1.WindSpd")
        self.assertEqual((dv.value, dv.quality), (8.0, "good"))
        with self.assertRaises(ValueError):   # WMET 没有这个 DO
            ied.set_value("WT01CTRL/WMET1.RotSpd", 1.0)
        with self.assertRaises(KeyError):     # LN 实例不存在
            ied.set_value("WT01CTRL/WGEN1.GenW", 1.0)
        with self.assertRaises(ValueError):   # 质量非法
            ied.set_value("WT01CTRL/WMET1.WindSpd", 1.0, quality="fine")

    def test_quality_codes(self):
        # 61850 validity 两位：good=00 invalid=01 reserved=10 questionable=11
        self.assertEqual([quality_code(q) for q in
                          ("good", "invalid", "reserved", "questionable")],
                         [0, 1, 2, 3])

    def test_references_sorted(self):
        self.assertEqual(small_ied().references(),
                         ["WT01CTRL/WMET1.WindSpd",
                          "WT01CTRL/WROT1.RotSpd"])


class TestReport(unittest.TestCase):
    def test_golden_report(self):
        report = build_report(
            small_ied(),
            ["WT01CTRL/WMET1.WindSpd", "WT01CTRL/WROT1.RotSpd"],
            rpt_id="WT01Rpt01", seq_num=1)
        self.assertEqual(serialize_report(report), GOLDEN_REPORT)

    def test_report_roundtrip(self):
        report = parse_report(GOLDEN_REPORT)
        self.assertEqual(report["seqNum"], 1)
        self.assertEqual(report["entries"][0]["unit"], "m/s")
        with self.assertRaises(ValueError):
            parse_report(b'{"rptId":"x"}')


class TestSimulator(unittest.TestCase):
    def test_power_curve(self):
        self.assertEqual(power_curve_kw(2.9), 0.0)      # 切入以下
        self.assertAlmostEqual(power_curve_kw(6.0), 3000 / 9)
        self.assertEqual(power_curve_kw(12.0), 3000.0)  # 额定
        self.assertEqual(power_curve_kw(20.0), 3000.0)  # 恒功率
        self.assertEqual(power_curve_kw(25.0), 0.0)     # 切出

    def test_step_report(self):
        sim = WindTurbineSimulator()
        report = sim.step(6.0, 275.0, timestamp=1700000000.0)
        values = {e["ref"]: e["value"] for e in report["entries"]}
        self.assertAlmostEqual(values["WT01CTRL/WTUR1.TotW"], 3000 / 9)
        self.assertEqual(values["WT01CTRL/WYAW1.YawErr"], 5.0)
        self.assertEqual(report["seqNum"], 1)

    def test_cut_out_quality(self):
        sim = WindTurbineSimulator()
        report = sim.step(30.0, 270.0, timestamp=1700000000.0)
        self.assertTrue(all(e["quality"] == "questionable"
                            for e in report["entries"]))

    def test_run_deterministic(self):
        self.assertEqual(WindTurbineSimulator().run(3),
                         WindTurbineSimulator().run(3))


if __name__ == "__main__":
    unittest.main()
