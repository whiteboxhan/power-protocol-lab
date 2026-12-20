"""模拟一块三相电能表：内存数据字典 + 请求处理，本地函数演示问答。

真实场景里这块表挂在 RS485 总线上（2400bps 偶校验居多），
集中器按地址轮询。这里不开端口，直接用函数喂帧、收应答帧，
看清每个字节。运行：python3 -m dlt645.simulator
"""
from .frames import (DATA_IDENTIFIERS, CTRL_READ_ADDRESS, CTRL_READ_DATA,
                     bcd_encode, build_error_response, build_frame,
                     build_read_request, build_read_response, decode_di,
                     encode_address, parse_frame, parse_read_response)

# ERR 错误信息字常用位：bit1 无请求数据
ERR_NO_DATA = 0x02


class MeterSimulator:
    """一块表：地址 + {DI: 原始数值(未除小数位)} 数据字典。"""

    def __init__(self, address="123456789012"):
        self.address = address
        self.data = {
            0x00010000: 123456,    # 正向有功总电能 1234.56 kWh
            0x00010200: 45678,     # 峰电能 456.78 kWh
            0x00010400: 32100,     # 谷电能 321.00 kWh
            0x00020000: 0,         # 反向有功总电能
            0x02010100: 2205,      # A相电压 220.5 V
            0x02020100: 10250,     # A相电流 10.250 A
            0x02030000: 67500,     # 瞬时总有功功率 6.7500 kW
            0x02060000: 950,       # 总功率因数 0.950
            0x02800001: 5002,      # 电网频率 50.02 Hz
        }

    def handle(self, request: bytes):
        """处理一帧请求，返回应答帧；地址不对/广播帧返回 None。"""
        frame = parse_frame(request)
        if frame.control == CTRL_READ_ADDRESS:
            # 应答 0x93，数据域为表地址（6 字节 BCD 低在前）
            return build_frame(self.address, 0x93, encode_address(self.address))
        if frame.address != self.address:
            return None  # 不是问我的，RS485 总线上保持沉默
        if frame.control == CTRL_READ_DATA:
            di = decode_di(frame.data)
            if di not in self.data:
                return build_error_response(self.address, ERR_NO_DATA)
            size = DATA_IDENTIFIERS[di][1]
            return build_read_response(self.address, di,
                                       bcd_encode(self.data[di], size))
        return build_error_response(self.address, ERR_NO_DATA)


def demo():
    meter = MeterSimulator()
    print(f"模拟电表 {meter.address}，演示一组主从问答：\n")
    for di in (0x00010000, 0x02010100, 0x02030000, 0x02800001):
        request = build_read_request(meter.address, di)
        response = meter.handle(b"\xfe\xfe" + request)  # 带 FE 前导
        print("请求:", request.hex(" ").upper())
        print("应答:", response.hex(" ").upper())
        _addr, _di, value, unit = parse_read_response(response)
        print(f"  -> {DATA_IDENTIFIERS[di][0]} = {value} {unit}\n")


if __name__ == "__main__":
    demo()
