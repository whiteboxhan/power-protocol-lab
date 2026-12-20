"""模拟一块 DLMS/COSEM 电表：对象字典 + GET/SET/ACTION 应答。

真实流程：SNRM 建 HDLC 链路 -> AARQ 建 LN 关联（协商应用上下文、
认证、安全套件）-> GET/SET/ACTION 读写对象属性 -> RLRQ 释放 ->
DISC 拆链。这里省略 AARQ 的 BER 编码细节（见 principles.md），
直接演示建链帧与服务问答，本地函数喂帧、收帧。
运行：python3 -m dlms.simulator
"""
from .frames import (AXDR_DATE_TIME, AXDR_DOUBLE_LONG_UNSIGNED,
                     AXDR_ENUM, AXDR_LONG, AXDR_LONG_UNSIGNED,
                     AXDR_OCTET_STRING, AXDR_STRUCTURE, AXDR_UNSIGNED,
                     AXDR_VISIBLE_STRING, CLASS_CLOCK, CLASS_DATA,
                     CLASS_DISCONNECT_CONTROL, CLASS_REGISTER,
                     CLIENT_PUBLIC, CTRL_DISC, CTRL_SNRM,
                     OBIS_ACTIVE_ENERGY_EXPORT, OBIS_ACTIVE_ENERGY_IMPORT,
                     OBIS_ACTIVE_POWER_IMPORT, OBIS_CLOCK, OBIS_CURRENT_L1,
                     OBIS_FREQUENCY, OBIS_SERIAL, OBIS_VOLTAGE_L1,
                     RESULT_OBJECT_UNDEFINED, RESULT_READ_WRITE_DENIED,
                     RESULT_SUCCESS, RESULT_TYPE_UNMATCHED,
                     SERVER_LOGICAL_DEVICE, APDU_ACTION_REQUEST,
                     APDU_GET_REQUEST, APDU_SET_REQUEST, build_action_response,
                     build_get_error_response, build_get_request,
                     build_get_response, build_set_response, build_snrm,
                     build_ua, encode_date_time, format_obis,
                     parse_get_response, parse_hdlc_frame,
                     parse_service_request, unwrap_apdu, wrap_apdu)

# Register 的 scaler_unit 属性（属性 3）：structure{scaler:int8, unit:enum}
# 单位枚举：27=W，29=var，30=Wh，33=A，35=V，44=Hz
UNIT_W, UNIT_WH, UNIT_A, UNIT_V, UNIT_HZ = 27, 30, 33, 35, 44


def _scaler_unit(scaler, unit):
    return (AXDR_STRUCTURE,
            [(15, scaler), (AXDR_ENUM, unit)])  # 15 = integer(int8)


class DlmsMeterSimulator:
    """一块表：{(类号, OBIS, 属性号): (A-XDR 标签, 值)} 对象字典。

    Register 类属性 2 是值、属性 3 是 scaler_unit（倍率+单位）：
    物理量 = 值 × 10^scaler，如电量 123456、scaler=-2 -> 1234.56 Wh
    量级需再看单位（Wh 还是 kWh 由 scaler 决定）。
    """

    def __init__(self, server_address=SERVER_LOGICAL_DEVICE):
        self.server_address = server_address
        self.objects = {
            # 时钟（Clock 类，属性 2 = date-time）
            (CLASS_CLOCK, OBIS_CLOCK, 2):
                (AXDR_DATE_TIME,
                 encode_date_time(2026, 12, 20, 14, 35, 0)),
            # 表号（Data 类，属性 2）
            (CLASS_DATA, OBIS_SERIAL, 2):
                (AXDR_VISIBLE_STRING, "DLMS202612200001"),
            # 正向有功总电能：123456 ×10^-2 Wh = 1234.56 Wh
            (CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT, 2):
                (AXDR_DOUBLE_LONG_UNSIGNED, 123456),
            (CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT, 3):
                _scaler_unit(-2, UNIT_WH),
            (CLASS_REGISTER, OBIS_ACTIVE_ENERGY_EXPORT, 2):
                (AXDR_DOUBLE_LONG_UNSIGNED, 0),
            (CLASS_REGISTER, OBIS_ACTIVE_ENERGY_EXPORT, 3):
                _scaler_unit(-2, UNIT_WH),
            # 瞬时功率 6750 ×10^-1 W = 675.0 W
            (CLASS_REGISTER, OBIS_ACTIVE_POWER_IMPORT, 2):
                (AXDR_LONG, 6750),
            (CLASS_REGISTER, OBIS_ACTIVE_POWER_IMPORT, 3):
                _scaler_unit(-1, UNIT_W),
            # A 相电压 2205 ×10^-1 V = 220.5 V
            (CLASS_REGISTER, OBIS_VOLTAGE_L1, 2):
                (AXDR_LONG_UNSIGNED, 2205),
            (CLASS_REGISTER, OBIS_VOLTAGE_L1, 3):
                _scaler_unit(-1, UNIT_V),
            # A 相电流 10250 ×10^-3 A = 10.250 A
            (CLASS_REGISTER, OBIS_CURRENT_L1, 2):
                (AXDR_LONG_UNSIGNED, 10250),
            (CLASS_REGISTER, OBIS_CURRENT_L1, 3):
                _scaler_unit(-3, UNIT_A),
            # 频率 5002 ×10^-2 Hz = 50.02 Hz
            (CLASS_REGISTER, OBIS_FREQUENCY, 2):
                (AXDR_LONG_UNSIGNED, 5002),
            (CLASS_REGISTER, OBIS_FREQUENCY, 3):
                _scaler_unit(-2, UNIT_HZ),
            # 拉合闸状态（DisconnectControl 属性 2，True=合闸）
            (CLASS_DISCONNECT_CONTROL, (0, 0, 96, 3, 10, 255), 2):
                (3, True),  # 3 = boolean
        }
        self.writable = {(CLASS_CLOCK, OBIS_CLOCK, 2)}  # 只有时钟可写（对时）
        self.connected = False
        self._send_seq = 0

    # ---------------------------------------------------------- APDU 层
    def handle_apdu(self, apdu: bytes) -> bytes:
        """处理一个 GET/SET/ACTION 请求 APDU，返回应答 APDU。"""
        req = parse_service_request(apdu)
        key = (req.class_id, req.obis, req.attribute)
        if req.service == APDU_GET_REQUEST:
            if key not in self.objects:
                return build_get_error_response(RESULT_OBJECT_UNDEFINED,
                                                req.invoke_id)
            tag, value = self.objects[key]
            return build_get_response(tag, value, req.invoke_id)
        if req.service == APDU_SET_REQUEST:
            if key not in self.objects:
                return build_set_response(RESULT_OBJECT_UNDEFINED,
                                          req.invoke_id)
            if key not in self.writable:
                return build_set_response(RESULT_READ_WRITE_DENIED,
                                          req.invoke_id)
            if req.value[0] != self.objects[key][0]:
                return build_set_response(RESULT_TYPE_UNMATCHED,
                                          req.invoke_id)
            self.objects[key] = req.value
            return build_set_response(RESULT_SUCCESS, req.invoke_id)
        if req.service == APDU_ACTION_REQUEST:
            # DisconnectControl：方法 1=远程断开，2=远程合闸
            if req.class_id == CLASS_DISCONNECT_CONTROL \
                    and req.obis == (0, 0, 96, 3, 10, 255) \
                    and req.attribute in (1, 2):
                state_key = (CLASS_DISCONNECT_CONTROL, req.obis, 2)
                self.objects[state_key] = (3, req.attribute == 2)
                return build_action_response(RESULT_SUCCESS, req.invoke_id)
            return build_action_response(RESULT_OBJECT_UNDEFINED,
                                         req.invoke_id)
        raise ValueError("不支持的服务")

    # ---------------------------------------------------------- HDLC 层
    def handle(self, frame: bytes):
        """处理一帧 HDLC：SNRM->UA，I 帧->I 帧应答，DISC->UA。
        地址不是我的返回 None（总线沉默）。"""
        parsed = parse_hdlc_frame(frame)
        if parsed.destination != self.server_address:
            return None
        if parsed.control == CTRL_SNRM:
            self.connected = True
            self._send_seq = 0
            return build_ua(parsed.source, self.server_address)
        if parsed.control == CTRL_DISC:
            self.connected = False
            return build_ua(parsed.source, self.server_address)
        if parsed.is_information:
            response = self.handle_apdu(unwrap_apdu(parsed))
            seq = self._send_seq
            self._send_seq = (self._send_seq + 1) % 8
            # N(R) 确认对方的 N(S)+1
            return wrap_apdu(response, parsed.source, self.server_address,
                             send_seq=seq,
                             receive_seq=(parsed.send_sequence + 1) % 8,
                             from_client=False)
        return None


def demo():
    meter = DlmsMeterSimulator()
    print("SNRM 建链请求:", build_snrm().hex(" ").upper())
    print("UA   建链应答:", meter.handle(build_snrm()).hex(" ").upper(), "\n")
    for class_id, obis, name in (
            (CLASS_REGISTER, OBIS_ACTIVE_ENERGY_IMPORT, "正向有功总电能"),
            (CLASS_REGISTER, OBIS_VOLTAGE_L1, "A相电压"),
            (CLASS_DATA, OBIS_SERIAL, "表号")):
        request = wrap_apdu(build_get_request(class_id, obis),
                            meter.server_address, CLIENT_PUBLIC)
        response = meter.handle(request)
        print(f"GET {format_obis(obis)} {name}")
        print("请求:", request.hex(" ").upper())
        print("应答:", response.hex(" ").upper())
        _invoke, tag, value = parse_get_response(
            unwrap_apdu(parse_hdlc_frame(response)))
        print(f"  -> A-XDR 标签 {tag}，值 {value}\n")


if __name__ == "__main__":
    demo()
