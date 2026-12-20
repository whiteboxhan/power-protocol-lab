"""模拟一台 PMU：按帧率输出同步相量数据帧。

同步相量的关键：相角以 UTC 秒整点为参考的额定频率旋转坐标系计量，
所以理想 50 Hz 时相角恒定；实际频率偏 Δf 时，相角以 2πΔf 的速率漂移。
这里模拟电压相量幅值 100（工程单位）、初相角 0、频率 50.02 Hz，
50 帧/秒输出，PDC 侧拿配置帧解析数据帧。
运行：python3 -m c37118.simulator
"""
import cmath
import math

from .frames import (ConfigFrame, PhasorChannel, PmuConfig, PmuData,
                     build_config_frame, build_data_frame, parse_data_frame)


def default_config() -> ConfigFrame:
    """单 PMU 配置：1 个电压相量 + 1 路模拟量 + 1 路数字量，定点直角。"""
    pmu = PmuConfig(
        station="PMU01", idcode=1,
        phasors=[PhasorChannel("VA", unit_type=0)],
        analog_names=["P"], digital_count=1, fnom_hz=50)
    return ConfigFrame(time_base=1_000_000, pmus=[pmu],
                       data_rate=50, idcode=1)


class PmuSimulator:
    def __init__(self, cfg=None, magnitude=100.0, freq_hz=50.02,
                 rocof_hz_per_s=0.0):
        self.cfg = cfg or default_config()
        self.magnitude = magnitude
        self.freq_hz = freq_hz
        self.rocof = rocof_hz_per_s

    def config_frame(self, soc: int) -> bytes:
        return build_config_frame(self.cfg, soc)

    def frame_at(self, t: float) -> bytes:
        """t 为 UTC epoch 秒（浮点），生成该时刻的数据帧。
        相角 = 2π*(f-fnom)*t（相对额定旋转参考系的漂移）。"""
        soc = int(math.floor(t))
        fraction = t - soc
        fnom = self.cfg.pmus[0].fnom_hz
        angle = 2 * math.pi * (self.freq_hz - fnom) * t
        phasor = cmath.rect(self.magnitude, angle)
        data = [PmuData(stat=0, phasors=[phasor], freq_hz=self.freq_hz,
                        rocof_hz_per_s=self.rocof, analogs=[850],
                        digitals=[0x0001])]
        return build_data_frame(self.cfg, data, soc, fraction)

    def stream(self, start_t: float, count: int):
        """按配置帧率连续生成 count 帧（帧率负数表示每帧间隔秒数）。"""
        rate = self.cfg.data_rate
        interval = 1.0 / rate if rate > 0 else float(-rate)
        return [self.frame_at(start_t + i * interval) for i in range(count)]


def demo():
    sim = PmuSimulator()
    start = 1700000000.0
    print("配置帧 CFG-2:", sim.config_frame(int(start)).hex(" ").upper())
    print("\n数据帧（50 帧/秒，频率 50.02 Hz，相角缓慢漂移）：")
    for frame in sim.stream(start, 3):
        soc, frac, tq, data = parse_data_frame(frame, sim.cfg)
        d = data[0]
        print(frame.hex(" ").upper())
        print(f"  SOC={soc} +{frac:.3f}s 时间质量={tq} "
              f"相量={d.phasors[0]:.2f} |V|={abs(d.phasors[0]):.1f} "
              f"f={d.freq_hz} Hz ROCOF={d.rocof_hz_per_s} Hz/s")


if __name__ == "__main__":
    demo()
