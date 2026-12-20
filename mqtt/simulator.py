"""内存 Broker 模拟：连接、订阅、发布路由、保留消息、遗嘱。

不开端口，全部本地函数演示，看清 Broker 内部在干什么。
真实部署用 EMQX / Mosquitto / HiveMQ，协议行为一致。
"""
from __future__ import annotations

from . import frames


class Client:
    def __init__(self, client_id: str):
        self.client_id = client_id
        self.inbox: list[tuple[str, bytes]] = []  # 收到的 (主题, 载荷)


class Broker:
    def __init__(self):
        self.clients: dict[str, Client] = {}
        self.subscriptions: dict[str, list[tuple[str, int]]] = {}  # client_id -> [(过滤器, QoS)]
        self.retained: dict[str, bytes] = {}                       # 主题 -> 保留载荷
        self.wills: dict[str, tuple[str, bytes, bool]] = {}        # client_id -> (主题, 载荷, retain)

    # --- 连接：吃一帧 CONNECT 字节，回 CONNACK 字节 ---
    def handle_connect(self, raw: bytes) -> tuple[Client, bytes]:
        pkt = frames.parse_packet(raw)
        assert pkt.ptype == frames.CONNECT
        # 客户端ID冲突：旧连接被踢下线（常见坑，见 advanced.md）
        if pkt.client_id in self.clients:
            self._drop(pkt.client_id, graceful=False)
        client = Client(pkt.client_id)
        self.clients[pkt.client_id] = client
        self.subscriptions.setdefault(pkt.client_id, [])
        if pkt.will_topic:
            self.wills[pkt.client_id] = (pkt.will_topic, pkt.will_payload, False)
        return client, frames.build_connack(return_code=0)

    def subscribe(self, client: Client, topic_filter: str, qos: int = 1) -> None:
        self.subscriptions[client.client_id].append((topic_filter, qos))
        # 新订阅者立刻收到匹配的保留消息
        for topic, payload in self.retained.items():
            if frames.topic_match(topic_filter, topic):
                client.inbox.append((topic, payload))

    def publish(self, topic: str, payload: bytes, retain: bool = False) -> int:
        """路由给所有匹配订阅者，返回投递份数。"""
        if retain:
            if payload:
                self.retained[topic] = payload
            else:
                self.retained.pop(topic, None)  # 空载荷保留消息 = 删除
        delivered = 0
        for cid, subs in self.subscriptions.items():
            if cid in self.clients and any(frames.topic_match(f, topic) for f, _ in subs):
                self.clients[cid].inbox.append((topic, payload))
                delivered += 1
        return delivered

    def disconnect(self, client: Client, graceful: bool = True) -> None:
        """优雅断开（发 DISCONNECT）不触发遗嘱；异常掉线触发遗嘱。"""
        self._drop(client.client_id, graceful=graceful)

    def _drop(self, client_id: str, graceful: bool) -> None:
        self.clients.pop(client_id, None)
        will = self.wills.pop(client_id, None)
        if will and not graceful:
            topic, payload, retain = will
            self.publish(topic, payload, retain=retain)


def demo() -> None:
    broker = Broker()
    # 储能网关上线，遗嘱：掉线就往 status 主题发 offline（保留）
    gw, connack = broker.handle_connect(frames.build_connect(
        "ess-gateway-01", keep_alive=60,
        will_topic="ess/site1/gateway/status", will_payload=b"offline", will_retain=True))
    print("网关连接，CONNACK:", connack.hex(" "))
    broker.publish("ess/site1/gateway/status", b"online", retain=True)

    # 云平台订阅整个站点的遥测
    cloud, _ = broker.handle_connect(frames.build_connect("cloud-monitor"))
    broker.subscribe(cloud, "ess/site1/+/telemetry", qos=1)
    broker.subscribe(cloud, "ess/site1/gateway/status", qos=1)
    print("云平台订阅后收到保留消息:", cloud.inbox)

    # 网关上报 SOC
    n = broker.publish("ess/site1/bms/telemetry", b'{"soc":85.6,"v":768.0}')
    print(f"遥测投递 {n} 份，云平台收件箱:", cloud.inbox[-1])

    # 网关异常掉线 -> 遗嘱触发
    broker.disconnect(gw, graceful=False)
    print("网关掉线后云平台收到:", cloud.inbox[-1])


if __name__ == "__main__":
    demo()
