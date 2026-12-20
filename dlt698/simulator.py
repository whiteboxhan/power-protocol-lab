"""模拟一块支持明文 GET Normal 的 DL/T 698.45 电表。"""
from __future__ import annotations

from .frames import (ADDRESS_BROADCAST, ADDRESS_WILDCARD,
                     CONTROL_SERVER_RESPONSE, OAD, bcd_address, build_frame,
                     build_get_response_apdu, parse_frame,
                     parse_get_request_apdu)


class MeterSimulator:
    """内存对象字典模拟器，不打开串口或网络端口。

    数值保留协议原始整数与换算关系：电能量换算 -2（123456 表示
    1234.56 kWh），电压换算 -1（2212 表示 221.2 V），电流换算
    -3（1250 表示 1.250 A）。
    """

    def __init__(self, address: str = "123456789012", client_address: int = 0):
        self.address = address
        self.server_address = bcd_address(address)
        self.client_address = client_address
        self.objects = {
            OAD(0x0010, 2, 0): ("array", [
                ("double-long-unsigned", 123456),  # 总
                ("double-long-unsigned", 80000),   # 费率 1
                ("double-long-unsigned", 43456),   # 费率 2
            ]),
            OAD(0x0020, 2, 0): ("array", [
                ("double-long-unsigned", 0),
                ("double-long-unsigned", 0),
            ]),
            OAD(0x2000, 2, 0): ("array", [
                ("long-unsigned", 2212),
                ("long-unsigned", 2208),
                ("long-unsigned", 2215),
            ]),
            OAD(0x2001, 2, 0): ("array", [
                ("double-long", 1250),
                ("double-long", 1180),
                ("double-long", 1210),
            ]),
            OAD(0x2004, 2, 0): ("array", [
                ("double-long", 276500),  # 总有功功率，换算 -4，kW
                ("double-long", 92000),
                ("double-long", 91000),
                ("double-long", 93500),
            ]),
            OAD(0x4001, 2, 0): ("octet-string", self.server_address),
        }

    def _lookup(self, oad: OAD):
        value = self.objects.get(oad)
        if value is not None:
            return value
        if oad.index:
            whole = self.objects.get(OAD(oad.oi, oad.attribute, 0))
            if whole and whole[0] in ("array", "structure"):
                items = whole[1]
                if 1 <= oad.index <= len(items):
                    return items[oad.index - 1]
        return None

    def handle(self, frame: bytes) -> bytes | None:
        """处理一帧 GET 请求；地址不匹配时按总线习惯保持沉默。"""
        request = parse_frame(frame)
        if (request.server_address != self.server_address
                and request.address_type not in (ADDRESS_WILDCARD, ADDRESS_BROADCAST)):
            return None
        piid, oad = parse_get_request_apdu(request.apdu)
        value = self._lookup(oad)
        # DAR 4 = 对象未定义。PIID-ACD 保留优先级与序号，ACD 置 0。
        response_piid = piid & 0xBF
        apdu = (build_get_response_apdu(oad, value=value, piid=response_piid)
                if value is not None else
                build_get_response_apdu(oad, dar=4, piid=response_piid))
        return build_frame(apdu, self.server_address, request.client_address,
                           CONTROL_SERVER_RESPONSE,
                           logical_address=request.logical_address)


def _hex(data: bytes) -> str:
    return " ".join(f"{byte:02X}" for byte in data)


if __name__ == "__main__":
    from .frames import build_get_request, parse_get_response

    meter = MeterSimulator()
    for oad in (OAD(0x0010, 2, 1), OAD(0x2000, 2, 1), OAD(0x2001, 2, 1)):
        request = build_get_request(meter.server_address, oad)
        response = meter.handle(request)
        print(f"GET {oad}")
        print("  请求:", _hex(request))
        print("  应答:", _hex(response))
        print("  数据:", parse_get_response(response).value)
