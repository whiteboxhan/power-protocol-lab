"""模拟一台风机 IED：风速进来，功率曲线算出力，各 LN 数据刷新，
再按数据集生成报告上报——对应 61400-25 的周期/变位报告。

功率曲线简化模型：切入风速 3 m/s、额定风速 12 m/s、切出 25 m/s，
额定功率 3000 kW；切入到额定之间按风速三次方插值
P = Prated * (v^3 - vci^3) / (vr^3 - vci^3)。
运行：python3 -m iec61400.simulator
"""
import math

from .frames import WindTurbineIED, build_report, serialize_report

CUT_IN, RATED_WIND, CUT_OUT, RATED_KW = 3.0, 12.0, 25.0, 3000.0
LD = "WT01CTRL"  # 逻辑设备名：风机01控制


def power_curve_kw(wind_speed: float) -> float:
    """功率曲线：低于切入/高于切出为 0，额定以上恒功率。"""
    if wind_speed < CUT_IN or wind_speed >= CUT_OUT:
        return 0.0
    if wind_speed >= RATED_WIND:
        return RATED_KW
    return RATED_KW * (wind_speed ** 3 - CUT_IN ** 3) / \
        (RATED_WIND ** 3 - CUT_IN ** 3)


class WindTurbineSimulator:
    """一台 3 MW 风机：建好常用 LN，step() 喂风速/风向刷新模型。"""

    DATASET = [f"{LD}/WMET1.WindSpd", f"{LD}/WMET1.WindDir",
               f"{LD}/WROT1.RotSpd", f"{LD}/WGEN1.GenW",
               f"{LD}/WTUR1.TotW", f"{LD}/WYAW1.YawErr",
               f"{LD}/WNAC1.NacTmp"]

    def __init__(self, name="WT01", nacelle_dir=270.0):
        self.ied = WindTurbineIED(name)
        for ln_class in ("LLN0", "LPHD", "WTUR", "WROT", "WTRM", "WGEN",
                         "WCNV", "WNAC", "WYAW", "WMET", "MMXU"):
            self.ied.add_ln(LD, ln_class)
        self.nacelle_dir = nacelle_dir
        self.seq_num = 0
        self.energy_kwh = 0.0

    def step(self, wind_speed: float, wind_dir: float, timestamp: float,
             dt_hours: float = 1.0 / 3600) -> dict:
        """推进一个周期，返回按数据集生成的报告 dict。"""
        power = power_curve_kw(wind_speed)
        # 转速随风速近似线性，额定转速 12 rpm，停机为 0
        rotor_rpm = 0.0 if power == 0 else min(12.0, wind_speed)
        yaw_err = (wind_dir - self.nacelle_dir + 180) % 360 - 180
        self.energy_kwh += power * dt_hours
        quality = "good" if wind_speed < CUT_OUT else "questionable"
        values = {
            "WMET1.WindSpd": wind_speed, "WMET1.WindDir": wind_dir,
            "WMET1.EnvTmp": 15.0,
            "WROT1.RotSpd": rotor_rpm,
            "WROT1.PtchAng": 0.0 if wind_speed <= RATED_WIND else
                              min(25.0, (wind_speed - RATED_WIND) * 2),
            "WGEN1.GenSpd": rotor_rpm * 100,  # 齿轮箱增速比约 100
            "WGEN1.GenW": power,
            "WTUR1.TotW": power, "WTUR1.TotWh": self.energy_kwh,
            "WTUR1.TurSt": "generating" if power > 0 else "standby",
            "WYAW1.YawErr": yaw_err,
            "WNAC1.NacDir": self.nacelle_dir,
            "WNAC1.NacTmp": 20.0 + power / RATED_KW * 25,  # 负载发热
            "MMXU1.TotW": power, "MMXU1.Hz": 50.0,
        }
        for suffix, value in values.items():
            self.ied.set_value(f"{LD}/{suffix}", value,
                               quality=quality, timestamp=timestamp)
        self.seq_num += 1
        return build_report(self.ied, self.DATASET, rpt_id="WT01Rpt01",
                            seq_num=self.seq_num, reason="integrity")

    def run(self, steps=5, start_time=1700000000.0):
        """确定性演示：风速按正弦在 5~11 m/s 变化，每步 1 秒。"""
        reports = []
        for i in range(steps):
            wind = 8.0 + 3.0 * math.sin(i)
            reports.append(self.step(round(wind, 2), 275.0,
                                     start_time + i))
        return reports


def demo():
    sim = WindTurbineSimulator()
    print("模拟风机 WT01（3 MW），数据集周期报告：\n")
    for report in sim.run(3):
        print(serialize_report(report).decode())
        for e in report["entries"]:
            print(f"  {e['ref']} = {e['value']} {e['unit']} "
                  f"[{e['quality']}]")
        print()


if __name__ == "__main__":
    demo()
