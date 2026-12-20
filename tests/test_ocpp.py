"""OCPP 黄金消息测试：完整 JSON 字符串写死断言。

OCPP-J 消息是 JSON 数组：CALL [2,id,action,payload]、
CALLRESULT [3,id,payload]、CALLERROR [4,id,code,desc,details]，
紧凑序列化（无空格）后逐字比对。
"""
import unittest

from ocpp import frames
from ocpp.frames import parse_message
from ocpp.simulator import CentralSystem, ChargePoint, run_charging_session

TS = "2026-12-20T06:00:00.000Z"


class TestGoldenMessages(unittest.TestCase):
    def test_boot_notification(self):
        raw = frames.boot_notification("CP-001-1", "LabVendor", "AC-7kW",
                                       firmwareVersion="1.0.0")
        self.assertEqual(
            raw,
            '[2,"CP-001-1","BootNotification",'
            '{"chargePointVendor":"LabVendor","chargePointModel":"AC-7kW",'
            '"firmwareVersion":"1.0.0"}]')
        msg = parse_message(raw)
        self.assertEqual((msg.type_name, msg.action),
                         ("CALL", "BootNotification"))

    def test_boot_response(self):
        self.assertEqual(
            frames.boot_notification_response("CP-001-1", TS, 300),
            '[3,"CP-001-1",{"currentTime":"2026-12-20T06:00:00.000Z",'
            '"interval":300,"status":"Accepted"}]')

    def test_heartbeat_and_authorize(self):
        self.assertEqual(frames.heartbeat("h1"),
                         '[2,"h1","Heartbeat",{}]')
        self.assertEqual(frames.authorize("a1", "CARD-001"),
                         '[2,"a1","Authorize",{"idTag":"CARD-001"}]')

    def test_start_transaction_roundtrip(self):
        raw = frames.start_transaction("s1", 1, "CARD-001", 12345000, TS)
        self.assertEqual(
            raw,
            '[2,"s1","StartTransaction",{"connectorId":1,'
            '"idTag":"CARD-001","meterStart":12345000,'
            '"timestamp":"2026-12-20T06:00:00.000Z"}]')
        reply = frames.start_transaction_response("s1", 1001)
        self.assertEqual(
            reply,
            '[3,"s1",{"idTagInfo":{"status":"Accepted"},'
            '"transactionId":1001}]')
        self.assertEqual(parse_message(reply).payload["transactionId"], 1001)

    def test_meter_values_value_is_string(self):
        raw = frames.meter_values("m1", 1, TS, [
            {"value": "12350250",
             "measurand": "Energy.Active.Import.Register", "unit": "Wh"}],
            transaction_id=1001)
        msg = parse_message(raw)
        sample = msg.payload["meterValue"][0]["sampledValue"][0]
        self.assertEqual(sample["value"], "12350250")
        # value 写成数字必须被校验拦下（规范要求字符串）
        with self.assertRaises(ValueError):
            frames.meter_values("m2", 1, TS, [{"value": 12350250}])

    def test_stop_and_remote_start(self):
        self.assertEqual(
            frames.stop_transaction("t1", 12355500, TS, 1001,
                                    id_tag="CARD-001", reason="Local"),
            '[2,"t1","StopTransaction",{"meterStop":12355500,'
            '"timestamp":"2026-12-20T06:00:00.000Z","transactionId":1001,'
            '"idTag":"CARD-001","reason":"Local"}]')
        self.assertEqual(
            frames.remote_start_transaction("CS-1", "CARD-001",
                                            connector_id=1),
            '[2,"CS-1","RemoteStartTransaction",'
            '{"idTag":"CARD-001","connectorId":1}]')
        self.assertEqual(frames.accepted_response("CS-1"),
                         '[3,"CS-1",{"status":"Accepted"}]')

    def test_call_error(self):
        raw = frames.build_call_error("x1", "NotImplemented", "未实现")
        self.assertEqual(raw,
                         '[4,"x1","NotImplemented","未实现",{}]')
        msg = parse_message(raw)
        self.assertEqual((msg.type_name, msg.error_code),
                         ("CALLERROR", "NotImplemented"))
        with self.assertRaises(ValueError):
            frames.build_call_error("x1", "BogusError")

    def test_validation_rejects_bad_messages(self):
        bad = [
            'not json',
            '[5,"id",{}]',                                   # 未知类型
            '[2,"id","NoSuchAction",{}]',                    # 未知动作
            '[2,"id","StartTransaction",{"connectorId":1}]',  # 缺必填字段
            '[2,"' + "x" * 37 + '","Heartbeat",{}]',         # uniqueId 太长
            '[3,"id"]',                                      # CALLRESULT 缺 payload
            '[2,"id","StatusNotification",{"connectorId":1,'
            '"errorCode":"NoError","status":"Sleeping"}]',   # 非法状态枚举
        ]
        for raw in bad:
            with self.assertRaises(ValueError, msg=raw):
                parse_message(raw)


class TestSimulator(unittest.TestCase):
    def test_full_charging_session(self):
        transcript, central, cp = run_charging_session(energy_wh=10500)
        actions = [parse_message(raw).action
                   for _dir, raw in transcript
                   if parse_message(raw).type_id == 2]
        self.assertEqual(actions, [
            "BootNotification", "StatusNotification", "Heartbeat",
            "RemoteStartTransaction", "StatusNotification", "Authorize",
            "StartTransaction", "StatusNotification", "MeterValues",
            "MeterValues", "StopTransaction", "StatusNotification"])
        tx = central.transactions[1001]
        self.assertEqual(tx["energyWh"], 10500)
        self.assertEqual(central.connector_status[("CP-001", 1)],
                         "Available")
        self.assertEqual(cp.meter_wh, 12345000 + 10500)
        self.assertEqual(len(central.meter_log), 4)   # 2 次上报 × 2 个采样

    def test_invalid_id_tag_rejected(self):
        central = CentralSystem(valid_id_tags=("CARD-001",))
        reply = parse_message(central.handle(
            "CP-001", frames.authorize("a1", "CARD-999")))
        self.assertEqual(reply.payload["idTagInfo"]["status"], "Invalid")
        reply = parse_message(central.handle(
            "CP-001", frames.start_transaction("s1", 1, "CARD-999", 0, TS)))
        self.assertEqual(reply.payload["idTagInfo"]["status"], "Invalid")
        self.assertEqual(central.transactions, {})

    def test_remote_start_rejected_when_busy(self):
        cp = ChargePoint()
        cp.status = "Charging"
        reply = parse_message(cp.handle(
            frames.remote_start_transaction("CS-1", "CARD-001", 1)))
        self.assertEqual(reply.payload["status"], "Rejected")

    def test_unknown_action_gets_call_error(self):
        central = CentralSystem()
        # Reset 是合法动作但模拟器未实现 -> CALLERROR NotImplemented
        reply = parse_message(central.handle(
            "CP-001", frames.build_call("r1", "Reset", {"type": "Soft"})))
        self.assertEqual(reply.type_name, "CALLERROR")
        self.assertEqual(reply.error_code, "NotImplemented")


if __name__ == "__main__":
    unittest.main()
