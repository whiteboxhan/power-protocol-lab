"""IEEE C37.118 黄金帧测试：完整帧字节手工算好后写死断言。

数据帧手算：AA 01 同步（数据帧型 0、版本 1），FRAMESIZE 0x001A=26
（头 14 + STAT2 + 相量4 + FREQ2 + DFREQ2 + CRC2），IDCODE 0001，
SOC 0x6553F100=1700000000，FRACSEC 00 07A120（0.5s×1e6=500000），
STAT 0000，相量 0064 0000（100+0j，因子 100000 时原始值=工程值），
FREQ 0014（+20 mHz 偏差 -> 50.02 Hz），DFREQ 000A（0.10 Hz/s），
CRC 310E。CRC 算法本身用标准校验串 "123456789" -> 0x29B1 验证。
"""
import cmath
import unittest

from c37118.frames import (CMD_SEND_CFG2, CMD_TURN_ON, ConfigFrame,
                           PhasorChannel, PmuConfig, PmuData,
                           build_command_frame, build_config_frame,
                           build_data_frame, crc_ccitt, frame_type_of,
                           pack_fracsec, parse_command_frame,
                           parse_config_frame, parse_data_frame,
                           unpack_fracsec)
from c37118.simulator import PmuSimulator, default_config

SOC = 1700000000


def minimal_cfg(**pmu_kwargs):
    pmu = PmuConfig("PMU01", 1, phasors=[PhasorChannel("VA")],
                    **pmu_kwargs)
    return ConfigFrame(pmus=[pmu], idcode=1)


class TestGoldenFrames(unittest.TestCase):
    def test_crc_check_value(self):
        self.assertEqual(crc_ccitt(b"123456789"), 0x29B1)

    def test_data_frame_fixed_rect(self):
        cfg = minimal_cfg()
        frame = build_data_frame(
            cfg, [PmuData(phasors=[100 + 0j], freq_hz=50.02,
                          rocof_hz_per_s=0.10)], SOC, fraction=0.5)
        self.assertEqual(frame, bytes.fromhex(
            "AA 01 00 1A 00 01 65 53 F1 00 00 07 A1 20 "
            "00 00 00 64 00 00 00 14 00 0A 31 0E"))
        soc, fraction, tq, data = parse_data_frame(frame, cfg)
        self.assertEqual((soc, fraction, tq), (SOC, 0.5, 0))
        self.assertEqual(data[0].phasors, [100 + 0j])
        self.assertEqual(data[0].freq_hz, 50.02)
        self.assertEqual(data[0].rocof_hz_per_s, 0.10)

    def test_data_frame_fixed_polar(self):
        # 极坐标定点：幅值 100 -> 0064，相角 0.5 rad×10000=5000=0x1388
        cfg = minimal_cfg(phasor_polar=True)
        frame = build_data_frame(
            cfg, [PmuData(phasors=[cmath.rect(100, 0.5)], freq_hz=50.0)],
            SOC)
        self.assertEqual(frame, bytes.fromhex(
            "AA 01 00 1A 00 01 65 53 F1 00 00 00 00 00 "
            "00 00 00 64 13 88 00 00 00 00 5C 78"))
        phasor = parse_data_frame(frame, cfg)[3][0].phasors[0]
        self.assertAlmostEqual(abs(phasor), 100.0)
        self.assertAlmostEqual(cmath.phase(phasor), 0.5)

    def test_data_frame_float(self):
        # 浮点：60.0=42700000，80.0=42A00000，50.0=42480000，
        # -0.5=BF000000，FRAMESIZE 0x22=34
        cfg = minimal_cfg(phasor_float=True, freq_float=True)
        frame = build_data_frame(
            cfg, [PmuData(phasors=[60 + 80j], freq_hz=50.0,
                          rocof_hz_per_s=-0.5)], SOC)
        self.assertEqual(frame, bytes.fromhex(
            "AA 01 00 22 00 01 65 53 F1 00 00 00 00 00 00 00 "
            "42 70 00 00 42 A0 00 00 42 48 00 00 BF 00 00 00 2C DD"))
        data = parse_data_frame(frame, cfg)[3][0]
        self.assertEqual(data.phasors, [60 + 80j])
        self.assertEqual((data.freq_hz, data.rocof_hz_per_s), (50.0, -0.5))

    def test_command_frames(self):
        self.assertEqual(
            build_command_frame(1, CMD_TURN_ON, SOC),
            bytes.fromhex("AA 41 00 12 00 01 65 53 F1 00 "
                          "00 00 00 00 00 02 37 55"))
        frame = build_command_frame(7, CMD_SEND_CFG2, SOC, fraction=0.25)
        self.assertEqual(frame, bytes.fromhex(
            "AA 41 00 12 00 07 65 53 F1 00 00 03 D0 90 00 05 88 AE"))
        self.assertEqual(parse_command_frame(frame), (7, SOC, CMD_SEND_CFG2))

    def test_fracsec(self):
        self.assertEqual(pack_fracsec(0.5), bytes.fromhex("00 07 A1 20"))
        # 闰秒待发生标志 0x20 | 时间质量 7 = 0x27；0.25s -> 250000=03D090
        self.assertEqual(pack_fracsec(0.25, time_quality=7,
                                      leap_pending=True),
                         bytes.fromhex("27 03 D0 90"))
        self.assertEqual(unpack_fracsec(bytes.fromhex("27 03 D0 90")),
                         (0.25, 7))


class TestConfigFrame(unittest.TestCase):
    def test_config_roundtrip(self):
        cfg = default_config()  # 1 相量 + 1 模拟量 + 1 数字量
        frame = build_config_frame(cfg, SOC)
        # 手算长度：头14 + (TIME_BASE4+NUM2) + PMU段[STN16+ID2+FMT2
        # +计数6 + 通道名18×16 + PHUNIT/ANUNIT/DIGUNIT各4 + FNOM2
        # +CFGCNT2] + DATA_RATE2 + CRC2 = 354 = 0x0162
        self.assertEqual(frame[:4], bytes.fromhex("AA 31 01 62"))
        self.assertEqual(len(frame), 354)
        parsed = parse_config_frame(frame)
        self.assertEqual(parsed.time_base, 1_000_000)
        self.assertEqual(parsed.data_rate, 50)
        pmu = parsed.pmus[0]
        self.assertEqual((pmu.station, pmu.idcode, pmu.fnom_hz),
                         ("PMU01", 1, 50))
        self.assertEqual([c.name for c in pmu.phasors], ["VA"])
        self.assertEqual(pmu.phasors[0].conversion_factor, 100000)
        self.assertEqual(pmu.analog_names, ["P"])
        self.assertEqual(pmu.digital_count, 1)

    def test_cfg1_sync(self):
        cfg = default_config()
        cfg.frame_type = 0x2
        frame = build_config_frame(cfg, SOC)
        self.assertEqual(frame[:2], bytes.fromhex("AA 21"))
        self.assertEqual(frame_type_of(frame), 0x2)

    def test_crc_error(self):
        frame = bytearray(build_command_frame(1, CMD_TURN_ON, SOC))
        frame[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            parse_command_frame(bytes(frame))

    def test_wrong_config_rejected(self):
        # 数据帧按另一份配置解析，长度对不上应报错而不是错位读数
        frame = build_data_frame(
            minimal_cfg(),
            [PmuData(phasors=[100 + 0j], freq_hz=50.0)], SOC)
        with self.assertRaises(ValueError):
            parse_data_frame(frame, default_config())


class TestSimulator(unittest.TestCase):
    def test_stream(self):
        sim = PmuSimulator()  # 50 帧/秒，50.02 Hz
        frames = sim.stream(1700000000.0, 3)
        self.assertEqual(len(frames), 3)
        parsed = [parse_data_frame(f, sim.cfg) for f in frames]
        self.assertEqual([p[1] for p in parsed], [0.0, 0.02, 0.04])
        for _soc, _frac, _tq, data in parsed:
            self.assertAlmostEqual(abs(data[0].phasors[0]), 100.0,
                                   delta=1.0)  # 定点量化误差内
            self.assertEqual(data[0].freq_hz, 50.02)
            self.assertEqual(data[0].analogs, [850])
            self.assertEqual(data[0].digitals, [1])

    def test_angle_drift(self):
        # 频率偏 +0.02 Hz，25 秒后相角漂移 2π×0.02×25 = π
        sim = PmuSimulator()
        frame = sim.frame_at(1700000025.0)
        phasor = parse_data_frame(frame, sim.cfg)[3][0].phasors[0]
        self.assertAlmostEqual(phasor.real, -100.0, delta=1.0)
        self.assertAlmostEqual(phasor.imag, 0.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
