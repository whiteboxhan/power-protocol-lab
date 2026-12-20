import unittest

from mqtt import frames
from mqtt.simulator import Broker


class TestGoldenFrames(unittest.TestCase):
    def test_connect_golden(self):
        # client_id=ess-001, clean session, keep alive 60
        raw = frames.build_connect("ess-001", keep_alive=60, clean_session=True)
        self.assertEqual(
            raw,
            bytes.fromhex("10 13 00 04 4d 51 54 54 04 02 00 3c"
                          " 00 07 65 73 73 2d 30 30 31"))
        pkt = frames.parse_packet(raw)
        self.assertEqual(pkt.name, "CONNECT")
        self.assertEqual(pkt.client_id, "ess-001")
        self.assertEqual(pkt.keep_alive, 60)
        self.assertTrue(pkt.clean_session)

    def test_connect_with_will(self):
        raw = frames.build_connect("gw-1", will_topic="ess/status",
                                   will_payload=b"offline", will_qos=1,
                                   will_retain=True)
        pkt = frames.parse_packet(raw)
        self.assertEqual(pkt.will_topic, "ess/status")
        self.assertEqual(pkt.will_payload, b"offline")

    def test_publish_qos1_golden(self):
        raw = frames.build_publish("ess/site1/soc", b"85.6", qos=1, packet_id=1)
        self.assertEqual(
            raw,
            bytes.fromhex("32 15 00 0d") + b"ess/site1/soc"
            + bytes.fromhex("00 01") + b"85.6")
        pkt = frames.parse_packet(raw)
        self.assertEqual((pkt.topic, pkt.payload, pkt.qos, pkt.packet_id),
                         ("ess/site1/soc", b"85.6", 1, 1))

    def test_qos2_handshake_frames(self):
        self.assertEqual(frames.build_pubrec(7), bytes.fromhex("50 02 00 07"))
        self.assertEqual(frames.build_pubrel(7), bytes.fromhex("62 02 00 07"))
        self.assertEqual(frames.build_pubcomp(7), bytes.fromhex("70 02 00 07"))
        self.assertEqual(frames.build_puback(7), bytes.fromhex("40 02 00 07"))
        self.assertEqual(frames.build_pingreq(), bytes.fromhex("c0 00"))
        self.assertEqual(frames.build_disconnect(), bytes.fromhex("e0 00"))

    def test_remaining_length_boundaries(self):
        cases = {0: "00", 127: "7f", 128: "80 01", 16383: "ff 7f",
                 16384: "80 80 01", 268435455: "ff ff ff 7f"}
        for n, hexs in cases.items():
            enc = frames.encode_remaining_length(n)
            self.assertEqual(enc, bytes.fromhex(hexs), n)
            self.assertEqual(frames.decode_remaining_length(enc), (n, len(enc)))

    def test_topic_match(self):
        self.assertTrue(frames.topic_match("ess/+/soc", "ess/site1/soc"))
        self.assertFalse(frames.topic_match("ess/+/soc", "ess/site1/bms/soc"))
        self.assertTrue(frames.topic_match("ess/#", "ess/site1/bms/soc"))
        self.assertTrue(frames.topic_match("ess/#", "ess"))
        self.assertFalse(frames.topic_match("ess/+", "ess"))
        self.assertTrue(frames.topic_match("#", "a/b/c"))
        self.assertFalse(frames.topic_match("ess/site1/soc", "ess/site2/soc"))


class TestBroker(unittest.TestCase):
    def _connect(self, broker, cid, **kw):
        client, connack = broker.handle_connect(frames.build_connect(cid, **kw))
        self.assertEqual(connack, bytes.fromhex("20 02 00 00"))
        return client

    def test_routing(self):
        broker = Broker()
        cloud = self._connect(broker, "cloud")
        broker.subscribe(cloud, "ess/+/telemetry")
        self.assertEqual(broker.publish("ess/site1/telemetry", b"{}"), 1)
        self.assertEqual(broker.publish("pv/site1/telemetry", b"{}"), 0)
        self.assertEqual(cloud.inbox, [("ess/site1/telemetry", b"{}")])

    def test_retained(self):
        broker = Broker()
        broker.publish("ess/site1/status", b"online", retain=True)
        late = self._connect(broker, "late")
        broker.subscribe(late, "ess/+/status")
        self.assertEqual(late.inbox, [("ess/site1/status", b"online")])
        broker.publish("ess/site1/status", b"", retain=True)  # 空载荷删保留
        self.assertNotIn("ess/site1/status", broker.retained)

    def test_will_on_ungraceful_drop(self):
        broker = Broker()
        cloud = self._connect(broker, "cloud")
        broker.subscribe(cloud, "ess/gw/status")
        gw = self._connect(broker, "gw", will_topic="ess/gw/status",
                           will_payload=b"offline")
        broker.disconnect(gw, graceful=False)
        self.assertIn(("ess/gw/status", b"offline"), cloud.inbox)

    def test_no_will_on_graceful_disconnect(self):
        broker = Broker()
        cloud = self._connect(broker, "cloud")
        broker.subscribe(cloud, "ess/gw/status")
        gw = self._connect(broker, "gw", will_topic="ess/gw/status",
                           will_payload=b"offline")
        broker.disconnect(gw, graceful=True)
        self.assertEqual(cloud.inbox, [])

    def test_client_id_conflict_kicks_old(self):
        broker = Broker()
        cloud = self._connect(broker, "cloud")
        broker.subscribe(cloud, "ess/gw/status")
        self._connect(broker, "gw", will_topic="ess/gw/status",
                      will_payload=b"offline")
        self._connect(broker, "gw")  # 同 ID 新连接踢旧连接，触发遗嘱
        self.assertIn(("ess/gw/status", b"offline"), cloud.inbox)


if __name__ == "__main__":
    unittest.main()
